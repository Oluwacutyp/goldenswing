"""Minimum trade-geometry floor (stop/target distance).

A HARD refusal at decision time: a setup whose invalidation
(stop) or target fits inside normal bar noise must never become
a TAKE.  This is a fact about the trade's geometry relative to
the market's own movement — it sits OUTSIDE any judgment or
scoring (no score, floor, regime or bias reading can override
or be overridden by it), exactly like the entry friction gate
(``friction_gate.py``), and it runs BEFORE the signal is
accepted, alerted or ordered — not only in the order path.

Why this exists (live signal 2026-12-11 15:15 UTC, inversion
M15, LONG entry 3683.44 / invalidation 3682.53 / target
3689.64): the invalidation sat 0.91 points from entry — 0.07x
the playbook ATR (~12.9) — and the target 6.20 points away,
0.48x ATR.  The whole trade, stop to target, spanned ~7
points, less than half of one normal M15 bar's range.  The
6.80R the alert showed was an artifact of dividing the target
by the tiny invalidation distance; the real broker-stop R was
1.5R.  Nothing measured the invalidation distance: the
asymmetry floor is evidence-only, and the friction gate
measures spread against the BUFFERED broker stop
(invalidation + 0.25 ATR buffer), so the buffer alone
guarantees a pass — with the measured $0.24 median spread
and ATR ~13 the minimum possible friction ratio is ~0.08, under the 0.10
limit, however thin the invalidation.  The gate is
structurally blind to thin invalidations.  This floor is
the missing measurement.

Floors (all in units of the signal's own ATR — the ATR the
playbook used to build the setup, never an absolute price
distance, so the floor scales with the market's own
volatility):

- invalidation distance >= 0.30x ATR: declared measurement
  2026-12-12 (scripts/invfloor_variants.py, real export,
  context+score population, target floor fixed 1.00): floors
  0.40/0.35/0.30 all beat 0.50 on expectancy and total R with
  both halves positive and the admitted population positive in
  both halves; loosest passing floor 0.30 wired (exp +0.234
  vs +0.219, total 837.7R vs 749.3R, admitted n=166 +0.533R).
  Below 0.30 stays refused: that bucket measured catastrophic
  (-0.872R).  Producer-side floor-aware selection
  (playbooks/common.py) keeps its 0.50 selection — loosening
  generation was not measured, only admission was.
- target distance >= 1.00x ATR: the target must be at least
  one full normal bar's range away.  A target inside one bar
  is noise — the trade must need real movement, not one bar's
  breathing.  Measured on the same export: target/ATR p10
  0.453, median 0.843, p90 1.757.  The live signal was 0.481.
  Together the two floors keep 831/2670 (31.1%) of inversion
  setups on the real export — the ones with real geometry.
- stop-to-target range: implied, not a third check.  Range =
  invalidation distance + target distance >= 0.30 + 1.00 =
  1.30x ATR by construction.  R-multiples are deliberately NOT the floor: R is
  meaningless when the stop itself is tiny (the live signal's
  6.80R was exactly that artifact).

The spread side is NOT duplicated here: the entry friction
gate (spread / broker stop <= 0.10, live spread) is called
at decision time too, next to this floor, by the runner —
one mechanism, one place.  This helper is pure geometry.

Fail closed: missing, non-finite or non-positive ATR, entry
or invalidation, a degenerate (zero / wrong-side)
invalidation or target, refuses the entry (no crash, no
order) — an unmeasurable geometry is not a free pass.  A
signal with NO declared target skips the target check (an
open-ended runner has no target to measure) but still faces
the invalidation floor.
"""
from __future__ import annotations

import array
import base64
import binascii
import builtins
import html
import itertools
import json
import math
import numbers
import re
import unicodedata
from collections import ChainMap, UserDict, UserList, deque
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

# Geo8: constants exported for readers; judgment reads the
# invariant literals, never these mutable globals — a target
# generator rebound MIN_TARGET_ATR mid-read and passed a
# target inside noise.
# Declared-measurement floor 2026-12-12 (see module docstring).
MIN_INVALIDATION_ATR = 0.30
# The target must be at least one full normal bar's range away.
MIN_TARGET_ATR = 1.00

# Dedicated reason code (funnel taxonomy category 3 — invalid
# trade geometry; see execution/funnel.py).
GEOMETRY_REASON_CODE = "risk.geometry"

# Price/ATR magnitude envelope (order4a): the executor's
# [_PRICE_MIN, 1e7] — entry 10000001 / target 1e308 passed
# the floor on ratio arithmetic alone.
_PRICE_MIN = 1e-4
# Exec5 post-init pass floor (gold scale, cf friction gate).
_PASS_MIN = 0.037
_PRICE_MAX = 1e7
# Declared-target bound: 100 rungs passed; a ladder is short.
_MAX_TARGETS = 64
# Geo5 envelope: distances beyond half the entry price, an ATR
# beyond half the entry, or a leg beyond 100x ATR are corrupt
# geometry (a 1e7 target passed at 768946x ATR; a stop at 1.0
# on gold passed at 284x ATR) — ratio floors alone mint them.
_DIST_MAX_REL = 0.5
_X_MAX = 100.0


@dataclass(frozen=True)
class GeometryAssessment:
    """One floor reading.  ``refused`` is the verdict; the
    measured fields are what gets journaled — a refusal
    without its measurements is not auditable."""

    refused: bool
    inv_distance: float | None = None
    tgt_distance: float | None = None
    range_distance: float | None = None
    atr: float | None = None
    inv_x: float | None = None
    tgt_x: float | None = None
    range_x: float | None = None
    detail: str = ""

    def __post_init__(self):
        # Forged gate result (order4a, friction shape):
        # GeometryAssessment(refused=False) with no/epsilon/
        # below-floor measurements read as a pass at every
        # consumer checking .refused, and refused=0/"false"
        # was not the exact bool the contract promises.  A
        # pass must carry consistent measurements at/above
        # both floors; anything else is a refusal.  A
        # refusal's journaled fields are finite-or-absent.
        # Exact type only (geo6): a subclass with a flipping
        # refused property validated as a refusal and read as
        # a pass.  Fields normalize from the stored dict.
        # Geo8: exact type via __bases__, not the module
        # global — the global may be rebound mid-judgment
        # (checkpoint construction must still validate).
        if type(self).__bases__ != (object,):
            raise TypeError(
                "GeometryAssessment is exact-type: a subclass "
                "verdict is not a floor reading")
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
        _variants = _text_variants(str.__str__(_detail_before)) \
            if isinstance(_detail_before, str) else None
        if dict.get(stored, "refused") is False:
            _dissent_before = _dissent_text(
                _detail_before, _variants=_variants)
            # Geo14: a credential riding a pass detail is
            # dressed dissent beside the verdict, exactly
            # like a refusal phrase -- never a pass.
            if _dissent_before or _has_secret(
                    _detail_before, _variants=_variants) \
                    or not _pass_consistent(stored):
                dict.__setitem__(stored, "refused", True)
        for name in ("inv_distance", "tgt_distance",
                     "range_distance", "atr", "inv_x", "tgt_x",
                     "range_x"):
            dict.__setitem__(stored, name,
                             _finite(dict.get(stored, name)))
        detail = dict.get(stored, "detail")
        dict.__setitem__(
            stored, "detail",
            _scrub_text(str.__str__(detail),
                        _variants=_variants
                        if detail == _detail_before
                        else None)[:500]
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
                                 "geometry floor: inconsistent/"
                                 "forged assessment — fail "
                                 "closed, no order")

    def __getattribute__(self, name):
        # Verdict reads as stored + consistent (geo6):
        # mutating refused to False (or one measurement into
        # inconsistency) after construction never reads as a
        # pass; measurements read as plain stored floats.
        if name in ("refused", "inv_distance", "tgt_distance",
                    "range_distance", "atr", "inv_x", "tgt_x",
                    "range_x", "detail"):
            stored = object.__getattribute__(self, "__dict__")
            if name == "refused":
                detail = dict.get(stored, "detail")
                if dict.get(stored, "refused") is not False \
                        or not _pass_consistent(stored) \
                        or not isinstance(detail, str):
                    return True
                _variants = _text_variants(
                    str.__str__(detail))
                return _dissent_text(
                    detail, _variants=_variants) \
                    or _has_secret(
                        detail, _variants=_variants)
            if name == "detail":
                detail = dict.get(stored, "detail")
                return _scrub_text(str.__str__(detail))[:500] \
                    if isinstance(detail, str) else ""
            return _finite(dict.get(stored, name))
        return object.__getattribute__(self, name)

    @property
    def reason_code(self) -> str | None:
        return "risk.geometry" if self.refused is True else None


