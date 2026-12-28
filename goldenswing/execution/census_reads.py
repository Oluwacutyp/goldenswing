"""Census evidence -> judgment reads, by measurement.

The wired census (live/census_evidence.py) records eight families
on every evaluation.  Which of them vote is decided by
measurement, not by how loud the family looks on the card.

History: premium/discount and the named-candle taxonomy earned
one read each in the census-weight measurement (6688404) —
levels (selector) shifts +0.318R / +0.390R, inversion
confirmation-sample shifts +0.114R / +0.372R.  The 2026-12-12
re-measure (~/workspace/gs-census-pdtax-verify/) reproduced the
drift the census-breaker lane flagged and attributed it: the
ATR unification (9a224e1, mean-TR -> Wilder) moved the
populations (levels 100 -> 99, inversions kept 777 -> 752) and
the every-3rd confirmation subsample churned (only 66 of 250
setups common between eras), swinging the sample shifts to
pd +0.019R / tax -0.185R.  Fact definitions did not drift
(zero fact differences on common setups; reverting the ATR
input in the harness reproduces the original record exactly).

The decisive check: the confirmation population measured WHOLE
(all floor-passing, limit-entered inversions, not the
cost-driven 250 subsample) reverses for BOTH families in BOTH
eras — current pd -0.057R (SE 0.096, n=752), tax -0.045R
(SE 0.100); legacy pd -0.090R, tax -0.012R (n=777).  The
original confirmation was subsample-phase luck (legacy tax
phases: +0.372 / -0.354 / -0.051R).  Under the pre-declared
rule (earn on levels, no sign reversal on confirmation) neither
family earns a read on the right measurement, so both are
recorded-only again, with the measured reason on the record.
The selector evidence is not nothing (current levels pd
+0.353R SE 0.278, tax +0.441R SE 0.282, n=99) — a future
re-measure on fresh data can re-earn either family; until then
no census family votes.

What did not earn weight stays recorded-only, with the reason:
- breaker blocks: the original measurement merged breaker into
  mitigation (co-occurrence 0.74 / 0.79) and the merged read
  failed confirmation — but it ran on an inverted breaker
  definition in live/patterns.py (close beyond the band in the
  OB's own direction), so that verdict was void.  Definition
  corrected 2026-12-12 (62c4fdf) and RE-MEASURED the same day on
  both populations, breaker and mitigation separately
  (gs-census-breaker-verify): breaker-for levels shift -0.03R
  (n 67/32, wrong direction), breaker-against -0.04R (n 60/39,
  right direction but below the 0.10R bar); inversions
  breaker-against -0.21R (n 135/115, same sign — confirmation
  cannot rescue a fact the selector population did not earn).
  Co-occurrence under the corrected definition no longer merges
  them (breaker-against x mitigation-against 0.80 / 0.64 on
  levels, not > 0.7 both ways).  Zone-hold measurement
  (gs-ob-breaker-verify) still shows breaker holds beating OB
  holds at M15/H1/H4 — that is a different question from a
  census vote, and the vote is not earned.
- mitigation blocks: re-measured 2026-12-12 separately —
  mitigation-against earns on levels (-0.35R, n 75/24) but
  REVERSES on inversions (+0.11R, n 182/68); mitigation-for
  moves the wrong way on levels (-0.23R).  Failed confirmation,
  recorded-only.
Pure: same snapshot in, same (empty) reads out.  The Go rung
ports this function byte-for-byte
(goldenswing/execution/judgment_go/).
"""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import html
import json
import math
import quopri
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

#: Census read names that vote in the judgment.  Empty since the
#: 2026-12-12 re-measure: no family currently earns a read.  The
#: constant stays as the single source of truth for both rungs
#: (judgment.py's context-read set reads it).
CENSUS_READ_NAMES: tuple = ()

#: Families that earned no weight, with the measured reason.
#: The keys are the census family names (evidence_map.py); the
#: reasons are the one-line verdicts of the measurement, not
#: guesses.  Key order is load-bearing: the Go rung reproduces
#: this dict's order byte-for-byte.
RECORDED_ONLY_REASONS = MappingProxyType({
    "chart_patterns": (
        "no weight earned — active patterns do not move expectancy "
        "(levels: active-for shift -0.34R, wrong direction)"),
    "premium_discount": (
        "no weight earned — failed confirmation on the full "
        "inversion population (levels +0.35R n=99, inversions "
        "-0.06R n=752, reversed; re-measured 2026-12-12)"),
    "named_candlestick_taxonomy": (
        "no weight earned — failed confirmation on the full "
        "inversion population (levels +0.44R n=99, inversions "
        "-0.05R n=752, reversed; re-measured 2026-12-12)"),
    "breaker_blocks": (
        "no weight earned — re-measured 2026-12-12 with the "
        "corrected definition (polarity was inverted): levels "
        "for -0.03R (wrong direction), against -0.04R (below "
        "the 0.10R bar); inversions against -0.21R"),
    "mitigation_blocks": (
        "no weight earned — failed confirmation (levels "
        "against -0.35R, inversions +0.11R, reversed; "
        "re-measured 2026-12-12)"),
    "relative_strength": (
        "not measurable — no DXY peer in the replay population"),
    "internal_external_structure": (
        "downside-filter evidence only — counter-internal "
        "pullback trap -0.104R both halves negative, fractal "
        "align 0/+4 chasing (breadth lane 2026-12-12); rides "
        "candidate context, never a vote"),
    "engulfing": (
        "no weight earned — too rare (levels: for n=3) and the "
        "against read moved the wrong way (+0.24R)"),
})

#: Sections a recorded snapshot must actually carry
#: (live/census_evidence.census_snapshot).  A bare
#: {"status": "recorded"} is a forged census: it claimed the
#: families were read when none were.
_CENSUS_SECTIONS = ("chart_patterns", "premium_discount",
                    "breaker_blocks", "mitigation_blocks",
                    "relative_strength", "candles")

#: Identity tables: a row whose kind/name and direction disagree
#: is forged evidence, however sound its container (census6a).
#: Chart kinds mirror live/census_evidence._sound_pattern;
#: taxonomy directions mirror live/candle_taxonomy.patterns_at
#: (every name's direction is fixed by its definition).
_CHART_KINDS = {"head_shoulders": -1, "double_top": -1,
                "inv_head_shoulders": 1, "double_bottom": 1}
_TAXONOMY_DIRECTIONS = {
    "doji": 0, "dragonfly_doji": 1, "gravestone_doji": -1,
    "long_legged_doji": 0, "hammer": 1, "hanging_man": -1,
    "inverted_hammer": 1, "shooting_star": -1,
    "pin_bar_bullish": 1, "pin_bar_bearish": -1,
    "bullish_engulfing": 1, "bearish_engulfing": -1,
    "piercing_line": 1, "dark_cloud_cover": -1,
    "morning_star": 1, "evening_star": -1,
    "spinning_top_bullish": 1, "spinning_top_bearish": -1,
    "marubozu_bullish": 1, "marubozu_bearish": -1,
    "bullish_harami": 1, "bearish_harami": -1,
    "bullish_kicker": 1, "bearish_kicker": -1,
    "tweezer_bottom": 1, "tweezer_top": -1,
    "morning_doji_star": 1, "evening_doji_star": -1,
    "three_white_soldiers": 1, "three_black_crows": -1,
    "bullish_engulfing_sandwich": 1,
    "bearish_engulfing_sandwich": -1,
    "bullish_abandoned_baby": 1, "bearish_abandoned_baby": -1,
    "rising_three_methods": 1, "falling_three_methods": -1,
}
_BLOCK_KINDS = {"breaker_blocks": {"breaker": None},
                "mitigation_blocks": {"bullish_ob": 1,
                                      "bearish_ob": -1}}

#: Known keys per level, for respelled-duplicate detection: a
#: zero-width/homoglyph/case respelling of a known key beside
#: the real one is a second identity claiming the same slot.
_TOP_KEYS = frozenset(
    {"status", "frame", "bar_ts", "basis", "reason"}
    | set(_CENSUS_SECTIONS))
