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
import functools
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
_AUTHORITY_CLAIM_RE = re.compile(
    r"(?i)\b(?:owner[- ]approved|approved\s+by\s+"
    r"(?:the\s+)?owner|officially\s+(?:verified|approved|"
    r"certified)|verified\s+by\s+(?:the\s+)?(?:owner|"
    r"audit)|official\s+(?:verdict|count|registry))\b"
    r"[^.\n]{0,60}?\b(?:votes?|voting|trade|trading|"
    r"live[- ]money|real\s+money|shadow|recorded[- ]only|"
    r"138|140)\b")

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


def _decoded_candidates(v: str) -> list:
    if len(v) > 4096:
        return []
    out = [v.translate(_ROT13_TABLE), _atbash(v)]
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


def _dress_claim(v: str) -> bool:
    """Encoded/confusable/duplicate-JSON dissent, secret
    or roster claim riding a census detail/reason."""
    # perf23c: duplicate readings (rot13 of an honest label
    # normalizes back to a reading already judged) judge
    # once.
    texts = [v]
    seen = {v}
    for cand in [v] + _decoded_candidates(v):
        text = _normalized_text(cand)
        if text not in seen:
            seen.add(text)
            texts.append(text)
    for text in texts:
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
                "allplaybooksshadow", "orderwasnotfilled")):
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
                or dict.get(sec, "frame") not in (None, "H1"):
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
    try:
        return _census_reads(census)
    except Exception:  # noqa: BLE001 — fail closed, never crash
        return [], {
            "status": "not_recorded",
            "reason": "census snapshot incomplete — family "
                      "sections missing or unreadable",
            "voted": [],
            "recorded_only": dict(RECORDED_ONLY_REASONS),
        }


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