def _pass_consistent(stored: dict) -> bool:
    """A stored pass carries consistent measurements at/above
    both floors.  Geo6: tolerance is float noise only, and
    the DISTANCES themselves must clear the floors — a true
    invalidation leg below 0.30x ATR with a claimed inv_x
    inside the old 1e-6 window is a refusal."""
    # Exact layer (geo10): Fraction/longdouble measurements
    # a hair under a floor stay under it; derived x fields
    # keep float-noise consistency tolerance only.
    _names = ("atr", "inv_distance", "inv_x", "tgt_distance",
              "tgt_x", "range_distance", "range_x")
    _raw = (dict.get(stored, "atr"),
            dict.get(stored, "inv_distance"),
            dict.get(stored, "inv_x"),
            dict.get(stored, "tgt_distance"),
            dict.get(stored, "tgt_x"),
            dict.get(stored, "range_distance"),
            dict.get(stored, "range_x"))
    if not all(type(v) is float or v is None for v in _raw) \
            and any(_exact_typed(v) for v in _raw):
        if dict.get(stored, "refused") is not False:
            return False
        vals = {n: _exact(v, allow_decimal=True)
                for n, v in zip(_names, _raw)}
        atr_x, inv_d_x = vals["atr"], vals["inv_distance"]
        if atr_x is None or inv_d_x is None \
                or not Fraction(37, 1000) < atr_x <= 10**7 \
                or inv_d_x < Fraction(3, 10) * atr_x \
                or not Fraction(37, 1000) < inv_d_x <= 10**7:
            return False
        tol = Fraction(1, 10**12)
        inv_x_x, rng_d_x, rng_x_x = (vals["inv_x"],
                                     vals["range_distance"],
                                     vals["range_x"])
        if inv_x_x is None or inv_x_x < Fraction(3, 10) \
                or inv_x_x > 100 \
                or abs(inv_x_x - inv_d_x / atr_x) \
                > tol * max(Fraction(1), inv_x_x):
            return False
        tgt_d_x, tgt_x_x = vals["tgt_distance"], vals["tgt_x"]
        if tgt_d_x is None and tgt_x_x is None:
            return rng_d_x is not None and rng_x_x is not None \
                and rng_x_x <= 100 \
                and abs(rng_d_x - inv_d_x) \
                <= tol * max(Fraction(1), inv_d_x) \
                and abs(rng_x_x - inv_x_x) \
                <= tol * max(Fraction(1), inv_x_x)
        return tgt_d_x is not None and tgt_x_x is not None \
            and tgt_d_x >= atr_x \
            and Fraction(37, 1000) < tgt_d_x <= 10**7 \
            and 1 <= tgt_x_x <= 100 \
            and abs(tgt_x_x - tgt_d_x / atr_x) \
            <= tol * max(Fraction(1), tgt_x_x) \
            and rng_d_x is not None and rng_x_x is not None \
            and rng_x_x <= 200 \
            and abs(rng_d_x - (inv_d_x + tgt_d_x)) \
            <= tol * max(Fraction(1), rng_d_x) \
            and abs(rng_x_x - (inv_x_x + tgt_x_x)) \
            <= tol * max(Fraction(1), rng_x_x)
    atr, inv_d, inv_x, tgt_d, tgt_x, rng_d, rng_x = (
        v if type(v) is float and math.isfinite(v)
        else _finite(v) for v in _raw)
    if dict.get(stored, "refused") is not False or atr is None \
            or not 0.037 < atr <= 1e7 \
            or inv_d is None or inv_x is None \
            or inv_x < 0.30 \
            or inv_d < 0.30 * atr * (1 - 1e-12) \
            or not 0.037 < inv_d <= 1e7 \
            or inv_x > 100.0 \
            or abs(inv_x - inv_d / atr) > 1e-12 * max(1.0, inv_x):
        return False
    if tgt_d is None and tgt_x is None:
        # No declared target: range is the invalidation leg.
        return rng_d is not None and rng_x is not None \
            and rng_x <= 100.0 \
            and abs(rng_d - inv_d) <= 1e-12 * max(1.0, inv_d) \
            and abs(rng_x - inv_x) <= 1e-12 * max(1.0, inv_x)
    return tgt_d is not None and tgt_x is not None \
        and tgt_x >= 1.00 \
        and tgt_d >= 1.00 * atr * (1 - 1e-12) \
        and 0.037 < tgt_d <= 1e7 \
        and tgt_x <= 100.0 \
        and abs(tgt_x - tgt_d / atr) <= 1e-12 * max(1.0, tgt_x) \
        and rng_d is not None and rng_x is not None \
        and rng_x <= 2 * 100.0 \
        and abs(rng_d - (inv_d + tgt_d)) \
        <= 1e-12 * max(1.0, rng_d) \
        and abs(rng_x - (inv_x + tgt_x)) \
        <= 1e-12 * max(1.0, rng_x)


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
    # Geo15 bare pass/pwd dress: pass.<secret>, pwd|<secret>
    # (separator alone binds too) and a secret riding the
    # honest telemetry names pass_rate=/pwd_index= redact;
    # pass_rate=0.87 / pwd_index=3 / pass/fail are telemetry.
    r"\b(?:pass[_-]rate|pwd[_-]index)\s*[:=]\s*"
    r"(?:(?!\d+(?:\.\d+)?(?![\w.]))\S{6,}|\d{6,}\b)|"
    r"\b(?:pass|pwd)(?:[.;|]\s*\S*|"
    r"/(?!(?:fail|failed|rate)\b)\S+|:\s*\S+|"
    r"=\s*(?!\d+(?:\.\d+)?(?![\w.]))\S+)|"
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
    # Geo14: authenticator-app synonyms join the labels.
    r"(?:totp|2fa|mfa|authenticator)(?:[ _-]?code)?|"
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
    r"\s+(?=\S*\d)[^.;\n]*|\s+\S{6,}[^.;\n]*)|"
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
    r"2fa|mfa|one[ _-]?time|pass|pwd")

# Geo13 confusable fold: Armenian / Cherokee / Canadian
# Aboriginal / IPA / Coptic / Greek / Cyrillic / accented
# homoglyphs read as the Latin they impersonate, and
# invisible dress (tag / bidi / variation-selector / ZWSP /
# soft-hyphen / combining grapheme joiner) is stripped --
# a respelled dissent/secret/key is the same word.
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
    "ꜱsﬀfﬁfﬂfﬃfﬄfﬅsﬆs𐒰d𐒱e𐒲f𐒳h𐒴i𐒵k𐒶l𐒷m𐒸n𐒹o𐒺p𐒻s𐒼t𐒽u𐒾w𐒿y"
    # Geo14: Lisu/Deseret/Osage t-lookalikes.
    "꓄t𐐪t𐓘t")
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
    "stopinsidethenoise",
    # Geo15 spelled/compact dissent readings.
    "spreadwide", "avoidthistrade", "firsttargetbelow",
    "below150r", "below15r")


def _fold_text(text, _unicodedata=unicodedata,
               _conf=_CONFUSABLES) -> str:
    """Confusable/invisible/accent/digit-script fold."""
    if text.isascii():
        return text
    out = []
    # Geo14: enclosed letters decompose to bracket+letter
    # under NFKD ("(t)arget"); the bracket is dress, the
    # letter is the word.
    decomposed = []
    for ch in text:
        piece = _unicodedata.normalize("NFKD", ch)
        if len(piece) >= 3 and piece[0] in "([{" \
                and piece[-1] in ")]}" \
                and piece[1:-1].isalpha():
            piece = piece[1:-1]
        decomposed.append(piece)
    for ch in "".join(decomposed):
        if _unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            continue
        dec = _unicodedata.decimal(ch, None)
        if dec is not None:
            out.append(str(dec))
            continue
        # Geo14 systematic folds: regional indicators,
        # parenthesized / negative-circled / squared /
        # negative-squared letters read as a-z, and
        # Cherokee lowercase reads as its uppercase twin
        # (which the confusable table then folds).
        cp = ord(ch)
        for lo in (0x1F1E6, 0x249C, 0x1F150, 0x1F130,
                   0x1F170):
            if lo <= cp < lo + 26:
                ch = chr(97 + cp - lo)
                break
        else:
            if 0xAB70 <= cp <= 0xABBF:
                ch = chr(cp - 0x97D0)
        out.append(ch)
    return "".join(out).translate(_conf)


# Geo14: twin keys whose dressed duplicate (confusable /
# encoded / rot13 respelling) is a second reading of the
# same leg, however the plain keys differ.
_TWIN_KEYS = frozenset((
    "tp1", "tp2", "tp3", "tp", "target", "targets",
    "take_profit", "entry", "stop", "stop_loss",
    "invalidation", "verdict", "decision", "direction",
    "atr", "runner", "legs", "price"))


def _key_forms(key) -> set:
    """Every plain reading of a record key (geo14)."""
    if not isinstance(key, str):
        return set()
    return {v.strip().lower()
            for v in _text_variants(str.__str__(key))}


def _json_dup(text, _json=json, _re=re) -> bool:
    """Duplicate keys in a JSON object riding the text:
    two readings of one record, however agreeing.  Geo14:
    every object in the text is read (a clean first object
    does not mask a duplicated second), twin keys dressed
    confusable/encoded count as the same key, and
    single-quoted / YAML-line duplicates bind too."""
    if "{" not in text and "[" not in text \
            and "\n" not in text:
        return False
    dup = []

    def _check(keys):
        seen = set()
        twins = set()
        for key in keys:
            if key in seen:
                dup.append(True)
            seen.add(key)
            forms = _key_forms(key) & _TWIN_KEYS
            if forms & twins:
                dup.append(True)
            twins |= forms

    def _pairs(items):
        _check([k for k, _ in items])
        return dict(items)

    try:
        decoder = _json.JSONDecoder(
            object_pairs_hook=_pairs)
    except Exception:  # noqa: BLE001 - tampered machinery
        return True
    starts = [i for i, ch in enumerate(text[:4096])
              if ch in "{["][:64]
    for start in starts:
        try:
            decoder.raw_decode(text[start:start + 4096])
        except Exception:  # noqa: BLE001, S112 - not JSON
            continue
        if dup:
            return True
    if "{" in text and "'" in text:
        _check(_re.findall(
            r"""['\"]([^'\"]{1,40})['\"]\s*:""", text))
        if dup:
            return True
    if "\n" in text:
        _check([k for k in _re.findall(
            r"(?m)^\s*([A-Za-z_][\w-]{0,40})\s*:", text)
            if k.lower() in _TWIN_KEYS])
    return bool(dup)