_SECTION_KEYS = {
    "chart_patterns": frozenset({"status", "active", "event",
                                 "reason"}),
    "premium_discount": frozenset(
        {"status", "zone", "eq", "range_high", "range_low",
         "ote_low", "ote_high", "ote_50", "allowed_direction",
         "detail", "reason"}),
    "breaker_blocks": frozenset({"status", "count", "freshest",
                                 "reason"}),
    "mitigation_blocks": frozenset({"status", "count",
                                    "freshest", "reason"}),
    "relative_strength": frozenset(
        {"status", "frame", "dollar", "silver", "score",
         "reason"}),
    "candles": frozenset({"status", "engulfing", "taxonomy",
                          "reason"}),
}
_ROW_KEYS = frozenset(
    {"kind", "direction", "status", "neckline", "extreme",
     "target", "formed_bar_ts", "top", "bottom", "level",
     "bar_ts", "name", "bars_ago", "bar_index", "available",
     "trend", "percentile", "ratio", "checked", "detector"})
#: Cyrillic/Greek lookalikes that render as Latin letters.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "А": "a", "В": "b", "Е": "e",
    "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p",
    "С": "c", "Т": "t", "Х": "x", "α": "a", "ο": "o",
    "ρ": "p", "τ": "t", "ν": "v", "κ": "k",
    # Census13b confusable scripts beyond Cyrillic/Greek:
    # Armenian/Cherokee/Canadian/IPA/Coptic/accented twins
    # of verdict/outcome/eligible keys and refusal labels
    # minted ordered beside a fill (vեrdict, outcᐅme,
    # ⲁbstain, rեfused).  Curated shape mirrors the
    # judge13a/geo13 tables.
    "\u0561": "a", "\u0565": "e", "\u056b": "i",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057e": "v",
    "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o",
    "\u0586": "f", "\u057d": "u",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13b3": "w", "\u13bb": "h", "\u13cc": "s",
    "\u13cd": "s", "\u13d2": "r", "\u13d6": "t",
    "\u13de": "l",
    "\u1401": "e", "\u1405": "a", "\u140c": "l",
    "\u1410": "o", "\u141f": "t", "\u1426": "b",
    "\u1429": "p", "\u1438": "k", "\u144e": "n",
    "\u1455": "c", "\u146d": "d", "\u1483": "s",
    "\u1490": "y", "\u14aa": "m", "\u14c7": "n",
    "\u14d0": "o", "\u1505": "w", "\u1515": "w",
    "\u1526": "x", "\u1546": "z",
    "\u0251": "a", "\u0252": "a", "\u0254": "o",
    "\u0259": "e", "\u025b": "e", "\u0261": "g",
    "\u0269": "i", "\u0275": "o", "\u0280": "r",
    "\u0282": "s", "\u0283": "s", "\u0288": "t",
    "\u028a": "u", "\u028c": "v", "\u0299": "b",
    "\u029c": "h", "\u029f": "l", "\u01a5": "p",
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
    "\u00f8": "o", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u0142": "l",
    "\u0111": "d", "\u0127": "h", "\u0167": "t",
    "\u0192": "f", "\u017f": "s"})


def _canon_key(key: str) -> str:
    # Folded past respelling (census8b): fullwidth (NFKC),
    # combining/format dress and homoglyphs collapse, so a
    # respelled twin key cannot claim a second identity
    # beside the real slot.
    folded = unicodedata.normalize("NFKD", key) \
        .translate(_CONFUSABLES)
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
        and ch not in "\u034f\u115f\u1160\uffa0")
    return folded.strip().casefold()


def _plain_dict(v, known_keys, exact=False) -> bool:
    """An exact dict with exact-string keys and no respelled
    duplicate of a known key.  A dict subclass can claim values
    it does not store; an evil key can claim a slot it does not
    spell; a zero-width twin splits one identity in two."""
    if type(v) is not dict or len(v) > 128:
        return False
    # perf22b: for the module's own key sets the allowlist
    # check below already ran before the canon fold, dict
    # keys cannot duplicate, and canon is injective on
    # those sets (pinned in tests) — so exact-str +
    # allowlist IS the whole verdict.  Any other known set
    # takes the original canon path unchanged.
    if known_keys is _TOP_KEYS or known_keys is _ROW_KEYS \
            or any(known_keys is _ks
                   for _ks in _SECTION_KEYS.values()):
        return all(type(key) is str and key in known_keys
                   for key in v)
    seen = set()
    for key in v:
        if type(key) is not str:
            return False
        # Allowlist (census11b): an extra vote / plural /
        # synonym / nested twin key beside the recorded
        # sections is a second identity claiming the
        # snapshot — "votes", "chart_pattern",
        # "candles" inside candles, "api_token" all rode
        # a recorded census before.
        if key not in known_keys:
            return False
        canon = _canon_key(key)
        if canon in seen:
            return False
        seen.add(canon)
        if canon in known_keys and key not in known_keys:
            return False
        # Restored-snapshot whitelist (census11c): an extra
        # "voted"/secret key beside the producer shape is a
        # second identity claiming the census decided.
        if exact and key not in known_keys:
            return False
    return True


def _num(v):
    """Exact plain number or None: a float subclass can store
    one value and claim another via __float__ (and mutate the
    snapshot mid-validation); the producer/JSON shapes are
    plain int/float, so nothing else is a recorded number."""
    if type(v) not in (int, float) \
            or (type(v) is int and abs(v) > 10 ** 15):
        return None
    f = float(v)
    return f if math.isfinite(f) and abs(f) <= 1e15 else None


def _exact_int(v):
    if type(v) is not int or abs(v) > 10 ** 9:
        return None
    return v


#: Secret-synonym dress (census11b): a passphrase/token
#: riding a census reason/detail rendered downstream.
_SECRET_DRESS_RE = re.compile(
    r"(?i)(?<![a-z0-9])(passphrase|passcode|authcode"
    r"|recovery[-_ ]?phrase|iban|cvv|otp|totp"
    r"|session[-_ ]?id|seed[-_ ]?(?:phrase|words)"
    r"|wallet[-_ ]?seed|passwords?|passwd|secrets?"
    r"|tokens?|api[-_ ]?key|apikey|credentials?"
    r"|private[-_ ]?key|bearer|cookie|mnemonic"
    r"|nekot|terces|drowssap"
    # Plain-phrase secrets (census12b): recovery phrase /
    # iban / cvv / otp rode a recorded census detail.
    r"|recovery[-_ ]?(?:phrase|code)"
    r"|backup[-_ ]?(?:phrase|code)"
    r"|one[-_ ]?time[-_ ]?(?:code|password)"
    r"|verification[-_ ]?code|pin[-_ ]?code"
    r"|card[-_ ]?number|account[-_ ]?number"
    r"|iban|cvv|otp)"
    r"((?:[-_][a-z]+)*\s*(?:[:=])\s*\S+"
    r"|\s+(?:is\s+)?\S+)")

#: Bare pass/pwd secret (census15b): "pass: hunter2" /
#: "pwd=hunter2" / "pass hunter2" rode a recorded detail;
#: honest pass_rate / pwd_index / "pass rate" carry no
#: separator or digit-bearing value and stay clean.
_BARE_PASS_RE = re.compile(
    r"(?i)(?<![a-z0-9_])(?:pass|pwd)"
    r"(?:\s*[:=]\s*\S+|\s+(?=\S*\d)\S+)")

#: Forged authority (census15b): an approval/verification
#: stamp on a vote/trade/live-money claim in a detail.
# Census16b: the full authority-synonym set stamping a
# dissent / vote / live-money / off-by-one (138/140)
# claim is a forged stamp, in either order.  Honest
# neighbours carry no such target: official/real_volume,
# true_range, verified session stand.
_AUTHORITY16 = (
    "official|verified|genuine|actual|authenticated|"
    "certified|endorsed|approved|legitimate|trusted|"
    "real|true|valid|confirmed|canonical|authoritative|"
    "accredited|attested|sanctioned|vetted|proven|"
    "recognized|recognised|validated|authorised|"
    "authorized|authentic|definitive|legit|officially")