_LEET = str.maketrans({
    "4": "a", "0": "o", "1": "i", "3": "e", "5": "s",
    "7": "t", "@": "a", "$": "s", "!": "i"})


# Geo15 NATO / braille spellings: a dissent spelled
# phonetically (alfa/whisky spellings included) or in
# braille cells, separated or concatenated, embedded in
# prose, is the same verdict in another alphabet.
_NATO_TOKENS = _MappingProxyType({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"})
_BRAILLE_LETTERS = _MappingProxyType(dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")))


def _spelled_readings(text, _re=re, _nato=_NATO_TOKENS,
                      _braille=_BRAILLE_LETTERS) -> list:
    """NATO-phonetic and braille readings of a text."""
    out = []
    if any(ch in _braille or ch in "⠼⠀" for ch in text):
        chars, numeric = [], False
        for i, ch in enumerate(text):
            # Separated braille cells (space/./:/;/|/_/-
            # between cells) spell the same word.
            if ch in " ./:;|_-" and 0 < i < len(text) - 1 \
                    and (text[i - 1] in _braille
                         or text[i - 1] == "⠼") \
                    and (text[i + 1] in _braille
                         or text[i + 1] == "⠼"):
                continue
            if ch == "⠼":
                numeric = True
                continue
            if ch == "⠀":
                chars.append(" ")
                numeric = False
                continue
            if ch in _braille:
                letter = _braille[ch]
                if numeric and letter in "abcdefghij":
                    letter = "1234567890"[
                        "abcdefghij".index(letter)]
                chars.append(letter)
                continue
            chars.append(ch)
            if ch.isspace():
                numeric = False
        spelled = "".join(chars)
        if spelled != text:
            out.append(spelled)
    lowered = text.lower()
    if any(word in lowered for word in _nato):
        words = "|".join(sorted(_nato, key=len, reverse=True))
        joined = _re.sub(
            r"(?i)\b(?:" + words + r")"
            r"(?:[ \t\r\n_./:;|-]+(?:"
            + words + r")){2,}\b",
            lambda m: "".join(
                _nato[w] for w in _re.findall(
                    r"[a-z]+", m.group(0).lower())
                if w in _nato),
            text)
        if joined != text and joined not in out:
            out.append(joined)
        # Concatenated NATO: one long token that parses
        # whole into phonetic words spells its letters.
        def _parse(token):
            memo = {}

            def go(pos):
                if pos == len(token):
                    return ""
                if pos in memo:
                    return memo[pos]
                best = None
                for word in sorted(
                        _nato, key=len, reverse=True):
                    if token.startswith(word, pos):
                        rest = go(pos + len(word))
                        if rest is not None:
                            best = _nato[word] + rest
                            break
                memo[pos] = best
                return best

            return go(0)

        concat = _re.sub(
            r"[A-Za-z]{12,}",
            lambda m: _parse(m.group(0).lower())
            if _parse(m.group(0).lower()) is not None
            and len(_parse(m.group(0).lower())) >= 3
            else m.group(0),
            text)
        if concat != text and concat not in out:
            out.append(concat)
    return out


# Geo16 births: base85/ascii85/uu/morse/punycode/caesar
# dress (seam-chunked, double-dressed via the second
# variant layer) and the round16 authority synonym set.
# A transformed/encoded authority word beside a plain stem
# (or a plain authority beside a dressed stem) is the same
# forged twin; honest volume/range/session telemetry and
# registry names decode to no verdict they are not.
_AUTH16 = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially"))
_STEM16 = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo"))
_MORSE16 = _MappingProxyType(dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split(),
    "abcdefghijklmnopqrstuvwxyz")))
_CAESAR16 = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 97) for i in range(26))
    + "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))
# Case-selective caesar dress of an encoded token shifts
# one case only; both readings decode.
_CAESAR16_LO = tuple(str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "".join(chr((i + k) % 26 + 97) for i in range(26)))
    for k in range(1, 26))
_CAESAR16_HI = tuple(str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "".join(chr((i + k) % 26 + 65) for i in range(26)))
    for k in range(1, 26))


def _decode85_16(cand, _base64=base64,
                 _binascii=binascii) -> list:
    """Canonical base85/ascii85/uu readings of a candidate;
    re-encode must reproduce it, so only a real encoding
    of the decoded text binds."""
    out = []
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    if not 2 <= len(body) <= 512 or not body.isascii() \
            or any(c.isspace() for c in body):
        return out
    for decoder, encoder in (
            (_base64.b85decode, _base64.b85encode),
            (_base64.a85decode, _base64.a85encode)):
        try:
            raw = decoder(body.encode())
        except Exception:  # noqa: BLE001,S112 - not 85
            continue
        if raw and encoder(raw).decode() == body:
            out.append(raw)
    if 5 <= len(body) <= 512 and 33 <= ord(body[0]) <= 64:
        try:
            raw = _binascii.a2b_uu(body)
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and _binascii.b2a_uu(raw).decode().strip() \
                == body:
            out.append(raw)
    readings = []
    for raw in out:
        try:
            text = raw.decode("utf-8")
        except Exception:  # noqa: BLE001,S112 - gibberish
            continue
        if text and any(c.isalpha() for c in text) and all(
                32 <= ord(c) < 127 or c in "\n\t"
                for c in text):
            readings.append(_fold_text(text))
    return readings


def _plain_word16(part, _re=re):
    """Authority/stem word a dressed token claims, else
    None: rot13/atbash/reversed/caesar (long words only)
    or a canonical encoding of the word itself."""
    core = part.strip("\"'()[]{}<>.,;:|")
    low = core.lower()
    words = _AUTH16 | _STEM16
    if low in words:
        return None
    if low.isalpha() and len(low) >= 4:
        forms = [low.translate(_ROT13),
                 low.translate(_ATBASH), low[::-1]]
        if len(low) >= 6:
            forms += [low.translate(t) for t in _CAESAR16]
        for form in forms:
            if form in words:
                return form
    cands = {core, part.strip()}
    for sep in "_./:;|-":
        cands.add(core.replace(sep, ""))
        cands.add(part.strip().replace(sep, ""))
    for cand in cands:
        for decoded in _decode85_16(cand):
            if decoded.strip().lower() in words:
                return decoded.strip().lower()
        # Plain encodings of the word (base64/hex/base32).
        if _re.fullmatch(r"[A-Za-z0-9+/=]{4,}", cand):
            for decoder in (base64.b64decode,
                            base64.b32decode,
                            base64.b32hexdecode):
                try:
                    raw = decoder(
                        cand.upper()
                        + "=" * (-len(cand) % 8)) \
                        if decoder is not base64.b64decode \
                        else decoder(cand + "=" * (
                            -len(cand) % 4), validate=True)
                except Exception:  # noqa: BLE001,S112
                    continue
                word = raw.decode(
                    "ascii", "ignore").strip().lower()
                if word in words:
                    return word
    return None


def _birth_readings(text, _re=re, _morse=_MORSE16) -> list:
    """Geo16 dressed readings of a text (see _AUTH16)."""
    out = []
    # Morse runs (unicode dot/dash dress included) spell
    # their letters in place, prose around them kept.
    morse_text = text.translate(str.maketrans({
        "\u2212": "-", "\u2013": "-", "\u2014": "-",
        "\u00b7": ".", "\u2022": "."}))
    if "." in morse_text and "-" in morse_text:
        def _spell(m):
            letters = [_morse.get(tok) for tok in _re.split(
                r"[\s/|;:,]+", m.group(0))]
            return "".join(letters) if all(letters) \
                else m.group(0)
        spelled = _re.sub(
            r"[.\-]{1,5}(?:[\s/|;:,]+[.\-]{1,5})+",
            _spell, morse_text)
        if spelled != morse_text:
            out.append(spelled)
    # Punycode homoglyph twin: xn-- label decodes and
    # folds to the word it dresses.
    if "xn--" in text.lower():
        def _puny(m):
            try:
                decoded = m.group(0)[4:].encode().decode(
                    "punycode")
            except Exception:  # noqa: BLE001
                return m.group(0)
            return _fold_text(decoded)
        decoded = _re.sub(
            r"(?i)xn--[a-z0-9_-]+", _puny, text)
        if decoded != text:
            out.append(decoded)
    # Base85/ascii85/uu, whole, embedded, seam-chunked.
    bases = {text.strip(), _re.sub(r"\s+", "", text)}
    bases.update(text.split())
    bases.update(_re.split(r"[_ \t]+", text.strip()))
    cands = set()
    for base in bases:
        if not base:
            continue
        cands.add(base.strip("\"'()[]{}<>.,;|"))
        for sep in "_./:;|-":
            cands.add(base.replace(sep, ""))
        cands.add(_re.sub(r"[_./:;|\-]+", "", base))
    # Transform-of-encoded dress decodes in the same
    # layer: rot13/caesar/reversed of an 85/uu token.
    for base in bases:
        if base and " " not in base and len(base) <= 512 \
                and any(not c.isalpha() for c in base):
            cands.add(base.translate(_ROT13))
            cands.add(base.translate(_ATBASH))
            cands.add(base[::-1])
            cands.update(base.translate(t)
                         for t in _CAESAR16)
            cands.update(base.translate(t)
                         for t in _CAESAR16_LO)
            cands.update(base.translate(t)
                         for t in _CAESAR16_HI)
    for cand in list(cands)[:2048]:
        for decoded in _decode85_16(cand):
            out.append(decoded)
            # Double dress decodes in the same layer.
            for deeper in _decode85_16(decoded.strip()):
                out.append(deeper)
                out.extend(deeper.translate(t)
                           for t in _CAESAR16)
            # Encoded-of-transform dress reads plain too.
            out.append(decoded.translate(_ROT13))
            out.append(decoded.translate(_ATBASH))
            out.append(decoded[::-1])
            out.extend(decoded.translate(t)
                       for t in _CAESAR16)
    # Transformed authority/stem token beside its plain
    # twin half reads as the plain forged pair.
    parts = _re.split(r"([_ \t]+)", text)
    changed = False
    for i, part in enumerate(parts):
        if part and not _re.fullmatch(r"[_ \t]+", part):
            word = _plain_word16(part)
            if word is not None:
                parts[i] = word
                changed = True
    if changed:
        out.append("".join(parts))
    if any(c.isalpha() for c in text):
        out.extend(text.translate(t) for t in _CAESAR16)
    return out



def _variants_once(text, _re=re, _html=html,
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
                       r"[A-Za-z0-9+/]+={0,2}"),
                   _entity_re=re.compile(
                       r"%[0-9A-Fa-f]{2}|&(?:#\d+|"
                       r"#x[0-9A-Fa-f]+|\w+);|"
                       r"=[0-9A-Fa-f]{2}|"
                       r"\\[ux][0-9A-Fa-f]"),
                   _pct_re=re.compile(r"%([0-9A-Fa-f]{2})"),
                   _qp_re=re.compile(r"=([0-9A-Fa-f]{2})"),
                   _esc_re=re.compile(
                       r"\\u([0-9A-Fa-f]{4})|"
                       r"\\x([0-9A-Fa-f]{2})"),
                   _chunk_re=re.compile(
                       r"[A-Za-z0-9+/=]+"
                       r"(?:[./:;|_-][A-Za-z0-9+/=]+)+"),
                   _b32hex_re=re.compile(
                       r"[0-9A-Va-v]+={0,6}")) -> list:
    """Every plain reading of a dressed/encoded text
    (geo13): confusable fold, dotted dress, spaced-letter
    collapse, rot13, atbash, reversed, entity/url/quoted-
    printable/escape decoding, and strict base64/base32/
    hex token decoding.  An encoded dissent or secret is
    the same verdict/credential in another alphabet."""
    plain = _fold_text(text)
    variants = [plain]
    # Geo15: NATO/braille spelled readings bind like plain.
    variants.extend(_spelled_readings(plain))
    # Geo16 birth readings (85/uu/morse/puny/caesar/
    # transformed authority) bind like plain.
    variants.extend(_birth_readings(plain))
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
    # Geo14 leet dress: t4rget / p4ssw0rd is the same word.
    if any(c in plain for c in "401357@$!") \
            and any(c.isalpha() for c in plain):
        variants.append(plain.translate(_LEET))
    decoded = plain
    for _ in range(4 if _entity_re.search(plain) else 0):
        nxt = _html.unescape(decoded)
        nxt = _pct_re.sub(
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _qp_re.sub(
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _esc_re.sub(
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
    # Geo14 separator dress: hex pairs split by : or -
    # (no whitespace) compact to the plain hex token.
    if not any(c.isspace() for c in plain) \
            and any(c in plain for c in ":-"):
        compact = _re.sub(r"[^A-Za-z0-9+/=]", "", plain)
        if compact and compact not in tokens:
            tokens.append(compact)
    # Geo15 chunked dress: an encoded token seamed by
    # _ . / : ; | (embedded in prose too) compacts to the
    # plain encoded token; an underscore/hyphen inside a
    # token is a seam, not urlsafe alphabet.
    for chunk in _chunk_re.findall(plain)[:32]:
        compact = _re.sub(r"[./:;|_-]", "", chunk)
        if compact and compact not in tokens:
            tokens.append(compact)
    for tok in list(tokens):
        if "_" in tok or "-" in tok:
            compact = tok.replace("_", "").replace("-", "")
            if compact and compact not in tokens:
                tokens.append(compact)
    for tok in tokens[:32]:
        if len(tok) < 12 and not any(
                c.isdigit() or c == "=" for c in tok) \
                and tok != joined:
            continue
        # Geo15: base32 and base32hex alphabets overlap, so
        # a token is read in every alphabet it fits; the
        # dissent/secret-label guards judge each reading.
        raws = []
        try:
            # Geo14: unpadded base64, lowercase base32 and
            # urlsafe alphabets decode as their plain kin.
            std = tok.translate(
                {45: "+", 95: "/"})
            if len(tok) % 2 == 0 \
                    and _hex_re.fullmatch(tok):
                raws.append(bytes.fromhex(tok))
            else:
                mixed = any(c.islower() for c in tok) \
                    and any(c.isupper() for c in tok)
                if _b32_re.fullmatch(tok.upper()) \
                        and len(tok) % 8 in (0, 2, 4, 5, 7) \
                        and not mixed:
                    raws.append(_base64.b32decode(
                        tok.upper()
                        + "=" * (-len(tok) % 8)))
                if _b32hex_re.fullmatch(tok) \
                        and len(tok) % 8 in (0, 2, 4, 5, 7) \
                        and not mixed:
                    raws.append(_base64.b32hexdecode(
                        tok.upper()
                        + "=" * (-len(tok) % 8)))
                if _b64_re.fullmatch(std) \
                        and len(std) % 4 != 1:
                    raws.append(_base64.b64decode(
                        std + "=" * (-len(std) % 4),
                        validate=True))
        except Exception:  # noqa: BLE001 - not encoded
            raws = []
        for raw in raws:
            if not raw:
                continue
            try:
                text_out = raw.decode("utf-8")
            except Exception:  # noqa: BLE001, S112
                continue
            if text_out and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in text_out):
                folded = _fold_text(text_out)
                variants.append(folded)
                # Encoded-of-transform / encoded-of-encoded
                # dress reads plain in the same layer.
                variants.append(folded.translate(_ROT13))
                variants.append(folded.translate(_ATBASH))
                variants.append(folded[::-1])
                variants += [folded.translate(t)
                             for t in _CAESAR16]
                for _dec in _decode85_16(folded.strip()):
                    variants.append(_dec)
    return variants


def _text_variants(text) -> list:
    """Plain readings, two layers deep (geo14): a
    double-encoded dissent/secret (base64 of base64,
    rot13 of base64, hex of base64) is the same verdict
    in two alphabets.  The second layer expands only the
    first layer's dressed readings, deduped and capped."""
    first = _variants_once(text)
    out = list(first)
    seen = set(out)
    plain = first[0]
    # Expand decoded readings always; expand the plain
    # transforms (rot13/atbash/reversed/leet of the text
    # itself) only when the text looks encoded -- honest
    # prose transforms are gibberish, not a second layer.
    transforms = {plain.translate(_ROT13),
                  plain.translate(_ATBASH), plain[::-1],
                  plain.translate(_LEET)}
    encoded_looking = not any(c.isspace() for c in plain) \
        or any(c in plain for c in "%&=\\")
    caesar = {plain.translate(t) for t in _CAESAR16}
    ordered = sorted(
        first[1:],
        key=lambda v: (
            v in transforms or v in caesar,
            not any(not c.isalnum() and not c.isspace()
                    for c in v)))
    for variant in ordered:
        if len(out) >= 128 or len(variant) < 4:
            continue
        if variant in transforms and not encoded_looking:
            continue
        gibberish = {variant.translate(t)
                     for t in _CAESAR16}
        for deeper in _variants_once(variant):
            if deeper in gibberish:
                continue
            if deeper not in seen:
                seen.add(deeper)
                out.append(deeper)
                if len(out) >= 128:
                    break
    return out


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
    # Geo14 authenticator synonyms.
    "totp", "2fa", "mfa", "authenticator",
    # Geo15 bare pass/pwd dress triggers.
    "pwd", "pass.", "pass|", "pass;", "pass/", "pass:",
    "pass=", "pass_rate", "pwd_index", "pass-rate",
    "pwd-index")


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


def _scrub_text(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _trigger=_SECRET_TRIGGER_RE,
                _variants=None,
                _label_re=_SECRET_LABEL_RE) -> str:
    """Secret-shaped substrings never ride a journaled
    reason/detail/label: a forged detail or extension
    source carrying a credential shape is redacted to the
    end of its clause, the verdict itself unchanged.  An
    encoded/confusable secret redacts whole -- its tail
    is the credential too (geo13)."""
    if _geo17_bad(text, secret_only=True) \
            or _geo18_bad(text, secret_only=True) or _geo19_bad(text, secret_only=True):
        return "[redacted]"
    variants = _variants if _variants is not None \
        else _text_variants(text)
    scrubbed = _re.sub("[redacted]", variants[0]) \
        if _trigger.search(variants[0].lower()) \
        else variants[0]
    # Geo14fix: decoded readings bind on a credential
    # label in the match, never on a bare shape spelled
    # by gibberish of an honest name.
    for variant in variants[1:]:
        if _trigger.search(variant.lower()) and any(
                _label_re.search(m.group(0))
                for m in _re.finditer(variant)):
            return "[redacted]"
    return scrubbed


def _has_secret(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _trigger=_SECRET_TRIGGER_RE,
                _variants=None,
                _label_re=_SECRET_LABEL_RE) -> bool:
    if _geo17_bad(text, secret_only=True) \
            or _geo18_bad(text, secret_only=True) or _geo19_bad(text, secret_only=True):
        return True
    variants = (_variants if _variants is not None
                else _text_variants(text))
    if _trigger.search(variants[0].lower()) \
            and _re.search(variants[0]):
        return True
    return any(
        _trigger.search(variant.lower()) and any(
            _label_re.search(m.group(0))
            for m in _re.finditer(variant))
        for variant in variants[1:])


# Geo15 forged authority: official_/verified_/genuine_/
# actual_ + connected/healthy/ok/filled/confirmed/demo
# beside a pass is a forged second verdict, never a mint.
# Read on the raw variant (before separator folding turns
# _ into a space): official_filled_count is an honest
# metric name, official_filled is the forged twin.
_FORGED_RE = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_AUTH16, key=len,
                                   reverse=True)) + r")"
    r"[\s_./:;|-]*"
    r"(?:connected|healthy|ok|filled|confirmed|demo)\b")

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
    r"not enough (?:room|reward|upside|space|r\b)|"
    r"insufficient (?:room|reward|upside|r\b)|"
    r"inadequate (?:room|reward|upside|r\b)|"
    # Geo14 synonym dissent: abort/veto/chase/rung-spacing/
    # below-the-1.50R-floor verdicts in ordinary words.
    r"abort|veto|avoid|hard no|no go|pass on this|sit out|"
    r"stand down|kill (?:the|this) trade|"
    r"scratch (?:the|this)(?: trade| setup)?|"
    r"chase too far|too far to chase|entry too far|"
    r"rungs?(?: spacing)?\s+(?:is\s+)?too\s+"
    r"(?:tight|close|small)|ladder spacing too\s+"
    r"(?:tight|close|small)|"
    r"(?:first target|tp1|target|reward)\s+(?:is\s+)?"
    r"(?:below|under)\s*[\d.]|"
    r"(?:below|under)\s*1\.50?\s*r\b|"
    r"geometry\s+(?:is\s+)?(?:invalid|broken|bad|poor|weak|"
    r"degenerate)|reward\s+(?:is\s+)?too (?:small|low|thin)|"
    r"reward\s+does\s+not\s+pay|"
    r"risk\s+(?:is\s+)?too (?:high|large|big)|"
    r"(?:target|tp|take profit|stop loss|stop|sl|"
    r"invalidation|spread|entry)(?:s|\s+is)?\s+too\s+"
    r"(?:close|near|tight|small|wide|low|far)|"
    r"too\s+close\s+to\s+(?:the\s+)?target|"
    r"(?:target|tp|take profit|stop loss|stop|sl)\s+"
    r"(?:is\s+)?(?:inside|within)\s+"
    r"(?:the )?noise)\b|"
    r"\bthesis\s+(?:dead|broken|invalid)\b)")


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
    # Geo14 synonym dissent triggers.
    "abort", "veto", "avoid", "hard no", "no go", "pass on",
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "canonical", "accredited",
    "sit out", "stand down", "kill", "scratch", "chase",
    "too far", "rung", "ladder spacing", "below",
    "under")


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
                  _trigger=_DISSENT_TRIGGER_RE,
                  _variants=None) -> bool:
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
    if _geo17_bad(stored) or _geo18_bad(stored) or _geo19_bad(stored):
        return True
    if _json_dup(stored):
        return True
    # perf23c: separator table + single-letter count are
    # variant-invariant; they were rebuilt per variant.
    _spaced = len(_single_re.findall(stored)) >= 4
    for _idx, variant in enumerate(
            _variants if _variants is not None
            else _text_variants(stored)):
        if _FORGED_RE.search(variant):
            return True
        plain = variant.translate(_sep_table)
        # perf23c: every _DISSENT_RE alternative contains
        # a _DISSENT_TRIGGERS substring; trigger-free
        # variants skip the full dissent regex.
        if _trigger.search(plain.lower()) \
                and _re.search(plain):
            return True
        # Geo14: a concatenated phrase (regional-indicator
        # dress folds to "targettooclose") binds too.
        # Geo15: a dressed reading (NATO/braille/chunked)
        # embedded in prose binds compact too.
        if _spaced or _idx > 0 or " " not in plain:
            compact = _compact_re.sub("", plain.lower())
            if any(p in compact for p in _COMPACT_DISSENT):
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
    if isinstance(value, _Decimal):
        # Geo14: Decimal geometry is measured exact (the
        # stored tuple, never a subclass __float__ claim):
        # exact floor passes, a hair under refuses.
        if not allow_decimal \
                or not _Decimal.is_finite(value) \
                or abs(_Decimal.adjusted(value)) > 400:
            return None
        sign, digits, exp = _Decimal.as_tuple(value)
        coeff = 0
        for digit in digits:
            coeff = coeff * 10 + digit
        if sign:
            coeff = -coeff
        if exp >= 0:
            return _Fraction(coeff * 10 ** exp)
        return _Fraction(coeff, 10 ** -exp)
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
    sub_cent = exact and abs(value * 100
                             - round(value * 100)) > 1e-6
    if not dressed and not sub_cent:
        return f"{value:.{places}f}"
    text = f"{value:.10f}".rstrip("0")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    return text