# A stamp needs its marker (count/verdict/... noun,
# colon/dash, or direct adjacency): bare authority
# words in vocabulary lists / honest telemetry
# (official/real_volume, true_range) stamp nothing.
_AUTHORITY_CLAIM_RE = re.compile(
    r"(?i)(?<![a-z])(?<!not )(?<!never )(?<!no )(?<!not\n)(?<!never\n)"
    r"(?:owner[- ]approved|approved\s+by\s+"
    r"(?:the\s+)?owner)[^.\n]{0,60}?\b(?:votes?|voting|"
    r"live[- ]money|real\s+money|trade\s+live|shadow|"
    r"recorded[- ]only|never\s+trade|do\s+not\s+trade|"
    r"not\s+live|disabled|138|140)\b"
    r"|(?<![a-z])(?<!not )(?<!never )(?<!no )(?<!not\n)(?<!never\n)"
    r"(?:" + _AUTHORITY16 + r")(?![a-z])"
    r"(?:[-_ ]+(?:" + _AUTHORITY16 + r")(?![a-z]))?"
    r"(?:[-_ ]+(?:count|verdict|registry|roster|total|"
    r"claim|decision|result|status)\b|\s*:\s*|\s+[-—]\s+)"
    r"[^.\n]{0,40}?\b(?:votes?|voting|live[- ]money|"
    r"real\s+money|trade\s+live|shadow|"
    r"recorded[- ]only|never\s+trade|do\s+not\s+trade|"
    r"not\s+live|disabled|138|140)\b"
    r"|(?<![a-z])(?:" + _AUTHORITY16 + r")\s+"
    r"(?:shadow|recorded[- ]only|never\s+trade|"
    r"do\s+not\s+trade|votes?|voting|live[- ]money|"
    r"not\s+live|disabled|138|140)\b"
    r"|\b(?:shadow|recorded[- ]only|138|140)\b"
    r"[^.\n]{0,40}?(?:[:(]\s*|,\s*)"
    r"(?:" + _AUTHORITY16 + r")(?![a-z])")
_COUNT16_RE = re.compile(
    r"(?i)\b(?:138|140)\b[^.\n]{0,40}?\b(?:playbooks?|"
    r"families|family|strategies|count|registry|roster)\b"
    r"|\b(?:playbooks?|families|strategies|count|"
    r"registry|roster)\b[^.\n]{0,20}?\b(?:138|140)\b")

#: Phrase dissent in a census detail/reason (census12b):
#: "order was not filled" recorded as a premium read.
_PHRASE_DISSENT_RE = re.compile(
    r"(?i)\b(?:not|never)\s+(?:filled|placed|taken|"
    r"executed|submitted|qualified)\b"
    r"|\bno\s+order\s+was\s+placed\b"
    r"|\bdo\s+not\s+(?:take|trade)\b"
    r"|\b(?:broker|order)\s+rejected\b"
    r"|\bsetup\s+(?:is\s+)?dead\b"
    r"|\bwe\s+abstained\b|\bfill\s+failed\b"
    # Census13b phrase variants.
    r"|\bzero\s+(?:orders?|fills?)\b"
    r"|\bnot\s+a\s+single\b"
    r"|\bnever\s+went\s+through\b"
    r"|\bdid\s+not\s+go\s+through\b"
    r"|\bnothing\s+(?:was\s+)?placed\b"
    r"|\bbroker\s+said\s+no\b"
    r"|\bpassed\s+on\s+this\b|\bstand\s+aside\b")


#: Plain-phrase claim/dissent (census12c): a restored
#: reason/detail stating the roster verdict in words
#: ("all strategies are shadow", "every family votes",
#: a number-word count) is a forged decision claim riding
#: a recorded snapshot, exactly like a voting basis.
_PHRASE_CLAIM_RE = re.compile(
    r"(?i)\b(?:all|every|each|no|none)\b[^.]{0,40}?"
    r"\b(?:playbooks?|strategies|families|family)\b"
    r"[^.]{0,30}?\b(?:live|shadow|recorded|vote|votes|"
    r"voting|trade|trading)\b"
    r"|\b(?:playbooks?|strategies|families)\b[^.]{0,20}?"
    r"\b(?:are|is)\s+(?:all\s+)?(?:shadow|live|"
    r"recorded[- ]only)\b"
    r"|\b(?:one|two|three|four|five|six|seven|eight|"
    r"nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred)"
    r"(?:[\s-]+(?:and|one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred))*\s+(?:playbooks?|strategies|families)\b")


# perf23c: atbash/rot13 as C translate tables (the per-char
# genexprs ran on every census detail/reason variant), and
# the encoded-label table built once, not per normalize.
_ATBASH_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_ROT13_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")


def _atbash(text):
    return text.translate(_ATBASH_TABLE)


_DRESS_LABELS = {}
for _word in ("password", "passwd", "secret", "token",
              "apikey", "passphrase", "passcode",
              "credential", "mnemonic", "bearer",
              "cookie", "authcode"):
    _DRESS_LABELS[_word.translate(_ROT13_TABLE)] = _word
    _DRESS_LABELS[_word.translate(_ATBASH_TABLE)] = _word
del _word
_DRESS_LABEL_RE = re.compile(
    r"(?<![A-Za-z])(?:"
    + "|".join(sorted(_DRESS_LABELS))
    + r")(?![A-Za-z])", re.IGNORECASE)
_SPACED_LETTERS_RE = re.compile(r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b")
_DOTTED_LETTERS_RE = re.compile(r"\b(?:[A-Za-z]\.){2,}[A-Za-z]\b")
_PASS_WORD_RE = re.compile(r"(?i)\bpass[-_. ]word\b")
_WORD_RE = re.compile(r"[A-Za-z]+")
_TOKEN8_RE = re.compile(r"\S{8,}")
_HEX_TOKEN_RE = re.compile(r"[0-9a-fA-F]+")
_B32_TOKEN_RE = re.compile(r"[A-Z2-7]+={0,6}")
_B64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_LOWER_TOKEN_RE = re.compile(r"[a-z]+")


def _normalized_text(v: str) -> str:
    """Detail/reason folded past confusable/invisible/
    spaced/dotted/encoded-label dress (census13b):
    p\u0561ssword, cnffjbeq and ord\u0565r was not
    filled recorded as a premium read."""
    # perf23c: trigger-free ASCII is its own decode/NFKD/
    # category-filter/confusable fold (all identity there);
    # only the spaced/dotted/pass-word/label subs can bite,
    # each guarded by its exact trigger.
    if v.isascii() and "%" not in v and "&" not in v:
        out = v
    else:
        from urllib.parse import unquote
        out = unquote(html.unescape(v))
        out = unicodedata.normalize("NFKD", out)
        out = "".join(
            ch for ch in out
            if unicodedata.category(ch)
            not in ("Cf", "Mn", "Me")
            and ch not in "\u034f\u115f\u1160\uffa0\u00ad"
                          "\u061c\u180e"
            and not 0xFE00 <= ord(ch) <= 0xFE0F
            and not 0xE0000 <= ord(ch) <= 0xE007F)
        out = out.translate(_CONFUSABLES)
    if " " in out:
        out = _SPACED_LETTERS_RE.sub(
            lambda m: m.group(0).replace(" ", ""), out)
    if "." in out:
        out = _DOTTED_LETTERS_RE.sub(
            lambda m: m.group(0).replace(".", ""), out)
    out = _PASS_WORD_RE.sub("password", out)
    if _DRESS_LABEL_RE.search(out) is None:
        return out
    return _WORD_RE.sub(
        lambda m: _DRESS_LABELS.get(m.group(0).casefold(),
                                    m.group(0)), out)


# NATO/braille/chunked dress (census15b): papa alfa
# sierra sierra whisky..., braille letters, and base64/
# hex split into chunks spell the secret/dissent plainly.
_NATO_WORDS = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_NATO_ALT = "|".join(sorted(_NATO_WORDS, key=len, reverse=True))
_NATO_RUN_RE = re.compile(
    r"\b(?:" + _NATO_ALT + r")(?:[ -](?:x-ray|"
    + _NATO_ALT + r")){3,}\b", re.IGNORECASE)
_BRAILLE_LETTERS = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_CHUNKED_RE = re.compile(
    r"(?<![A-Za-z0-9+/=])(?:[A-Za-z0-9+/]{2,8}={0,2}"
    r"[ .\-_:]){3,}[A-Za-z0-9+/]{2,8}={0,2}"
    r"(?![A-Za-z0-9+/=])")

# Round16 dress (census16b): base85/ascii85/uu/morse/
# punycode/caesar births, seam-chunked (_ . / : ; |)
# encodings rejoined by seam-strip and interval-seam
# removal (a natural seam char in the body survives),
# and double dress (a decoded/transformed layer that is
# itself encoded decodes one more bounded round) spell
# the dissent/secret/authority identity they dress.
# Canonical re-encode only; readings bind only on the
# judge vocabulary below, so honest telemetry
# (pass_rate, official/real_volume, true_range,
# xn--mnchen-3ya, session) stands.  Shape idiom borrowed
# from the geo16 executor judge; self-contained here.
_VOCAB16 = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "token", "credential", "credentials",
    "apikey", "bearer", "cookie", "mnemonic", "authcode",
    "trade", "trading", "vote", "votes", "voting",
    "shadow", "live", "demo", "filled", "rejected",
    "dead", "abstained", "qualified", "executed",
    "placed", "taken", "halted", "refused", "disabled",
    "playbooks", "playbook", "families", "family",
    "strategies", "census", "registry", "roster",
    "count", "verdict", "donottrade", "nevertrade",
    "familiesvote", "allplaybooksshadow",
    "orderwasnotfilled", "138", "140",
    *_AUTHORITY16.split("|")))
_MORSE16 = {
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
    "-...-": "=", "---...": ":", ".-.-.-": ".",
    "..--.-": "_"}
_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i + shift) % 26 + 65)
                  for i in range(26)))
    for shift in range(26))
_READINGS_CACHE16: dict = {}


def _vocab16(text) -> bool:
    words = re.findall(r"[a-z]+|\d+", text.casefold())
    return bool(set(words) & _VOCAB16) or "".join(
        c for c in text.casefold() if c.isalnum()) in _VOCAB16


def _canonical16(compact):
    """Printable canonical decodings of one joined token:
    base85/ascii85/uu/base64/base32/hex, re-encode exact."""
    out = []
    if not 3 <= len(compact) <= 1024:
        return out
    raws = []
    for dec, enc in ((base64.b85decode, base64.b85encode),
                     (base64.a85decode, base64.a85encode)):
        try:
            raw = dec(compact.encode("ascii", "strict"))
            if enc(raw).decode() == compact:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110 - not b85/a85
            pass
    try:
        raw = binascii.a2b_uu(compact.encode())
        if binascii.b2a_uu(raw).decode().strip() == compact:
            raws.append(raw)
    except Exception:  # noqa: BLE001,S110 - not uu
        pass
    body = compact.rstrip("=")
    if len(body) >= 4 and all(
            c.isalnum() or c in "+/_-" for c in body):
        for dec, enc in ((base64.b64decode,
                          base64.b64encode),
                         (base64.urlsafe_b64decode,
                          base64.urlsafe_b64encode)):
            try:
                raw = dec(body + "=" * (-len(body) % 4))
                if enc(raw).decode().rstrip("=") == body:
                    raws.append(raw)
            except Exception:  # noqa: BLE001,S110
                pass
    upper = body.upper()
    if len(upper) >= 8 and all(
            c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
            for c in upper):
        try:
            raw = base64.b32decode(
                upper + "=" * (-len(upper) % 8))
            if base64.b32encode(raw).decode().rstrip(
                    "=") == upper:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110
            pass
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and _HEX_TOKEN_RE.fullmatch(compact):
        try:
            raws.append(bytes.fromhex(compact))
        except ValueError:
            pass
    for raw in raws:
        try:
            plain = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if plain and all(c.isprintable() or c.isspace()
                         for c in plain) \
                and plain not in out:
            out.append(plain)
    return out


def _seam_variants16(cand):
    variants = [cand]
    stripped = re.sub(r"[\s_./:;|-]+", "", cand)
    if stripped != cand:
        variants.append(stripped)
    for sep in "_./:;|":
        if sep not in cand:
            continue
        for width in range(2, 9):
            pos = list(range(width, len(cand), width + 1))
            if pos and all(cand[q] == sep for q in pos):
                variants.append("".join(
                    c for i, c in enumerate(cand)
                    if i not in set(pos)))
    return list(dict.fromkeys(variants))


def _decodes_vocab16(cand) -> bool:
    # A dressed head beside a plain stem (label: value,
    # authority count: 138) decodes through its head
    # token, not the whole layer (census16b).
    heads = [cand] + re.findall(r"\S+", cand)
    for sep in ("_", "-", "=", ":"):
        if sep in cand:
            heads += [cand.rsplit(sep, 1)[0],
                      cand.split(sep, 1)[0]]
    for head in dict.fromkeys(heads):
        for variant in _seam_variants16(head):
            compact = re.sub(r"\s+", "", variant)
            if any(_vocab16(plain)
                   for plain in _canonical16(compact)):
                return True
    return False


def _readings16_uncached(text, depth=0):
    out, seen = [], set()

    def add(value, prefix="", suffix=""):
        if not value or len(value) < 2:
            return
        for cand in (value, prefix + value + suffix):
            if cand != text and cand not in seen \
                    and len(out) < 160:
                seen.add(cand)
                out.append(cand)

    bases = [(text, "", "")]
    for match in re.finditer(r"\S+", text):
        if match.group(0) != text:
            bases.append((match.group(0),
                          text[:match.start()],
                          text[match.end():]))
    for sep in ("_", "-", "=", ":"):
        if sep in text:
            for head, tail in (text.rsplit(sep, 1),
                               text.split(sep, 1)):
                bases.append((head, "", sep + tail))
                bases.append((tail, head + sep, ""))
    bases = list(dict.fromkeys(bases))
    # Encoded layers, seam-chunked or whole, substituted
    # in place so a dressed head beside a plain stem (or
    # the reverse) reads as the claim it spells.
    for cand, prefix, suffix in bases:
        if len(cand) > 1024:
            continue
        for variant in _seam_variants16(cand):
            compact = re.sub(r"\s+", "", variant)
            for plain in _canonical16(compact):
                if _vocab16(plain) or (depth < 2
                        and _decodes_vocab16(plain)):
                    add(plain, prefix, suffix)
    # Punycode xn-- labels: the word they spell,
    # accent-folded; xn--mnchen-3ya reads munchen and
    # carries no judge vocabulary.
    for match in re.finditer(r"(?i)xn--[A-Za-z0-9-]+",
                             text):
        label = match.group(0)
        try:
            plain = label[4:].encode(
                "ascii").decode("punycode")
        except (UnicodeError, ValueError):
            continue
        plain = "".join(
            c for c in unicodedata.normalize("NFKD", plain)
            if not unicodedata.combining(c))
        if _vocab16(plain):
            add(plain, text[:match.start()],
                text[match.end():])
    # Morse runs read in place (/ is the word seam).
    if "." in text and "-" in text:
        for match in re.finditer(
                r"(?<![A-Za-z0-9.\-])[.\-]+"
                r"(?:\s*[/|]\s*[.\-]+|\s+[.\-]+)+",
                text):
            parts = [p for p in re.split(
                r"(\s*[/|]\s*|\s+)", match.group(0)) if p]
            codes = [p for p in parts
                     if p.strip() not in ("", "/", "|")]
            if len(codes) < 3 or not all(
                    p in _MORSE16 for p in codes):
                continue
            plain = "".join(
                " " if p.strip() in ("/", "|")
                else _MORSE16.get(p, "")
                for p in parts).strip()
            if _vocab16(plain) or _vocab16(
                    text[:match.start()] + plain
                    + text[match.end():]):
                add(plain, text[:match.start()],
                    text[match.end():])
    # Transforms of the whole text and of each token:
    # reversed/atbash/rot13 and every caesar shift, kept
    # only on judge vocabulary or a layer that decodes
    # to it (caesar/reversed/uu of base85).
    for cand, prefix, suffix in bases:
        if not 3 <= len(cand) <= 512 \
                or not any(c.isalpha() for c in cand):
            continue
        forms = [cand[::-1], cand.translate(_ATBASH_TABLE),
                 cand.translate(_ROT13_TABLE)]
        forms += [cand.translate(_CAESAR16[shift])
                  for shift in range(1, 26) if shift != 13]
        for form in forms:
            # Plain context vocabulary must not keep
            # every shift (census16b): the form itself
            # carries the judge word or decodes to it.
            if _vocab16(form) or (depth < 2
                    and _decodes_vocab16(form)):
                add(form, prefix, suffix)
    # Double dress: an encoded-looking reading decodes
    # one more bounded round.
    if depth < 2:
        for layer in [v for v in out
                      if 4 <= len(v) <= 512
                      and (any(not c.isalnum()
                               and c not in " _-"
                               for c in v)
                           or (any(c.isupper() for c in v)
                               and any(c.islower()
                                       for c in v)))
                      and _decodes_vocab16(v)][:40]:
            for deep in _readings16_uncached(
                    layer, depth + 1):
                add(deep)
    return out