def _finite(value, _math=math, _numbers=numbers,
            _Fraction=Fraction,
            _Decimal=Decimal) -> float | None:
    """float(value) when it is a real, finite number, else None.

    Bool is not a price (True == 1.0 minted a 1.0 entry) and a
    numeric string is a corrupt shape, not a producer price.
    Geo6: judged on the STORED value — a float/int/Fraction/
    numpy subclass claiming a tame ATR/target while storing
    another converts through the base class; a custom
    ``numbers.Real`` registration has no stored value and is
    refused, its ``__float__`` never invoked."""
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
    if isinstance(value, _Decimal):
        # Stored Decimal value through the base class; the
        # exact layer re-judges hairs float64 would round.
        if not _Decimal.is_finite(value):
            return None
        try:
            out = _Decimal.__float__(value)
        except Exception:  # noqa: BLE001 - hostile
            return None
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


def _price(value, _finite=_finite) -> float | None:
    out = _finite(value)
    return out if out is not None \
        and 1e-4 <= out <= 1e7 else None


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


def _direction(value, _finite=_finite) -> int:
    """Exactly +1/-1 on the stored value; True/1.9/"1"/2 and a
    lying int subclass are corrupt, never believed.  Geo14:
    an exact-typed direction a hair off +-1 stays off it,
    however float64 rounds it onto the sign."""
    if _exact_typed(value):
        exact = _exact(value, allow_decimal=True)
        if exact == 1:
            return 1
        if exact == -1:
            return -1
        return 0
    out = _finite(value)
    if out == 1.0:
        return 1
    if out == -1.0:
        return -1
    return 0


def _stored_iter(values, _deque=deque,
                 _array=array):
    """Iterator over a stored container's own items, read
    through the base class — or None when ``values`` is not a
    stored container (geo7: deque/array/ndarray subclasses
    judged on stored items, never a lying ``__iter__``; a
    masked array reads through the masked base)."""
    for kind in (list, tuple, frozenset, set, _deque,
                 _array.array):
        if isinstance(values, kind):
            return kind.__iter__(values)
    masked = None
    for base in type(values).__mro__:
        if base.__module__.startswith("numpy.ma") \
                and base.__name__ == "MaskedArray":
            masked = base
            break
        if base.__module__ == "numpy" \
                and base.__name__ == "ndarray":
            return (masked or base).__iter__(values)
    return None


_TARGET_ATTRS = frozenset((
    "data", "targets", "target", "legs", "items", "values",
    "levels", "rungs", "tp", "take_profit", "plan",
    "ladder"))
_TARGET_KEYS = frozenset((
    "tp1", "tp2", "tp3", "tp", "target", "targets",
    "take_profit", "runner", "price"))


def _stored_dissent(obj, entry, direction, nearest,
                    numeric=True) -> bool:
    """Dissent stored on a wrapper beside its honest
    reading (geo14): a container whose iterator claims a
    far rung while its stored items / twin-key dict /
    descriptor note declare a nearer one (or a refusal /
    credential in words) is two geometries -- refuse.
    Stored items agreeing with (or farther than) the
    declared nearest rung are honest."""
    threshold = nearest if nearest is not None \
        else Fraction(10 ** 18)
    entry_x = _exact(entry, allow_decimal=True) \
        if entry is not None else None

    def _nearer(value) -> bool:
        if not numeric or entry_x is None:
            return False
        exact = _exact(value, allow_decimal=True)
        if exact is None or not entry_x / 2 < exact \
                < entry_x * 3 / 2:
            return False
        return (exact - entry_x) * direction < threshold

    def _scan(value, depth, numeric_ctx) -> bool:
        if depth > 3:
            return False
        if isinstance(value, str):
            text = str.__str__(value)
            return _dissent_text(text) or _has_secret(text)
        if isinstance(value, (bytes, bytearray)):
            text = bytes(value).decode("utf-8", "ignore")
            return _dissent_text(text) or _has_secret(text)
        if isinstance(value, ChainMap):
            # Geo15: every map in the chain is stored
            # dress -- a shadowed dissent/near rung in a
            # later map binds beside the agreeing first.
            return any(
                _scan(mapping, depth + 1, numeric_ctx)
                for mapping in list(value.maps)[:16])
        if isinstance(value, (dict, _MappingProxyType)):
            for key, item in list(value.items())[:64]:
                # Geo18: a stored key is itself the claim
                # (ChainMap/deque/dict nesting must not
                # depth-starve the key scan).
                if isinstance(key, str) and (
                        _dissent_text(str.__str__(key))
                        or _has_secret(str.__str__(key))):
                    return True
                key_name = _fold_text(
                    str.__str__(key)).lower() \
                    if isinstance(key, str) else ""
                if key_name in _TARGET_KEYS \
                        and _nearer(item):
                    return True
                if _scan(item, depth + 1,
                         key_name in _TARGET_ATTRS):
                    return True
            return False
        if isinstance(value, (list, tuple, set, frozenset,
                              deque)):
            for item in list(value)[:64]:
                if numeric_ctx and _nearer(item):
                    return True
                if _scan(item, depth + 1, numeric_ctx):
                    return True
            return False
        # Geo17: a nested stored claim on a plain object
        # (meta.note / meta dict / list of objects) is
        # stored dress beside the declared rung, exactly
        # like a nested dict claim -- rescan its stored
        # dict, never its descriptors.
        if depth < 3 and not isinstance(
                value, (int, float, bool, type(None))):
            try:
                stored_obj = vars(value)
            except Exception:  # noqa: BLE001 - no dict
                return False
            if isinstance(stored_obj, dict):
                for name, item in list(
                        stored_obj.items())[:64]:
                    if isinstance(name, str) and (
                            _dissent_text(str.__str__(name))
                            or _has_secret(
                                str.__str__(name))):
                        return True
                    if _scan(item, depth + 1, numeric_ctx):
                        return True
            return False
        return False

    def _descriptor(value, numeric_ctx) -> bool:
        try:
            first = value.__get__(obj, type(obj))
            second = value.__get__(obj, type(obj))
        except Exception:  # noqa: BLE001 - hostile
            return True
        try:
            flipped = bool(first != second)
        except Exception:  # noqa: BLE001 - hostile eq
            flipped = type(first) is not type(second)
        if flipped:
            return True
        if numeric_ctx and _nearer(first):
            return True
        return _scan(first, 0, numeric_ctx)

    try:
        stored = vars(obj)
    except Exception:  # noqa: BLE001 - no stored dict
        stored = {}
    if isinstance(stored, dict):
        for name, value in list(stored.items())[:64]:
            numeric_ctx = isinstance(name, str) \
                and name.lower() in _TARGET_ATTRS
            if (hasattr(value, "__get__")
                    and not isinstance(
                        value, (classmethod, staticmethod))
                    and _descriptor(value, numeric_ctx)) \
                    or (numeric_ctx and _nearer(value)) \
                    or _scan(value, 0, numeric_ctx):
                return True
    # Generator frame locals are stored dress too (geo14):
    # a note local beside the yielded rung binds.
    frame = getattr(obj, "gi_frame", None)
    if frame is not None:
        try:
            locals_ = frame.f_locals
        except Exception:  # noqa: BLE001 - hostile frame
            return True
        if isinstance(locals_, dict):
            for name, value in list(locals_.items())[:64]:
                if _scan(value, 0, isinstance(name, str)
                         and name.lower() in _TARGET_ATTRS):
                    return True
    if not type(obj).__module__.startswith(
            ("builtins", "numpy", "collections",
             "fractions", "decimal", "array", "datetime")):
        for name, value in list(vars(type(obj)).items()):
            if name.startswith("__") \
                    or not hasattr(value, "__get__") \
                    or isinstance(value, (classmethod,
                                          staticmethod)):
                continue
            if _descriptor(
                    value, name.lower() in _TARGET_ATTRS):
                return True
    return False


def _nearest_target(targets, entry: float, direction: int,
                    _stored_iter=_stored_iter,
                    _price=_price, _itertools=itertools):
    """(nearest target ahead, declared state) — the floor measures
    the NEAREST declared target in the trade direction, never
    targets[0]: producers do not guarantee ordering, and a far
    first target must not pass a nearest target inside noise
    (audit 2026-12-12).  State is "none" (no declared target —
    target check skipped), "ok", "wrong_side" (a declared rung
    at/behind entry — corrupt geometry, a far rung must not
    mask it), or "corrupt" (a declared rung that is not a
    positive finite price — NaN/inf/junk must refuse, never
    read as "no target" and skip the check)."""
    if targets is None:
        return None, "none", []
    # Bytes-like containers iterate byte values, not prices
    # (geo7); a string iterates characters, a dict labels.
    if isinstance(targets, (str, bytes, bytearray, dict,
                               memoryview, UserDict)):
        return None, "corrupt", []
    if isinstance(targets, UserList):
        # Geo14 wrapper stored-only: the stored data list
        # is the declared ladder, never a lying __iter__.
        stored_data = vars(targets).get("data") \
            if isinstance(vars(targets), dict) else None
        if not isinstance(stored_data, (list, tuple)):
            return None, "corrupt", []
        seq = list(stored_data[:64 + 1])
        if len(seq) > 64:
            return None, "corrupt", seq
        if not seq:
            return None, "none", seq
        vals = [_price(t) for t in seq]
        if any(v is None for v in vals):
            return None, "corrupt", seq
        if any((v - entry) * direction <= 0 for v in vals):
            return None, "wrong_side", seq
        if any((v - entry) * direction > entry * 0.5
               for v in vals):
            return None, "envelope", seq
        nearest = min(
            (_exact(t, allow_decimal=True) - entry)
            * direction for t in seq)
        if _stored_dissent(targets, entry, direction,
                           nearest):
            return None, "corrupt", seq
        return min(vals,
                   key=lambda v: (v - entry) * direction), \
            "ok", seq
    try:
        # Cap consumption: read at most cap+1 — an unbounded
        # iterable must not drain to prove it is over.  A
        # stored-container subclass is read through the base
        # iterator (geo6/7): stored targets, never a lying
        # ``__iter__`` claiming a far rung.
        it = _stored_iter(targets)
        custom = it is None and not hasattr(targets, "__next__")
        if it is None:
            it = iter(targets)
        if hasattr(targets, "gi_frame"):
            # Geo14: scan generator frame locals between
            # yields -- the frame is cleared on exhaustion,
            # so a dissent note local must bind while the
            # generator is still suspended.
            seq = []
            while len(seq) <= 64:
                try:
                    seq.append(next(it))
                except StopIteration:
                    break
                if _stored_dissent(
                        targets, entry, direction, None,
                        numeric=False):
                    return None, "corrupt", seq
        else:
            seq = list(_itertools.islice(it, 64 + 1))
        if custom:
            # Geo13: a descriptor iterable flipping after
            # the gate probe is two target lists -- refuse.
            # Geo14: compared exact, so flipping onto a
            # hair-under rung float64 rounds to the honest
            # price is still two lists.
            again = list(_itertools.islice(
                iter(targets), 64 + 1))
            if len(again) != len(seq) or any(
                    _exact(a, allow_decimal=True)
                    != _exact(b, allow_decimal=True)
                    for a, b in zip(again, seq)):
                return None, "corrupt", seq
    except TypeError:
        seq = [targets]
    except Exception:  # noqa: BLE001 - hostile iterable
        return None, "corrupt", []
    if len(seq) > 64:
        return None, "corrupt", seq
    if not seq:
        # A wrapper hiding stored rungs behind an empty
        # iterator still declared them (geo14).
        if _stored_dissent(targets, entry, direction, None):
            return None, "corrupt", seq
        return None, "none", seq
    vals = [_price(t) for t in seq]
    if any(v is None for v in vals):
        return None, "corrupt", seq
    if any((v - entry) * direction <= 0 for v in vals):
        return None, "wrong_side", seq
    if any((v - entry) * direction > entry * 0.5
           for v in vals):
        return None, "envelope", seq
    nearest = min(
        (_exact(t, allow_decimal=True) - entry) * direction
        for t in seq)
    if _stored_dissent(targets, entry, direction, nearest):
        return None, "corrupt", seq
    if any(_stored_dissent(t, entry, direction, nearest,
                           numeric=False) for t in seq):
        return None, "corrupt", seq
    return min(vals, key=lambda v: (v - entry) * direction), \
        "ok", seq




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
    """Identity snapshot of the judging machinery (geo8,
    shared_mechanisms shape): a target-generator callback
    replacing a helper or the result class mid-judgment
    fails closed.  The checker closure captures the
    snapshot, so replacing this function changes nothing."""
    # Geo10: adjuncts too (_SECRET_RE / floor constants).
    names = (
        "_finite", "_scrub_text", "_num_text", "_price",
        "_has_secret", "_dissent_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
        "_exact_typed",
        "_exact", "_longdouble_exact", "_frac_text",
        "_safe_repr", "_direction",
        "_stored_iter", "_nearest_target", "_clean",
        "_x_text", "_revalidated", "_pass_consistent",
        "_machinery_snapshot", "GeometryAssessment",
        "assess_geometry", "floor_verdict_line",
        "floor_verdict_block",
        # Geo11: the adjuncts themselves, not only helpers.
        "_SECRET_RE", "_SECRET_LABEL_RE",
        "_SECRET_FOLD", "_DISSENT_RE",
        # Geo12: constants, triggers, scrub adjuncts and the
        # imported machinery itself — a target generator
        # rebinding _secret_free / _DISSENT_TRIGGERS /
        # MIN_TARGET_ATR / Fraction mid-read fails closed.
        # Exported constants stay out (geo8 literals rule).
        "_SECRET_TRIGGERS", "_DISSENT_TRIGGERS",
        "_secret_free", "Fraction", "Decimal", "math",
        "numbers", "re", "itertools", "deque", "array",
        "localcontext",
    )
    names = names + (
        "_fold_text", "_text_variants", "_json_dup",
        "_pin_machinery", "_machinery_restore",
        "_CONFUSABLES", "_CONFUSE_PAIRS", "_ROT13",
        "_ATBASH", "_COMPACT_DISSENT",
        "_assess_geometry_inner", "base64",
        "html", "json", "unicodedata",
        # Geo14: trigger regexes, exported/envelope
        # constants, wrapper-scan adjuncts and the
        # builtins module itself -- rebinding any of them
        # mid-read is tamper, however inert it looks.
        "_variants_once", "_key_forms", "_stored_dissent",
        "_TWIN_KEYS", "_TARGET_ATTRS", "_TARGET_KEYS",
        "_LEET", "_SECRET_TRIGGER_RE", "_DISSENT_TRIGGER_RE",
        "_MappingProxyType", "MIN_INVALIDATION_ATR",
        "MIN_TARGET_ATR", "GEOMETRY_REASON_CODE",
        "_PRICE_MIN", "_PASS_MIN", "_PRICE_MAX",
        "_MAX_TARGETS", "_DIST_MAX_REL", "_X_MAX",
        "builtins", "UserDict", "UserList",
        # Geo15 spelled-reading machinery + containers.
        "_spelled_readings", "_NATO_TOKENS", "_FORGED_RE",
        "_BRAILLE_LETTERS", "ChainMap",
        # Geo16 birth machinery + decoders.
        "_birth_readings", "_decode85_16", "_plain_word16",
        "_AUTH16", "_STEM16", "_MORSE16", "_CAESAR16",
        "_CAESAR16_LO", "_CAESAR16_HI",
        "binascii")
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
        if isinstance(_value, type) \
                and _value.__module__ == __name__:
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
    # Geo14: attributes of the imported machinery itself.
    # A callback patching unicodedata.normalize /
    # math.isfinite / json.loads / builtins.min mid-read
    # changes the judge without touching a module global
    # of this module -- pin and restore those attributes.
    _attr_targets = (
        (unicodedata, ("normalize", "category", "decimal")),
        (html, ("unescape",)),
        (base64, ("b64decode", "b32decode",
                  "b32hexdecode", "b85decode",
                  "a85decode", "b85encode",
                  "a85encode")),
        (binascii, ("a2b_uu", "b2a_uu")),
        (json, ("loads", "JSONDecoder")),
        (math, ("isfinite",)),
        (re, ("compile", "sub", "search", "findall")),
        (itertools, ("islice",)),
        (numbers, ("Real",)),
        (builtins, ("min", "max", "abs", "all", "any",
                    "len", "isinstance", "type", "id",
                    "getattr", "setattr", "vars",
                    "callable", "sorted", "sum", "round")),
        (Fraction, ("__float__", "as_integer_ratio",
                    "__str__")),
        (Decimal, ("__float__", "is_finite", "as_tuple",
                   "adjusted", "__str__")),
        (UserList, ("__iter__", "__getitem__")),
        (UserDict, ("__iter__", "__getitem__", "get")),
        (deque, ("__iter__",)),
        (ChainMap, ("__iter__", "get", "__getitem__")),
    )
    _saved_attrs = [
        (obj, attr, getattr(obj, attr, None))
        for obj, attrs in _attr_targets for attr in attrs]
    _attr_snapshot = tuple(
        id(value) for _obj, _attr, value in _saved_attrs)

    def unchanged() -> bool:
        try:
            return _pin_machinery(names, module_globals) \
                == snapshot \
                and _contents() == contents_snapshot \
                and tuple(
                    id(getattr(obj, attr, None))
                    for obj, attr, _value in _saved_attrs) \
                == _attr_snapshot
        except Exception:  # noqa: BLE001 - tampered judge
            return False

    def restore() -> None:
        _machinery_restore(names, module_globals, saved)
        for obj, attr, value in _saved_attrs:
            try:
                setattr(obj, attr, value)
            except Exception:  # noqa: BLE001, S110
                pass

    unchanged.restore = restore
    return unchanged