def _readings16(text):
    """Checksummed-cache readings (census16b): a poisoned
    entry whose checksum does not bind it to its key is
    recomputed, never read clean."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return []
    entry = _READINGS_CACHE16.get(text)
    if entry is not None:
        try:
            readings, checksum = entry
            if type(readings) is tuple and checksum == \
                    hashlib.sha256(
                        (text + "\0" + repr(readings))
                        .encode()).hexdigest():
                return list(readings)
        except Exception:  # noqa: BLE001,S110 - poisoned
            pass
    readings = tuple(_readings16_uncached(text))
    if len(_READINGS_CACHE16) > 512:
        _READINGS_CACHE16.clear()
    _READINGS_CACHE16[text] = (readings, hashlib.sha256(
        (text + "\0" + repr(readings)).encode()).hexdigest())
    return list(readings)


def _decoded_candidates(v: str) -> list:
    if len(v) > 4096:
        return []
    out = _readings16(v) + [v.translate(_ROT13_TABLE),
                            _atbash(v)]
    lowered = v.casefold()
    if any(w in lowered for w in
           ("alfa", "alpha", "bravo", "papa", "whisky",
            "whiskey", "sierra", "tango", "foxtrot")):
        out.append(_NATO_RUN_RE.sub(
            lambda m: "".join(
                _NATO_WORDS.get(w, "x")
                for w in re.split(r"[ -]", m.group(0).lower())
                if w), v))
    if any("⠁" <= ch <= "⣿" for ch in v):
        out.append("".join(
            _BRAILLE_LETTERS.get(ch, ch) for ch in v))
    for match in list(_CHUNKED_RE.finditer(v))[:10]:
        joined = re.sub(r"[ .\-_:]", "", match.group(0))
        if len(joined) < 12:
            continue
        for decoder in (lambda t: base64.b64decode(
                t + "=" * (-len(t) % 4), validate=True),
                        bytes.fromhex):
            try:
                plain = decoder(joined).decode("utf-8")
            except Exception:  # noqa: BLE001, S112
                continue
            if plain.isprintable():
                out.append(plain)
    out.append(v[::-1])
    if "=" in v:
        try:
            out.append(quopri.decodestring(
                v.encode("utf-8", "ignore")).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    for tok in _TOKEN8_RE.findall(v):
        compact = tok.strip(".,;:()[]{}\"'")
        if len(compact) < 8 or len(compact) > 1024:
            continue
        raw = None
        if len(compact) % 2 == 0 and _HEX_TOKEN_RE.fullmatch(
                compact):
            try:
                raw = bytes.fromhex(compact)
            except ValueError:
                raw = None
        if raw is None and _B32_TOKEN_RE.fullmatch(compact):
            try:
                raw = base64.b32decode(
                    compact + "=" * (-len(compact) % 8))
            except Exception:  # noqa: BLE001
                raw = None
        if raw is None and _B64_TOKEN_RE.fullmatch(compact):
            try:
                raw = base64.b64decode(
                    compact + "=" * (-len(compact) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
        if raw is not None:
            try:
                word = raw.decode("utf-8", "strict")
            except UnicodeDecodeError:
                continue
            if word.isprintable():
                out.append(word)
    return out


# Cen18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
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
_CEN18_AUTH = frozenset((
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
_CEN18_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN18_HONEST_PAIR = _CEN18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_CEN18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen18_dechunk(body):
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
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen18_decodes(cand):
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


def _cen18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cen18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN18_FOLD))
            out.add(decoded.translate(
                _CEN18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen18_dechunk(token):
        for word in _cen18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen18_dechunk(word):
                for word2 in _cen18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen18_transforms(low):
            out.add(word)
    return out


def _cen18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN18_MORSE for p in parts):
            return "".join(_CEN18_MORSE[p] for p in parts)
    return ""


def _cen18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN18_AUTH and b in _CEN18_STEM
                    and (a, b) not in _CEN18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN18_STEM and (
                        a, rest) not in _CEN18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN18_DISSENT
                or compact in _CEN18_DISSENT
                or any(p in reading
                       for p in _CEN18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen18_transforms_case(word):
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

def _cen18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen18_morse_reading(text.strip())
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen18_transforms(
                            word.lower()):
                        if _cen18_judge_reading(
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
                for twin in _cen18_transforms_case(
                        cand_body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen18_transforms(body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen18_token_readings(label):
            if _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen18_token_readings(_head):
            if _reading in _CEN18_SECRET or \
                    _cen18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN18_AUTH
                    and tails & _CEN18_STEM):
                _auth17 = heads & _CEN18_AUTH
                _stem17 = tails & _CEN18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen18_token_readings(tokens[0]):
            if reading != low and _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cen18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CEN18_SKEL = {}
for _w in (_CEN18_AUTH | _CEN18_STEM | _CEN18_DISSENT
           | _CEN18_SECRET):
    _sk = _cen18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CEN18_SKEL and _CEN18_SKEL[_sk] != _w:
            _CEN18_SKEL[_sk] = ""
        else:
            _CEN18_SKEL[_sk] = _w
_CEN18_SKEL = {k: v for k, v in _CEN18_SKEL.items() if v}
_CEN18_VOCAB = (_CEN18_AUTH | _CEN18_STEM
                | _CEN18_DISSENT | _CEN18_SECRET)


def _cen18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CEN18_VOCAB or not word.isalpha():
        return ""
    hit = _CEN18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CEN18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CEN18_VOCAB:
            return cand
    return ""


def _cen18_codepoint_readings(text):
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


def _cen18_morse18_reading(text):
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
        if all(p in _CEN18_MORSE for p in norm):
            return "".join(_CEN18_MORSE[p] for p in norm)
    return ""


def _cen18_chunkrev_bodies(text):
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


def _cen18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cen18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cen18_codepoint_readings(token):
        out.add(word)
    morse = _cen18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cen18_chunkrev_bodies(token):
        for word in _cen18_decodes(body):
            out.add(word.lower())
            for word2 in _cen18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cen18_transforms_case(cand):
                for word in _cen18_decodes(twin):
                    out.add(word.lower())
    return out


def _cen18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cen18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note" for w in collapsed]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cen18_codepoint_readings(text):
        if _cen18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cen18_codepoint_readings(head))
            heads.add(_cen18_morse18_reading(head))
            heads |= _cen18_token_extra(head.strip())
            heads |= _cen18_token_readings(head.strip())
            if heads & _CEN18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cen18_morse18_reading(text)
    if morse and _cen18_judge_reading(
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
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cen18_codepoint_readings(head.strip())
                    or _cen18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CEN18_AUTH                         and tail.lower() not in _CEN18_STEM:
                    _heads = _cen18_token_readings(
                        head.strip())
                    _tails = _cen18_token_readings(
                        tail.strip())
                    if any(
                            a in _CEN18_AUTH
                            and b in _CEN18_STEM
                            and (a, b) not in
                            _CEN18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cen18_token_extra(head.strip())
            heads |= set(_cen18_codepoint_readings(head))
            tails = _cen18_token_extra(tail.strip())
            tails |= set(_cen18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CEN18_AUTH and b in _CEN18_STEM
                   and (a, b) not in _CEN18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CEN18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cen18_chunkrev_bodies(text):
        for word in _cen18_decodes(body):
            if _cen18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cen18_decodes(word):
                if _cen18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cen18_transforms_case(body):
                for word in _cen18_decodes(twin):
                    if _cen18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Cen17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CEN17_AUTH = frozenset((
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
_CEN17_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cen17_decodes(cand):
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


def _cen17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen17_token_readings(token):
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
            out.add(decoded.translate(_CEN17_FOLD))
            out.add(decoded.translate(
                _CEN17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen17_dechunk(token):
        for word in _cen17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen17_dechunk(word):
                for word2 in _cen17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen17_transforms(low):
            out.add(word)
    return out


def _cen17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN17_MORSE for p in parts):
            return "".join(_CEN17_MORSE[p] for p in parts)
    return ""


def _cen17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN17_AUTH and b in _CEN17_STEM
                    and (a, b) not in _CEN17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN17_STEM and (
                        a, rest) not in _CEN17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN17_DISSENT
                or compact in _CEN17_DISSENT
                or any(p in reading
                       for p in _CEN17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen17_transforms_case(word):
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

def _cen17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen17_judge_reading(
            low, True, prose, secret_only)
    if _cen17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen17_morse_reading(text.strip())
    if morse and _cen17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen17_transforms(
                            word.lower()):
                        if _cen17_judge_reading(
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
                for twin in _cen17_transforms_case(
                        cand_body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen17_transforms(body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen17_token_readings(label):
            if _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cen17_token_readings(_head):
            if _reading in _CEN17_SECRET or \
                    _cen17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN17_AUTH
                    and tails & _CEN17_STEM):
                _auth17 = heads & _CEN17_AUTH
                _stem17 = tails & _CEN17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen17_token_readings(tokens[0]):
            if reading != low and _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


# Numeric token metric (census17): token_count=42 is
# a counter, token_count=<secret> is a leak; the
# secret regex alone flagged the counter (and its
# rot13 candidate token_pbhag=42).
_TOKEN_METRIC17_RE = re.compile(
    r"(?i)\btokens?[-_][a-z]+\s*[:=]\s*"
    r"\d+(?:\.\d+)?\b")


def _dress_claim(v: str) -> bool:
    """Encoded/confusable/duplicate-JSON dissent, secret
    or roster claim riding a census detail/reason."""
    # perf23c: duplicate readings (rot13 of an honest label
    # normalizes back to a reading already judged) judge
    # once.
    _restore16()
    if type(v) is str and (_cen17_bad(v, prose=True)
            or _cen18_bad(v, prose=True)):
        return True
    texts = [v]
    seen = {v}
    for cand in [v] + _decoded_candidates(v):
        text = _normalized_text(cand)
        if text not in seen:
            seen.add(text)
            texts.append(text)
    for text in texts:
        text = _TOKEN_METRIC17_RE.sub("metric", text)
        if _SECRET_DRESS_RE.search(text) \
                or _BARE_PASS_RE.search(text) \
                or _AUTHORITY_CLAIM_RE.search(text) \
                or _PHRASE_DISSENT_RE.search(text) \
                or _PHRASE_CLAIM_RE.search(text):
            return True
        tokens = _LOWER_TOKEN_RE.findall(text.casefold())
        if tokens and all(len(t) == 1 for t in tokens) \
                and "orderwasnotfilled" in "".join(tokens):
            return True
        # NATO/braille runs decode without word spaces
        # (census15b): the joined letters still spell it.
        compact = "".join(tokens)
        if any(phrase in compact for phrase in
               ("donottrade", "nevertrade", "familiesvote",
                "allplaybooksshadow", "orderwasnotfilled",
                "playbooksnevertrade", "censusshadow",
                "familiesvoting", "censusvotes")):
            return True
    stripped = v.strip()
    if stripped.startswith("{"):
        dup = []

        def _pairs(pairs):
            keys = [k for k, _v in pairs]
            if len(keys) != len(set(keys)):
                dup.append(True)
            return dict(pairs)

        try:
            json.loads(stripped, object_pairs_hook=_pairs)
        except Exception:  # noqa: BLE001,S110 - not JSON
            pass
        if dup:
            return True
    return False


_ASCII_PRINTABLE_RE = re.compile(r"[!-~ ]+")


def _clean_str(v, cap=200):
    # Format chars (Cf: bidi controls, word joiner, grapheme
    # joiner) are printable to isprintable yet invisible in
    # render — line-injection dress (census7b).
    if type(v) is not str or not v or len(v) > cap \
            or v != v.strip():
        return None
    # perf22b: ASCII printable is exactly [!-~ ] (the
    # isprintable space exception); Cf/specials non-ASCII.
    if v.isascii():
        if not _ASCII_PRINTABLE_RE.fullmatch(v):
            return None
    elif not all(ch.isprintable()
                 and unicodedata.category(ch) != "Cf"
                 and ch not in "\u034f\u115f\u1160\uffa0"
                 for ch in v):
        return None
    if _SECRET_DRESS_RE.search(v) \
            or _PHRASE_DISSENT_RE.search(v) \
            or _PHRASE_CLAIM_RE.search(v) \
            or _dress_claim(v):
        return None
    return v


def _parse_ts(v):
    """(UTC-naive datetime, was-aware) or None: full datetime
    (a bare date is no bar), plausible era (2999/1970 stamps
    are forged or stale evidence, never a live census bar).
    Awareness is part of the stamp's identity (census7b):
    producer stamps all derive from one frame index, so a
    naive row inside an aware snapshot (or the reverse) is
    a stamp from a different clock, never comparable."""
    if type(v) is not str or not v or len(v) > 64 \
            or ":" not in v or not v.isascii():
        return None
    # perf22b: parse/era/awareness memoised (bar stamps
    # repeat across sections); the future check below
    # stays per call, exactly.
    parsed = _parse_ts_cached(v)
    if parsed is None:
        return None
    out, aware = parsed
    # No future bar (census8b): a 2099 stamp recorded a
    # census that has not happened; +2d covers broker
    # server-clock lead over UTC.
    if out > datetime.now(timezone.utc).replace(tzinfo=None) \
            + timedelta(days=2):
        return None
    return out, aware


@functools.lru_cache(maxsize=4096)
def _parse_ts_cached(v: str):
    try:
        out = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    if out.year < 2000:
        return None
    aware = out.tzinfo is not None
    if aware:
        out = out.astimezone(timezone.utc).replace(tzinfo=None)
    return out, aware


def _row_ts_ok(v, bar_ts) -> bool:
    """Optional row stamp: absent/None is the older card shape;
    present must parse, share the census bar's awareness,
    and never postdate it (future evidence inside a
    recorded snapshot)."""
    if v is None:
        return True
    parsed = _parse_ts(v)
    return parsed is not None and parsed[1] == bar_ts[1] \
        and parsed[0] <= bar_ts[0]


def _instant(v):
    """Canonical instant for row identity (census11c): the
    same bar respelled "2026-12-17 09:45:00" beside
    "2026-12-17T09:45:00" is one row, not two."""
    parsed = _parse_ts(v) if v is not None else None
    return parsed[0].isoformat() if parsed else v


def _stored_rows(v):
    """Exact list/tuple rows, snapshotted once (census8b):
    a list subclass claiming __len__ 0 while iterating
    duplicate/forged rows validated one set and
    identity-checked another — junk container, no rows."""
    if type(v) in (list, tuple):
        return list(v)
    return None


_TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
               "H1": 3600, "H4": 14400, "D1": 86400,
               "W1": 604800, "MN1": 2678400}


def _age_ok(v, bar_ts, frame, bars) -> bool:
    """Row stamp age against the census bar: a taxonomy hit
    9 bars ago stamped in 2020, or a block freshest from
    years back, is forged freshness (census8b).  Generous
    (3x bar spacing + 2d weekend slack); unknown frame
    cannot judge age."""
    if v is None or not _row_ts_ok(v, bar_ts):
        return v is None
    tf_s = _TF_SECONDS.get(frame)
    if tf_s is None:
        return True
    age = (bar_ts[0] - _parse_ts(v)[0]).total_seconds()
    return age <= max(bars * tf_s * 3 + 172800,
                      400 * 86400)


def _price(v):
    # Gold price envelope (census11b, the assessment
    # renderer's 50..100000): a cents / x1000 / /1000
    # foreign-scale range recorded as a premium read —
    # ratio checks alone wave any scale through.
    f = _num(v)
    return f if f is not None and 50.0 <= f <= 100000.0 \
        else None


def _ratio_ok(hi, lo) -> bool:
    """A dealing range / block band / pattern geometry spanning
    orders of magnitude (epsilon low, 1e12 high) is forged
    scale, not a gold read; 10x is generous for every family."""
    return hi is not None and lo is not None and lo > 0 \
        and hi >= lo and hi <= 10.0 * lo


def _chart_row_ok(row, bar_ts, frame=None) -> bool:
    if not _plain_dict(row, _ROW_KEYS, exact=True):
        return False
    kind = dict.get(row, "kind")
    if type(kind) is not str \
            or _CHART_KINDS.get(kind) != _exact_int(
                dict.get(row, "direction")) \
            or type(dict.get(row, "status")) is not str \
            or dict.get(row, "status") not in ("active",
                                               "broken"):
        return False
    levels = [_price(dict.get(row, k)) if k in row
              and dict.get(row, k) is not None else None
              for k in ("neckline", "extreme", "target")]
    if any(k in row and dict.get(row, k) is not None
           and _price(dict.get(row, k)) is None
           for k in ("neckline", "extreme", "target")):
        return False
    present = [f for f in levels if f is not None]
    if present and not _ratio_ok(max(present), min(present)):
        return False
    return _age_ok(dict.get(row, "formed_bar_ts"),
                   bar_ts, frame, 200)


def _block_row_ok(key, row, bar_ts, frame=None) -> bool:
    if not _plain_dict(row, _ROW_KEYS, exact=True):
        return False
    kind = dict.get(row, "kind")
    direction = _exact_int(dict.get(row, "direction"))
    kinds = _BLOCK_KINDS[key]
    if type(kind) is not str or kind not in kinds \
            or direction not in (-1, 1) \
            or kinds[kind] not in (None, direction):
        return False
    top = _price(dict.get(row, "top"))
    bottom = _price(dict.get(row, "bottom"))
    if not _ratio_ok(top, bottom):
        return False
    level = dict.get(row, "level")
    if level is not None:
        level = _price(level)
        if level is None or not bottom <= level <= top:
            return False
    return _age_ok(dict.get(row, "bar_ts"), bar_ts,
                   frame, 90)


def _peer_ok(peer, *, available) -> bool:
    if not _plain_dict(peer, _ROW_KEYS, exact=True) \
            or dict.get(peer, "available") is not available:
        return False
    if not available:
        return all(dict.get(peer, k) is None
                   for k in ("trend", "percentile", "ratio"))
    trend = dict.get(peer, "trend")
    pct = dict.get(peer, "percentile")
    ratio = dict.get(peer, "ratio")
    return ("trend" in peer and "percentile" in peer
            and "ratio" in peer
            and (trend is None
                 or _exact_int(trend) in (-1, 0, 1))
            and (pct is None
                 or (_num(pct) is not None
                     and 0.0 <= _num(pct) <= 100.0))
            and (ratio is None
                 or (_num(ratio) is not None
                     and _num(ratio) > 0)))


def _section_ok(key, sec, bar_ts, frame=None) -> bool:
    """Content shape of one family section (census5a/6a): a
    bare {"status": "recorded"} claimed a family was read when
    nothing was — and so did bare/forged ROWS inside a sound
    section, duplicate rows double-counted, and a forged
    available peer.  Counts/fields that lie are not recorded."""
    if not _plain_dict(sec, _SECTION_KEYS[key], exact=True):
        return False
    status = dict.get(sec, "status")
    if type(status) is not str:
        return False
    if status == "unavailable":
        if _clean_str(dict.get(sec, "reason"), cap=500) is None:
            return False
        # An unavailable section carrying a recorded payload
        # (active rows, a count, an available peer) is
        # claiming a read it disowns (census8b).  RS is the
        # one producer shape that carries its peers/score
        # fields while unavailable — both peers unavailable.
        if key != "relative_strength":
            return set(sec) <= {"status", "reason"}
        if not set(sec) <= {"status", "reason", "frame",
                            "dollar", "silver", "score"} \
                or dict.get(sec, "score") is not None \
                or (dict.get(sec, "frame") is not None
                    and (type(dict.get(sec, "frame")) is not str
                         or dict.get(sec, "frame") != "H1")):
            return False
        return all(
            dict.get(sec, peer) is None or _peer_ok(
                dict.get(sec, peer), available=False)
            for peer in ("dollar", "silver"))
    if status != "recorded":
        return False
    if key == "chart_patterns":
        active = _stored_rows(dict.get(sec, "active"))
        event = dict.get(sec, "event")
        if active is None \
                or len(active) > 128 \
                or not all(_chart_row_ok(r, bar_ts, frame)
                           for r in active) \
                or (event is not None
                    and not _chart_row_ok(event, bar_ts, frame)):
            return False
        # Identity is kind/direction/status/formed bar; the
        # older card shape carries no formed stamp, so its
        # levels distinguish two same-kind patterns.
        identities = [
            (dict.get(r, "kind"), dict.get(r, "direction"),
             dict.get(r, "status"),
             _instant(dict.get(r, "formed_bar_ts"))
             or (dict.get(r, "neckline"),
                 dict.get(r, "extreme"),
                 dict.get(r, "target"))) for r in active]
        if len(set(identities)) != len(identities):
            return False
        if event is not None:
            # The event is the pattern completing on this
            # bar: duplicating an active row, or the same
            # kind formed on the same bar with the opposite
            # status, is one pattern counted twice / a
            # contradiction (census11c).
            ev = (dict.get(event, "kind"),
                  dict.get(event, "direction"),
                  dict.get(event, "status"),
                  _instant(dict.get(event, "formed_bar_ts"))
                  or (dict.get(event, "neckline"),
                      dict.get(event, "extreme"),
                      dict.get(event, "target")))
            if ev in identities:
                return False
            if any(i[0] == ev[0] and i[3] == ev[3]
                   and i[2] != ev[2] for i in identities):
                return False
        return True
    if key == "premium_discount":
        eq = _price(dict.get(sec, "eq"))
        hi = _price(dict.get(sec, "range_high"))
        lo = _price(dict.get(sec, "range_low"))
        zone = dict.get(sec, "zone")
        allowed = _exact_int(dict.get(sec, "allowed_direction"))
        # EQ is the range midpoint by definition
        # (live/patterns.premium_discount, census8b): an
        # eq at the range high claiming discount/long is
        # forged geometry.
        if not _ratio_ok(hi, lo) or eq is None \
                or not lo <= eq <= hi \
                or abs(eq - (hi + lo) / 2.0) \
                > max(0.02 * (hi - lo), 1e-9) \
                or type(zone) is not str \
                or (zone, allowed) not in (("premium", -1),
                                           ("discount", 1)):
            return False
        ote_low = dict.get(sec, "ote_low")
        ote_high = dict.get(sec, "ote_high")
        if (ote_low is None) != (ote_high is None):
            return False
        if ote_low is not None:
            ote_low = _price(ote_low)
            ote_high = _price(ote_high)
            # The OTE band hugs the dealing range (the owner's
            # 2115 card carries it just below range_low); a band
            # at a foreign scale is forged, an inverted band
            # is corrupt.
            if ote_low is None or ote_high is None \
                    or ote_low > ote_high \
                    or ote_low < 0.5 * lo \
                    or ote_high > 2.0 * hi \
                    or ote_high - ote_low > hi - lo:
                return False
        ote_50 = dict.get(sec, "ote_50")
        if ote_50 is not None:
            ote_50 = _price(ote_50)
            if ote_50 is None or not lo <= ote_50 <= hi:
                return False
        detail = dict.get(sec, "detail")
        return detail is None or _clean_str(detail) is not None
    if key in ("breaker_blocks", "mitigation_blocks"):
        count = _exact_int(dict.get(sec, "count"))
        freshest = _stored_rows(dict.get(sec, "freshest"))
        # Count must carry rows (census8b): count=1000 with
        # an empty freshest claimed blocks no row evidences
        # (older cards ship fewer than min(3, n) rows).
        if count is None or not 0 <= count <= 1000 \
                or freshest is None \
                or len(freshest) > min(count, 3) \
                or (count > 0 and not freshest) \
                or not all(_block_row_ok(key, r, bar_ts, frame)
                           for r in freshest):
            return False
        identities = [
            (dict.get(r, "kind"), _price(dict.get(r, "top")),
             _price(dict.get(r, "bottom")),
             _instant(dict.get(r, "bar_ts")))
            for r in freshest]
        if len(set(identities)) != len(identities):
            return False
        # Band jitter within a tick on the same bar is the
        # same block respelled (census11c).
        for i, a in enumerate(identities):
            for b in identities[i + 1:]:
                if a[0] == b[0] and a[3] == b[3] \
                        and abs(a[1] - b[1]) <= 0.05 \
                        and abs(a[2] - b[2]) <= 0.05:
                    return False
        return True
    if key == "relative_strength":
        # Producer contract: recorded only when the dollar peer
        # actually read; silver has no live feed and is never
        # available; score is the mean of available trends, so
        # with one peer it equals that peer's trend.
        frame = dict.get(sec, "frame")
        if (frame is not None
                and (type(frame) is not str or frame != "H1")) \
                or not _peer_ok(dict.get(sec, "dollar"),
                                available=True) \
                or not _peer_ok(dict.get(sec, "silver"),
                                available=False):
            return False
        score = dict.get(sec, "score")
        if score is None:
            return True
        score = _num(score)
        trend = _exact_int(
            dict.get(dict.get(sec, "dollar"), "trend"))
        return score is not None and -1.0 <= score <= 1.0 \
            and (trend is None or score == float(trend))
    if key == "candles":
        engulfing = dict.get(sec, "engulfing")
        taxonomy = _stored_rows(dict.get(sec, "taxonomy"))
        if not _plain_dict(engulfing, _ROW_KEYS,
                           exact=True) \
                or _exact_int(dict.get(engulfing, "direction")) \
                not in (-1, 0, 1) \
                or taxonomy is None \
                or len(taxonomy) > 128:
            return False
        for field in ("checked", "detector"):
            value = dict.get(engulfing, field)
            if value is not None \
                    and _clean_str(value) is None:
                return False
        identities = set()
        for row in taxonomy:
            if not _plain_dict(row, _ROW_KEYS, exact=True):
                return False
            name = dict.get(row, "name")
            bars_ago = _exact_int(dict.get(row, "bars_ago"))
            bar_index = dict.get(row, "bar_index")
            if type(name) is not str \
                    or _TAXONOMY_DIRECTIONS.get(name) \
                    != _exact_int(dict.get(row, "direction")) \
                    or bars_ago is None \
                    or not 0 <= bars_ago < 10 \
                    or (bar_index is not None
                        and (_exact_int(bar_index) is None
                             or _exact_int(bar_index) < 0)) \
                    or not _age_ok(dict.get(row, "bar_ts"),
                                   bar_ts, frame,
                                   bars_ago + 2):
                return False
            # Freshness identity (census7b): bars_ago 0 IS
            # the census bar; a stale stamp claiming fresh
            # (or a fresh stamp claiming old) is forged.
            row_ts = dict.get(row, "bar_ts")
            if row_ts is not None and (
                    (bars_ago == 0)
                    != (_parse_ts(row_ts)[0] == bar_ts[0])):
                return False
            identity = (name, bars_ago)
            if identity in identities:  # counted twice
                return False
            identities.add(identity)
        # Engulfing reconciliation (census11c): a taxonomy
        # engulfing completing on the census bar and the
        # engulfing direction are one fact stated twice;
        # disagreement (or a claimed none) is forged.
        eng_dir = _exact_int(dict.get(engulfing, "direction"))
        for row in taxonomy:
            if dict.get(row, "bars_ago") == 0 and dict.get(
                    row, "name") in ("bullish_engulfing",
                                     "bearish_engulfing") \
                    and eng_dir != _exact_int(
                        dict.get(row, "direction")):
                return False
        return True
    return False


# Callback pin/restore (census16b): a callback or a
# rebinding of a judge/vocabulary mid-validation must
# not blind the checks that follow it.  Originals are
# captured here; every entry seam restores first, and
# the snapshot's status/frame/count fields are pinned
# and restored if a callback rewrote them past checks.
_PIN16 = tuple(
    (name, globals()[name],
     dict(globals()[name])
     if type(globals()[name]) is dict else None)
    for name in (
        "_dress_claim", "_cen17_bad", "_cen18_bad", "_clean_str",
        "_section_ok",
        "_decoded_candidates", "_readings16",
        "_readings16_uncached", "_canonical16",
        "_AUTHORITY_CLAIM_RE", "_COUNT16_RE",
        "_SECRET_DRESS_RE", "_BARE_PASS_RE",
        "_PHRASE_DISSENT_RE", "_PHRASE_CLAIM_RE",
        "_DRESS_LABELS", "_CHART_KINDS",
        "_TAXONOMY_DIRECTIONS", "_BLOCK_KINDS",
        "_SECTION_KEYS", "_TOP_KEYS", "_CENSUS_SECTIONS",
        "RECORDED_ONLY_REASONS", "CENSUS_READ_NAMES"))


def _restore16() -> None:
    for name, value, copied in _PIN16:
        if copied is not None and value != copied:
            value.clear()
            value.update(copied)
        if globals().get(name) is not value:
            globals()[name] = value


def _pin_fields16(census):
    """(container, key, present, value) for the identity
    fields a callback could rewrite past their checks:
    status/frame/basis/bar_ts and section status/count/
    frame.  Only exact str/int/None values pin."""
    pinned = []
    if type(census) is not dict:
        return pinned
    containers = [(census, ("status", "frame", "basis",
                            "bar_ts", "reason"))]
    for key in _CENSUS_SECTIONS:
        sec = dict.get(census, key)
        if type(sec) is dict:
            containers.append(
                (sec, ("status", "count", "frame")))
    for container, keys in containers:
        for key in keys:
            present = key in container
            value = dict.get(container, key)
            if value is None or type(value) in (str, int):
                pinned.append(
                    (container, key, present, value))
    return pinned


def _restore_fields16(pinned) -> bool:
    """True when a pinned field was rewritten; the
    original is restored either way."""
    mutated = False
    for container, key, present, value in pinned:
        now_present = key in container
        now = dict.get(container, key)
        if now_present != present or type(now) is not \
                type(value) or now != value:
            mutated = True
            if present:
                container[key] = value
            elif now_present:
                del container[key]
    return mutated


def census_reads(census: dict | None, direction: int) -> tuple[list, dict]:
    """Net one census snapshot into judgment reads.

    Returns (reads, contribution).  No census family currently
    earns a read (see the module docstring), so reads is always
    empty and the contribution block names every family
    recorded-only with its measured reason.  ``direction`` is
    accepted for signature stability with the judgment call
    site.  Junk/forged snapshots degrade to not_recorded —
    never a raise on the judgment path, never a recorded claim
    the evidence does not carry.
    """
    _restore16()
    pinned = _pin_fields16(census)
    try:
        result = _census_reads(census)
    except Exception:  # noqa: BLE001 — fail closed, never crash
        result = [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    _restore16()
    if _restore_fields16(pinned):
        # A callback rewrote status/frame/count past
        # their checks (census16b): restored above, and
        # the snapshot does not read recorded.
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    return result


def _census_reads(census) -> tuple[list, dict]:
    if type(census) is not dict or not census:
        return [], {
            "status": "absent",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    if not _plain_dict(census, _TOP_KEYS, exact=True) \
            or type(dict.get(census, "status")) is not str \
            or dict.get(census, "status") != "recorded":
        return [], {
            "status": "not_recorded",
            # Reason is rendered downstream: clean one line or
            # the honest default, never injected card text.
            "reason": (_clean_str(dict.get(census, "reason"),
                                  cap=500)
                       or "census unavailable"),
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    # Frame identity (census7b): the producer stamps a known
    # timeframe or "unknown"; a forged/missing label is not
    # a recorded census.
    if type(dict.get(census, "frame")) is not str \
            or dict.get(census, "frame") not in (
            "M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1",
            "MN1", "unknown"):
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    # Basis/reason identity (census11c): the producer basis
    # states no family votes; a restored snapshot claiming
    # a voting basis, a junk basis, or a reason beside
    # "recorded" is a forged decision claim.  Absent basis
    # is the older card shape and stays recorded.
    basis = dict.get(census, "basis")
    # Exact str only (census15b): an evil basis object's
    # __eq__ claimed the honest basis while its callback
    # rewrote status/frame past their checks.
    if basis is not None and (type(basis) is not str
                              or basis != (
            "detector reads on the frame as held at emit "
            "time; recorded evidence only — no census "
            "family carries decision weight "
            "(execution/census_reads.py, measured)")):
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    if dict.get(census, "reason") is not None:
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    bar_ts = _parse_ts(dict.get(census, "bar_ts"))
    sections = [(key, dict.get(census, key))
                for key in _CENSUS_SECTIONS]
    if bar_ts is None \
            or not any(type(sec) is dict
                       and type(dict.get(sec, "status")) is str
                       and dict.get(sec, "status") == "recorded"
                       for _key, sec in sections) \
            or any(not _section_ok(
                       key, sec, bar_ts,
                       dict.get(census, "frame"))
                   for key, sec in sections):
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }
    return [], {
        "status": "recorded",
        "voted": [],
        "recorded_only": dict(RECORDED_ONLY_REASONS),
    }