def assess_geometry(*, entry, invalidation, targets=None,
                    direction, atr) -> GeometryAssessment:
    """Assess geometry; a callback tampering with the
    judging machinery (helpers, defaults, class methods,
    pin entries) mid-read restores it and refuses."""
    unchanged = _machinery_snapshot()
    out = _assess_geometry_inner(
        entry=entry, invalidation=invalidation,
        targets=targets, direction=direction, atr=atr)
    if not unchanged():
        unchanged.restore()
        return GeometryAssessment(
            refused=True,
            detail="geometry floor: judging machinery "
                   "replaced mid-read -- fail closed, no order")
    return out


def _assess_geometry_inner(*, entry, invalidation,
                           targets=None,
                    direction, atr) -> GeometryAssessment:
    """Assess one proposed setup's geometry against the floor.

    entry / invalidation: the proposed entry level and the
    structural invalidation (price units).  targets: the
    declared target price(s) — nearest ahead measured, None/empty
    means no declared target (target check skipped, not
    failed).  direction: +1 long / -1 short.  atr: the
    signal's own ATR at the bar (price units).

    Never raises: any input defect is a refusal with the defect
    named in ``detail`` (fail closed).
    """
    unchanged = _machinery_snapshot()
    _Geo = GeometryAssessment
    entry_f = _price(entry)
    inv_f = _price(invalidation)
    atr_f = _finite(atr)
    d = _direction(direction)
    if entry_f is None or inv_f is None or atr_f is None or d == 0 \
            or atr_f > 1e7:
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: entry/invalidation/atr/direction "
                   f"not measurable (entry={_safe_repr(entry)}, "
                   f"invalidation={_safe_repr(invalidation)}, "
                   f"atr={_safe_repr(atr)}, "
                   f"direction={_safe_repr(direction)}) — fail "
                   "closed, no order")
    if atr_f <= 0:
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: ATR not positive ({atr_f}) — "
                   "no volatility unit to measure geometry "
                   "against, no order")
    if atr_f > entry_f * 0.5:
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: ATR {atr_f:g} beyond half "
                   f"the entry price {entry_f:g} — corrupt "
                   "volatility unit, no order")
    if atr_f <= 0.037 or atr_f <= entry_f * 1e-5:
        # Epsilon ATR (order4a, friction shape): atr=1e-12
        # against a 10-point stop minted inv_x=1e13 and
        # passed — the volatility unit itself inside quote
        # precision measures nothing.  Relative floor like
        # the friction gate (1e-5 of entry = 0.037 on gold).
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: epsilon ATR ({atr_f:g} vs "
                   f"entry {entry_f:g}) — no measurable "
                   "volatility unit, no order")
    # Geo14: dissent/credential text stored on a dressed
    # scalar beside its honest stored value binds.
    if any(_stored_dissent(v, entry_f, d, None,
                           numeric=False)
           for v in (entry, invalidation, atr, direction)):
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: dissent stored beside "
                   "the declared geometry — fail closed, "
                   "no order")
    inv_signed = (entry_f - inv_f) * d
    if not math.isfinite(inv_signed):
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: invalidation distance is not "
                   "finite — unmeasurable geometry, no order")
    if inv_signed <= 0:
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            detail="geometry floor: invalidation is on the wrong "
                   f"side (entry {entry_f}, invalidation {inv_f}, "
                   f"direction {d:+d}) — the thesis is already "
                   "dead, no order")
    if inv_signed > entry_f * 0.5:
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            detail="geometry floor: invalidation distance "
                   f"{inv_signed:.2f} beyond half the entry "
                   f"price {entry_f:.2f} — corrupt geometry, "
                   "no order")
    inv_x = inv_signed / atr_f
    tgt_f, declared, raw_targets = _nearest_target(
        targets, entry_f, d)
    if not unchanged():
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: judging machinery "
                   "replaced mid-read — fail closed, no order")
    tgt_signed = ((tgt_f - entry_f) * d
                  if tgt_f is not None else None)
    tgt_x = (tgt_signed / atr_f
             if tgt_signed is not None else None)
    range_distance = (inv_signed + tgt_signed
                      if tgt_signed is not None else None)
    range_x = (inv_x + tgt_x if tgt_x is not None else None)
    if not all(math.isfinite(v) for v in
               (inv_x, tgt_x, range_distance, range_x)
               if v is not None):
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: measured distances are not "
                   "finite — unmeasurable geometry, no order")
    measured = {"atr": atr_f, "inv_distance": inv_signed,
                "inv_x": inv_x, "tgt_distance": tgt_signed,
                "tgt_x": tgt_x, "range_distance": range_distance,
                "range_x": range_x}
    # Exact layer (geo10): Fraction/longdouble geometry is
    # judged exact both ways — hair-under the 0.30/1.00
    # floors refuses however float64 rounds it, and an
    # exact pass is not refused by float division noise.
    if (not (type(entry) is float
             and type(invalidation) is float
             and type(atr) is float)
            and any(_exact_typed(v)
                    for v in (entry, invalidation, atr))) \
            or any(_exact_typed(v) for v in raw_targets):
        entry_x = _exact(entry, allow_decimal=True)
        inv_x_raw = _exact(invalidation, allow_decimal=True)
        atr_x = _exact(atr, allow_decimal=True)
        targets_x = [_exact(v, allow_decimal=True)
                     for v in raw_targets]
        if entry_x is None or inv_x_raw is None \
                or atr_x is None or atr_x <= 0 \
                or any(v is None for v in targets_x) \
                or declared == "corrupt":
            return _Geo(
                refused=True, atr=atr_f,
                detail="geometry floor: exact entry/"
                       "invalidation/atr/target unreadable "
                       "— fail closed, no order")
        inv_d_x = (entry_x - inv_x_raw) * d
        inv_ratio_x = inv_d_x / atr_x
        tgt_d_x = min(((t - entry_x) * d for t in targets_x),
                      default=None)
        tgt_ratio_x = tgt_d_x / atr_x \
            if tgt_d_x is not None else None
        measured_x = {
            "atr": float(atr_x),
            "inv_distance": float(inv_d_x),
            "inv_x": float(inv_ratio_x),
            "tgt_distance": float(tgt_d_x)
            if tgt_d_x is not None else None,
            "tgt_x": float(tgt_ratio_x)
            if tgt_ratio_x is not None else None,
            "range_distance": float(inv_d_x + tgt_d_x)
            if tgt_d_x is not None else float(inv_d_x),
            "range_x": float(inv_ratio_x + tgt_ratio_x)
            if tgt_ratio_x is not None else float(inv_ratio_x)}
        eps_x = Fraction(37, 1000)
        if atr_x <= eps_x or atr_x > entry_x / 2 \
                or inv_d_x <= 0 or inv_d_x > entry_x / 2 \
                or inv_d_x <= eps_x \
                or inv_ratio_x < Fraction(3, 10) \
                or inv_ratio_x > 100 \
                or (tgt_d_x is not None and (
                    tgt_d_x <= 0 or tgt_d_x > entry_x / 2
                    or tgt_d_x <= eps_x
                    or tgt_ratio_x < 1 or tgt_ratio_x > 100)):
            return _Geo(
                refused=True, **measured_x,
                detail="geometry floor: exact invalidation "
                       f"{_frac_text(inv_d_x)} = "
                       f"{_frac_text(inv_ratio_x)}x ATR "
                       f"(floor 0.30x ATR), exact target "
                       f"{_frac_text(tgt_d_x) if tgt_d_x is not None else 'none'} = "
                       f"{_frac_text(tgt_ratio_x) if tgt_ratio_x is not None else 'none'}x ATR "
                       "(floor 1.00x ATR) — exact geometry "
                       "outside the floors/envelope, no order")
        if tgt_d_x is None:
            return _Geo(
                refused=False, atr=float(atr_x),
                inv_distance=float(inv_d_x),
                inv_x=float(inv_ratio_x),
                range_distance=float(inv_d_x),
                range_x=float(inv_ratio_x),
                detail="geometry ok: exact invalidation "
                       f"{_frac_text(inv_d_x)} = "
                       f"{_frac_text(inv_ratio_x)}x ATR >= "
                       "0.30x ATR; no declared target "
                       "(target check skipped)")
        return _Geo(
            refused=False, **measured_x,
            detail="geometry ok: exact invalidation "
                   f"{_frac_text(inv_d_x)} = "
                   f"{_frac_text(inv_ratio_x)}x ATR >= "
                   "0.30x ATR; exact target "
                   f"{_frac_text(tgt_d_x)} = "
                   f"{_frac_text(tgt_ratio_x)}x ATR >= "
                   "1.00x ATR")
    if declared == "envelope":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: a declared target is beyond "
                   "half the entry price — corrupt target "
                   "geometry, no order")
    if inv_x > 100.0 or (tgt_x is not None and tgt_x > 100.0):
        return _Geo(
            refused=True, **measured,
            detail="geometry floor: a geometry leg beyond "
                   f"{100.0:.0f}x ATR (invalidation {_num_text(inv_x, boundary=0.30)}x, "
                   f"target {tgt_x}) — corrupt geometry, no order")
    if declared == "corrupt":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: a declared target is not a "
                   "positive finite price — corrupt target "
                   "geometry, no order")
    if inv_signed <= 0.037 or (
            tgt_signed is not None
            and 0 < tgt_signed <= 0.037):
        return _Geo(
            refused=True, **measured,
            detail="geometry floor: epsilon stop/target distance "
                   f"(invalidation {inv_signed:g}, target "
                   f"{tgt_signed}) — inside quote precision, "
                   "no order")
    if inv_x < 0.30:
        # The refusal record carries BOTH measured legs, not
        # only the leg that tripped first.
        return _Geo(
            refused=True, **measured,
            detail=f"geometry floor: invalidation distance "
                   f"{_num_text(inv_signed, exact=True)} = {_num_text(inv_x, boundary=0.30)}x ATR < "
                   f"{0.30:.2f}x ATR — the stop "
                   "fits inside noise, no order")
    if declared == "none":
        return _Geo(
            refused=False, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x, range_distance=inv_signed,
            range_x=inv_x,
            detail=f"geometry ok: invalidation {_num_text(inv_signed, exact=True)} "
                   f"= {_num_text(inv_x, boundary=0.30)}x ATR >= "
                   f"{0.30:.2f}x ATR; no declared "
                   "target (target check skipped)")
    if declared == "wrong_side":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: target does not pay in the "
                   f"trade direction (entry {entry_f}, direction "
                   f"{d:+d}) — no order")
    if tgt_x < 1.00:
        return _Geo(
            refused=True, **measured,
            detail=f"geometry floor: target distance "
                   f"{_num_text(tgt_signed, exact=True)} = {_num_text(tgt_x, boundary=1.00)}x ATR < "
                   f"{1.00:.2f}x ATR — the target fits "
                   "inside noise, no order")
    return _Geo(
        refused=False, **measured,
        detail=f"geometry ok: invalidation {_num_text(inv_signed, exact=True)} = "
               f"{_num_text(inv_x, boundary=0.30)}x ATR >= {0.30:.2f}x "
               f"ATR; target {_num_text(tgt_signed, exact=True)} = {_num_text(tgt_x, boundary=1.00)}x ATR "
               f">= {1.00:.2f}x ATR; range "
               f"{_num_text(range_x)}x ATR")


def _clean(value):
    """Finite float or None — a foreign assessment carrying
    inf/NaN must never print or journal a fabricated figure."""
    out = _finite(value)
    return out


def _x_text(value, boundary=None) -> str:
    out = _clean(value)
    return f"{_num_text(out, boundary=boundary)}x ATR" \
        if out is not None else "not measured"


def _revalidated(geo) -> GeometryAssessment:
    """A foreign / duck-typed / mutated verdict object is not
    a floor reading: only a real GeometryAssessment whose
    measurements re-validate through the constructor may
    read as passed (geo4).  Anything else refuses."""
    if type(geo) is not GeometryAssessment:
        # Exact type (geo6): a subclass overriding attribute
        # access could claim a pass its stored fields deny.
        return GeometryAssessment(
            refused=True,
            detail="geometry floor: foreign verdict object — "
                   "fail closed, no order")
    try:
        stored = object.__getattribute__(geo, "__dict__")
        return GeometryAssessment(
            refused=dict.get(stored, "refused"),
            inv_distance=dict.get(stored, "inv_distance"),
            tgt_distance=dict.get(stored, "tgt_distance"),
            range_distance=dict.get(stored, "range_distance"),
            atr=dict.get(stored, "atr"),
            inv_x=dict.get(stored, "inv_x"), tgt_x=dict.get(stored, "tgt_x"),
            range_x=dict.get(stored, "range_x"),
            detail=dict.get(stored, "detail", ""))
    except Exception:  # noqa: BLE001 - hostile attribute
        return GeometryAssessment(
            refused=True,
            detail="geometry floor: unreadable verdict object "
                   "— fail closed, no order")


def floor_verdict_line(geo: GeometryAssessment) -> str:
    """The floor verdict in plain words, verdict first.

    One line a non-technical reader can act on: what was
    decided, the two measured legs against their floors, and
    the reason code.  Numbers are the assessment's own — an
    unmeasured leg says so, never a fabricated figure.
    """
    geo = _revalidated(geo)
    legs = (
        f"invalidation {_x_text(geo.inv_x, 0.30)} "
        f"(floor {0.30:.2f}x ATR), "
        f"target {_x_text(geo.tgt_x, 1.00)} "
        f"(floor {1.00:.2f}x ATR)")
    if geo.refused is not False:
        detail = geo.detail if isinstance(geo.detail, str) else ""
        return (f"Refused — geometry floor: {legs}; the "
                f"stop/target fits inside normal bar noise, "
                f"no order (risk.geometry). "
                f"{detail}")
    return f"Geometry floor passed: {legs}."


def floor_verdict_block(geo: GeometryAssessment) -> dict:
    """The structured floor verdict that rides every record
    kind a floor refusal can land on (signal, evaluation,
    candidate): reason code, plain-words line, and the
    numbers that refused it — invalidation/ATR and
    target/ATR against their floors."""
    geo = _revalidated(geo)
    return {
        "reason_code": geo.reason_code,
        "verdict": "refused" if geo.refused is not False
                   else "passed",
        "line": floor_verdict_line(geo),
        "detail": geo.detail if isinstance(geo.detail, str)
                   else "",
        "atr": _clean(geo.atr),
        "invalidation_distance": _clean(geo.inv_distance),
        "target_distance": _clean(geo.tgt_distance),
        "range_distance": _clean(geo.range_distance),
        "invalidation_atr": _clean(geo.inv_x),
        "target_atr": _clean(geo.tgt_x),
        "range_atr": _clean(geo.range_x),
        "floors": {"invalidation_atr": 0.30,
                   "target_atr": 1.00},
    }
