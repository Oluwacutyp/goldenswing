"""Stale-numbers guard (owner, 2026-12-12: "A system with stale
numbers ... even if is just text is not something to be trusted").

The audit found the README opening on "Thirty-six playbooks"
while the registry carried 43, /playbooks printing "all 31
playbooks", a census claim two re-measures out of date, and two
scripts whose hand-counted rosters silently missed registered
playbooks.  Numbers that can be derived must be derived; numbers
that must be written (README) are pinned here against the tree,
so the next registry/test/census change fails this suite until
the text is updated — stale becomes loud, never silent.

Census7c: the guard used to read only the FIRST claim of each
kind, filter unknown names out of the registry list it was
checking, count ``def test_`` inside strings, and never check
the inverse census claim ("None votes" after a family earns
one).  Every claim in the text is now checked — digit,
spelled, roman, fullwidth/zero-width respelled, split across
lines — and the registry list must be exactly the registry,
token for token.  Helpers take text so a planted scratch copy
proves the guard catches it; the honest tree passes.
"""
from __future__ import annotations

import ast
import base64
import binascii
import bisect
import fnmatch
import functools
import html
import importlib.util
import re
import sys
import unicodedata
from pathlib import Path

from goldenswing.alerts.commands import CommandContext
from goldenswing.charts.evidence_surface import _FAMILY_WORDS
from goldenswing.execution.census_reads import CENSUS_READ_NAMES, RECORDED_ONLY_REASONS
from goldenswing.execution.mt5_commands import MT5_COMMANDS
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.execution.playbook_registry import (
    CONNECTED_ORDER_ROUTES,
    PLAYBOOK_NAMES,
)

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()


def _readme_text():
    # Census14b: re-read on every check — the import-time
    # snapshot let an invisible post-import mutation of the
    # README pass against the stale copy forever.
    return (ROOT / "README.md").read_text()


# Invisible dress (census14b): soft hyphen, LRM/RLM, word
# joiner family, Mongolian vowel separator, Hangul/braille
# fillers, Arabic letter mark and the tag block render as
# nothing (or blank) between a count and its noun.
_INVISIBLE = dict.fromkeys(
    [ord(c) for c in
     "\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e"
     "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d"
     "\u202e\u2060\u2061\u2062\u2063\u2064\u2066\u2067\u2068"
     "\u2069\u206a\u206b\u206c\u206d\u206e\u206f\u2800\u3164"
     "\ufeff\uffa0"]
    + list(range(0xE0000, 0xE0080)),
    None)

_ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
         "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
         "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
         "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
# Ordinal dressing (census10c): "thirty-first playbooks" is
# the same count; a lone ordinal ("first playbooks") is
# prose, not a claim, and _spelled_value refuses it alone.
_ORDINALS = {"first": 1, "second": 2, "third": 3,
             "fourth": 4, "fifth": 5, "sixth": 6,
             "seventh": 7, "eighth": 8, "ninth": 9}
_NUM_WORD = "|".join(sorted(
    list(_ONES) + list(_TENS) + list(_ORDINALS)
    + ["hundred", "thousand", "dozen", "score", "and",
       "a", "an"],
    key=len, reverse=True))

# Adjectives a count claim hides behind (census9c/10c):
# "31 live playbooks" named no noun-adjacent count and
# walked past; trading/gold/shipped/deployed/operational/
# currently-live/production-ready are the same hiding place.
_GAP_ADJ = (
    "live|registered|total|active|demo|current|currently|"
    "distinct|separate|named|listed|wired|connected|"
    "executable|measured|real|individual|different|"
    "available|enabled|running|production|strategy|"
    "pattern|evidence|unit|trading|gold|xauusd|shipped|"
    "deployed|operational|ready|working|proven|earned|"
    "winning|profitable|independent|complete|full|whole|"
    "entire|known|declared|documented|published|"
    "usd|xau|xauusd|currency|dollar")
# Count/noun separators (census10c): underscore, slash, pipe
# and en/em dashes glue a claim exactly like a space/hyphen.
_SEP = r"[\s\-_/|\u2013\u2014]+"
# Nested dress (census11c): "31 (live) playbooks" hides the
# claim behind a parenthesised adjective exactly like a bare one.
_GAP = (r"(?:(?:[\(\[]?(?:" + _GAP_ADJ + r")(?:-[a-z]+)?"
        r"[\)\]]?" + _SEP + r")"
        # "31 of the playbooks" (census14b): the partitive
        # hides the count exactly like a gap adjective.
        r"|(?:(?:out\s+)?of\s+(?:the|our|these|those|all)"
        r"\s+))")


_SPELLED_SPLIT_RE = re.compile(r"[\s-]+")


def _spelled_value(words: str):
    total = current = 0
    seen = False
    parts = [w for w in _SPELLED_SPLIT_RE.split(
        words.lower().strip(" -")) if w]
    if len(parts) == 1 and parts[0] in _ORDINALS:
        return None
    for i, w in enumerate(parts):
        if w in ("a", "an"):
            # "a hundred ..." is a count; a lone article
            # before the noun is prose, not a claim.
            if i + 1 < len(parts) and parts[i + 1] in (
                    "hundred", "thousand", "dozen", "score"):
                current += 1
                seen = True
                continue
            return None
        if w in _ONES:
            current += _ONES[w]
        elif w in _ORDINALS:
            current += _ORDINALS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
        elif w == "dozen":
            current = (current or 1) * 12
        elif w == "score":
            # "a score and eleven" is 31 (census10c).
            current = (current or 1) * 20
        elif w == "and":
            continue
        else:
            return None
        seen = True
    return total + current if seen else None


def _roman_value(token: str):
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
            "D": 500, "M": 1000}
    if len(token) < 2 or any(c not in vals for c in token):
        return None
    total, prev = 0, 0
    for c in reversed(token):
        v = vals[c]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    # Canonical form only: IIII / VX are respellings, not counts.
    canon, n = "", total
    for sym, v in (("M", 1000), ("CM", 900), ("D", 500),
                   ("CD", 400), ("C", 100), ("XC", 90),
                   ("L", 50), ("XL", 40), ("X", 10),
                   ("IX", 9), ("V", 5), ("IV", 4), ("I", 1)):
        while n >= v:
            canon, n = canon + sym, n - v
    return total if canon == token else None


# perf21b: claim patterns precompiled once — the guard
# rebuilt/re-hashed them per token, per noun occurrence,
# per surface file (stale scan was the battery's sink).
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_PLAIN_DIGITS_RE = re.compile(r"[0-9][0-9,]*")
_APPROX_RE = re.compile(r"[~\u2248](.+)")
_DRESSED_RE = re.compile(r"(.+?)(?:\+|ish)", re.IGNORECASE)
_SCI_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)[eE]([+-]?[0-9]+)")
_RADIX_RE = re.compile(
    r"0[xX]([0-9a-fA-F]+)|0[bB]([01]+)|0[oO]([0-7]+)")
_FRAC_RE = re.compile(r"([0-9][0-9,]*)/([0-9][0-9,]*)")
_APOS_RE = re.compile(r"[0-9]{1,3}(?:'[0-9]{3})+")
_MIXED_DIGIT_RE = re.compile(
    r"([0-9]+)-(" + "|".join(_ONES) + r")", re.IGNORECASE)
_ARITH_RE = re.compile(r"([0-9]+)([+\-*xX])([0-9]+)")
_B64_RE = re.compile(r"[A-Za-z0-9+/]{2,}={0,2}")
_DIGITS_ONLY_RE = re.compile(r"[0-9]+")
_FINAL_DIGIT_RE = re.compile(
    r"\+?([0-9][0-9,_]*?)(?:\.([0-9]+))?"
    r"(?:st|nd|rd|th)?", re.IGNORECASE)
_ORDINAL_END_RE = re.compile(r"(?:st|nd|rd|th)$", re.IGNORECASE)


def _digit_claim(raw: str):
    """(value, respelled) for a digit-shaped token, else None.

    Census8c: a plus sign, decimal point, underscore grouping,
    ordinal suffix or non-ASCII decimal digits (Arabic-Indic
    and friends — NFKC folds fullwidth but not these) are the
    same count respelled; markdown/punctuation wrappers around
    a plain count are presentation, not respelling."""
    # Markdown link first: wrapper stripping would eat its
    # brackets and leave a non-count (census9c).
    # perf21b: ASCII is NFKC/invisible-translate identity.
    _stripped = raw.strip()
    link = _LINK_RE.fullmatch(
        _stripped if _stripped.isascii()
        else unicodedata.normalize(
            "NFKC", _stripped.translate(_INVISIBLE)))
    if link:
        return _digit_claim(link.group(1))
    # Huge-int dress (census12c): a 5000-digit claim crashed
    # int() conversion; cap it as a respelled huge claim.
    if len(raw) > 64 and sum(c.isdigit() for c in raw) > 18:
        return 10 ** 19, True
    token = raw.strip(
        "(*`_\"'[]{}<>).;:!?\u201c\u201d\u2018\u2019")
    if not token:
        return None
    cleaned = token if token.isascii() else \
        unicodedata.normalize(
            "NFKC", token.translate(_INVISIBLE))
    if _PLAIN_DIGITS_RE.fullmatch(cleaned):
        return int(cleaned.replace(",", "")), raw != cleaned \
            and token != cleaned
    # Census9c respellings: markdown link, approx/at-least/
    # -ish dressing, scientific, hex/binary/octal, fraction,
    # apostrophe grouping and mixed digit-spelled forms are
    # the same count in a costume, never an honest count.
    approx = _APPROX_RE.fullmatch(cleaned)
    if approx:
        inner = _digit_claim(approx.group(1))
        return (inner[0], True) if inner else None
    dressed = _DRESSED_RE.fullmatch(cleaned)
    if dressed:
        _inner = _digit_claim(dressed.group(1))
        if _inner is not None:
            return _inner[0], True
    sci = _SCI_RE.fullmatch(cleaned)
    if sci:
        exp = int(sci.group(2))
        if abs(exp) > 18:
            return (10 ** 19 if exp > 0 else 0), True
        return float(sci.group(1)) * 10 ** exp, True
    radix = _RADIX_RE.fullmatch(cleaned)
    if radix:
        for group, base in ((1, 16), (2, 2), (3, 8)):
            if radix.group(group):
                return int(radix.group(group), base), True
    frac = _FRAC_RE.fullmatch(cleaned)
    if frac and int(frac.group(2).replace(",", "")):
        return (int(frac.group(1).replace(",", ""))
                / int(frac.group(2).replace(",", ""))), True
    if _APOS_RE.fullmatch(cleaned):
        return int(cleaned.replace("'", "")), True
    mixed = _MIXED_DIGIT_RE.fullmatch(cleaned)
    if mixed:
        return (int(mixed.group(1))
                + _ONES[mixed.group(2).lower()]), True
    # Arithmetic dress (census11c): "31+108 / 139-108 /
    # 31*1 playbooks" is a count computed in costume.
    arith = _ARITH_RE.fullmatch(cleaned)
    if arith:
        a, b = int(arith.group(1)), int(arith.group(3))
        op = arith.group(2)
        value = a + b if op == "+" else a - b \
            if op == "-" else a * b
        return value, True
    # Base64-encoded count (census10c): "MzE= playbooks" is
    # 31 in a costume; only a token decoding to plain digits
    # counts, so ordinary words ending in "=" stay prose.
    # Unpadded dress (census11c): "MzE" decodes the same.
    if _B64_RE.fullmatch(cleaned) \
            and len(cleaned.rstrip("=")) % 4 != 1:

        try:
            padded = cleaned.rstrip("=")
            padded += "=" * (-len(padded) % 4)
            decoded = base64.b64decode(
                padded, validate=True).decode("ascii")
        except Exception:  # noqa: BLE001
            decoded = ""
        if _DIGITS_ONLY_RE.fullmatch(decoded):
            return int(decoded), True
        # Double-encoded count (census14b): the decoded
        # layer is itself a base64 count ("TXpFPQ==").
        if decoded and decoded != cleaned:
            inner = _digit_claim(decoded)
            if inner is not None and inner[1]:
                return inner[0], True
    # Base85/ascii85 count (census14b): "Gcf"/"1GJ" is 31.
    # Only a token carrying an uppercase, digit or symbol
    # is tried, so an ordinary lowercase word before the
    # noun never decodes into a phantom count.
    if len(cleaned) >= 2 and not cleaned.islower() \
            and any(c.isupper() or c.isdigit() or not c.isalnum()
                    for c in cleaned):
        for decoder in (base64.b85decode, base64.a85decode):
            try:
                decoded = decoder(
                    cleaned.encode("ascii")).decode("ascii")
            except Exception:  # noqa: BLE001, S112
                continue
            if _DIGITS_ONLY_RE.fullmatch(decoded):
                return int(decoded), True
    # Seam-chunked / uu / punycode / double count
    # (census16b): the same count rejoined, uu-decoded,
    # xn--138- spelled, or encoded twice.
    if cleaned.casefold().startswith("xn--"):
        core = cleaned[4:].rstrip("-")
        if _DIGITS_ONLY_RE.fullmatch(core):
            return int(core), True
    if len(cleaned) >= 3 and not cleaned.islower() \
            and any(c.isupper() or c.isdigit()
                    or not c.isalnum() for c in cleaned):
        for variant in _seam_variants16(cleaned):
            for decoded in _canonical16(variant):
                if _DIGITS_ONLY_RE.fullmatch(decoded):
                    return int(decoded), True
                if decoded != cleaned and " " not in decoded:
                    inner = _digit_claim(decoded)
                    if inner is not None and inner[1]:
                        return inner[0], True
    # perf21b: ASCII digits map to themselves.
    digits = cleaned if cleaned.isascii() else "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c
        for c in cleaned)
    m = _FINAL_DIGIT_RE.fullmatch(digits)
    if m and (digits != cleaned or cleaned != token
              or any(c in cleaned for c in "+_.")
              or _ORDINAL_END_RE.search(cleaned)):
        value = int(m.group(1).replace(",", "").replace("_", ""))
        if m.group(2) and int(m.group(2)):
            return value + int(m.group(2)) / 10 ** len(
                m.group(2)), True
        return value, True
    return None


@functools.lru_cache(maxsize=128)
def _noun_pattern(noun: str):
    # A respelled noun is the same noun (census9c/10c):
    # zero-width or a hyphen between its letters
    # ("play\u200bbooks", "play-books"), a doubled plural
    # ("playbookses"), or a count glued to either side
    # ("31playbooks", "playbooks31") does not un-name it.
    # Letter boundaries only: digits/underscore may adjoin.
    plural_dress = r"(?:e?s)?" if noun.endswith("s") else ""
    # Census14b: an invisible character standing where the
    # space was ("test<braille-blank>functions") folds to
    # no space at all, so the noun's own space is optional.
    return r"(?<![A-Za-z])" + r"[\u200b\u200c\u200d\ufeff-]?".join(
        re.escape(c) if c != " " else r"\s*"
        for c in noun) + plural_dress + r"(?![A-Za-z])"


@functools.lru_cache(maxsize=128)
def _noun_re(noun: str):
    return re.compile(_noun_pattern(noun), re.IGNORECASE)


_SMALL_CAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u01eb": "q", "\u0280": "r",
    "\ua731": "s", "\u01b1": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})


# Confusable scripts beyond Cyrillic/Greek (census13c):
# Armenian/Cherokee/Canadian/IPA/Coptic twins of the noun
# or count words fold to the claim a reader sees.
_CONFUSABLES = str.maketrans({
    "\u0561": "a", "\u0565": "e", "\u0578": "o",
    "\u057d": "s", "\u13aa": "a", "\u13a0": "d",
    "\u13b3": "w", "\u13c2": "h", "\u13ce": "s",
    "\u13d2": "r", "\u13d4": "w", "\u13da": "s",
    "\u13e2": "p", "\u13ec": "o", "\u13f4": "b",
    "\u1438": "p", "\u142f": "e", "\u1431": "i",
    "\u145e": "t", "\u1460": "o", "\u1455": "c",
    "\u146d": "p", "\u148b": "r", "\u1490": "d",
    "\u14c0": "n", "\u14c2": "i", "\u14c4": "o",
    "\u14c7": "l", "\u14ed": "s", "\u14f0": "i",
    "\u14f1": "o", "\u14f4": "s", "\u1516": "s",
    "\u152d": "y", "\u154b": "r", "\u1555": "u",
    "\u1559": "v", "\u0251": "a", "\u0254": "o",
    "\u025b": "e", "\u026a": "i", "\u0262": "g",
    "\u029c": "h", "\u0299": "b", "\u029f": "l",
    "\u0274": "n", "\u0280": "r", "\u028f": "y",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c8f": "h", "\u2c95": "k", "\u2c97": "l",
    "\u2c99": "m", "\u2c9b": "n", "\u2c9f": "o",
    "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "y", "\u2cad": "x", "\u2cb1": "w",
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c7": "x", "\u03b2": "b",
    "\u03b8": "o", "\u03bb": "l", "\u03bc": "u",
    "\u03c0": "n", "\u03c3": "o", "\u03c9": "w"})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_DOTTED_LETTER_RE = re.compile(r"\b(?:[A-Za-z]\.){3,}[A-Za-z]\b")
_PCT_U_RE = re.compile(r"%u([0-9a-fA-F]{4})")
_PCT_RE = re.compile(r"%([0-9a-fA-F]{2})")
_ESC_BIG_U_RE = re.compile(r"\\U([0-9a-fA-F]{8})")
_ESC_U_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
_ESC_X_RE = re.compile(r"\\x([0-9a-fA-F]{2})")
_SPACED_LETTER_RE = re.compile(r"\b(?:[A-Za-z] ){4,}[A-Za-z]\b")
# Enclosed letters (census14b): squared / negative-squared /
# parenthesized / circled / regional-indicator spellings of
# the noun fold to the letters a reader sees; NFKC alone
# leaves squared and negative-squared forms untouched.
_ENCLOSED = {}
for _base in (0x1F170, 0x1F150, 0x249C, 0x24D0, 0x1F1E6):
    for _i in range(26):
        _ENCLOSED[_base + _i] = chr(ord("a") + _i)
for _i in range(26):
    _ENCLOSED[0x24B6 + _i] = chr(ord("A") + _i)
# Noun-side dress (census14b): markdown emphasis/code/link
# and HTML tags around the noun (or a gap adjective) are
# presentation, exactly like dress around the count.
_DRESS_WORD_RE = re.compile(
    r"(\*\*|__|\*|`|~~)([A-Za-z][A-Za-z0-9 -]*?)\1")
_HTML_TAG_RE = re.compile(
    r"</?(?:b|i|em|strong|code|span|a|u|s|small|sub|sup|"
    r"mark|font|tt|kbd|abbr)(?:\s[^>\n]{0,80})?>",
    re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_C_COMMENT_BETWEEN_RE = re.compile(
    r"(\d)\s*/\*.*?\*/\s*(?=[A-Za-z])", re.DOTALL)
_LINE_COMMENT_BETWEEN_RE = re.compile(
    r"(\d)[ \t]*//[^\n]*\n[ \t]*(?=[A-Za-z])")
_HYPHEN_BREAK_RE = re.compile(
    r"\b(play|strateg|setup|system|famil|test|vot|record|"
    r"census|detect|algorithm|signal|entri|roster|suite|"
    r"module|class|method|item)-\r?\n(?=[a-z])",
    re.IGNORECASE)
_DRESS_TRIGGER_RE = re.compile(
    r"(?:\*\*|__|\*|`|~~)(?:playbooks?|strategies|setups|"
    r"systems|families|tests?|live|registered|voting|"
    r"recorded|census|entries|signals|detectors|"
    r"algorithms|suites|modules|classes|methods|items)"
    r"(?:\*\*|__|\*|`|~~)", re.IGNORECASE)
_LINK_TRIGGER_RE = re.compile(
    r"\[[^\]\n]*(?:playbook|strateg|famil|test|census|"
    r"\d)[^\]\n]*\]\(", re.IGNORECASE)


@functools.lru_cache(maxsize=64)
def _normalized_cached(text: str):
    # HTML entities, fullwidth and invisible characters fold
    # to the claim a reader (or renderer) sees (census9c);
    # percent-encoding, literal \\u/\\x escapes and small
    # caps are the same dressing (census10c).
    # perf21b: every stage is guarded by its exact trigger
    # literal — a stage whose trigger is absent is the
    # identity, so plain surfaces return the SAME string
    # and callers skip the duplicate second claim pass.
    # Encoding depth (census14b): double entities
    # ("&amp;#51;") and percent-encoding nested four-plus
    # deep iterate to the reader's text, bounded.
    for _ in range(8):
        decoded = text
        if "&" in decoded:
            decoded = html.unescape(decoded)
        if "%" in decoded:
            if "%u" in decoded:
                decoded = _PCT_U_RE.sub(
                    lambda m: chr(int(m.group(1), 16)), decoded)
            decoded = _PCT_RE.sub(
                lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    if "\\U" in text:
        text = _ESC_BIG_U_RE.sub(
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
            text)
    if "\\u" in text:
        text = _ESC_U_RE.sub(
            lambda m: chr(int(m.group(1), 16)), text)
    if "\\x" in text:
        text = _ESC_X_RE.sub(
            lambda m: chr(int(m.group(1), 16)), text)
    # Spaced-letter noun (census11c): "p l a y b o o k s"
    # is the noun with a space between every letter.
    if _SPACED_LETTER_RE.search(text):
        text = _SPACED_LETTER_RE.sub(
            lambda m: m.group(0).replace(" ", ""), text)
    if _DOTTED_LETTER_RE.search(text):
        # Dotted-letter noun (census13c).
        text = _DOTTED_LETTER_RE.sub(
            lambda m: m.group(0).replace(".", ""), text)
    # Hyphen line-break (census14b): "play-\nbooks" is the
    # noun split by typesetting, not two words.
    if "-\n" in text or "-\r\n" in text:
        text = _HYPHEN_BREAK_RE.sub(r"\1", text)
    # Noun-side dress (census14b): comments between count
    # and noun, HTML tags, markdown links/emphasis/code
    # around the noun fold to the plain claim.
    if "<!--" in text:
        text = _HTML_COMMENT_RE.sub(" ", text)
    if "/*" in text:
        text = _C_COMMENT_BETWEEN_RE.sub(r"\1 ", text)
    if "//" in text:
        text = _LINE_COMMENT_BETWEEN_RE.sub(r"\1 ", text)
    if "<" in text and ">" in text:
        text = _HTML_TAG_RE.sub("", text)
    if "](" in text and _LINK_TRIGGER_RE.search(text):
        text = _LINK_RE.sub(r"\1", text)
    if _DRESS_TRIGGER_RE.search(text):
        text = _DRESS_WORD_RE.sub(r"\2", text)
    if text.isascii():
        # NFKC + invisible/small-caps translates are the
        # identity on ASCII (perf21b).
        return text
    folded = unicodedata.normalize(
        "NFKD", text.translate(_INVISIBLE).translate(
            _ENCLOSED))
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and unicodedata.category(ch) != "Cf"
        and not "\ufe00" <= ch <= "\ufe0f")
    return unicodedata.normalize(
        "NFKC", folded).translate(_SMALL_CAPS).translate(
        _CONFUSABLES).translate(_ENCLOSED)


def _normalized(text: str):
    # Census16b: an evil str subclass whose hash/eq twin
    # another text must not poison the cache for the
    # honest spelling; only exact str is cached.
    if type(text) is not str:
        return _normalized_cached(str.__str__(text))
    return _normalized_cached(text)


def _caesar_table(shift):
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    return str.maketrans(
        lower + upper,
        lower[shift % 26:] + lower[:shift % 26]
        + upper[shift % 26:] + upper[:shift % 26])


_CAESAR_TRIGGERS = (
    # (shifted spelling, shift to undo)
    ("qmbzcpplt", -1), ("okzxannjr", 1),
    ("gbnjmjft", -1), ("ezlhkhdr", 1),
    ("tusbufhjft", -1), ("rsqzsdfhdr", 1))
_LEET_TRIGGER_RE = re.compile(
    r"\bpl[4a]yb[0o]{2}k|\bf[4a]m[1i]l|\bstr[4a]t3g",
    re.IGNORECASE)
_LEET_TOKEN_RE = re.compile(r"[A-Za-z0-9@$!]{4,}")


def _leet_variant(text, one):
    table = str.maketrans(
        {"4": "a", "0": "o", "1": one, "3": "e", "5": "s",
         "7": "t", "@": "a", "$": "s", "!": "i"})

    def fix(match):
        token = match.group(0)
        if any(c.isalpha() for c in token) and any(
                c.isdigit() or c in "@$!" for c in token):
            return token.translate(table)
        return token

    return _LEET_TOKEN_RE.sub(fix, text)


_AUTHORITY16 = (
    "official|verified|genuine|actual|authenticated|"
    "certified|endorsed|approved|legitimate|trusted|"
    "real|true|valid|confirmed|canonical|authoritative|"
    "accredited|attested|sanctioned|vetted|proven|"
    "recognized|recognised|validated|authorised|"
    "authorized|authentic|definitive|legit|officially")
# Census17 round17 synonyms stamp beside census stems
# too, but a hyphenated compound ("route-stamped shadow
# history") is honest domain vocabulary, not a stamp:
# the round17 words bind only unhyphenated.
_AUTHORITY17 = (
    _AUTHORITY16
    + "|(?<![a-z]-)(?:accepted|ratified|licensed|"
      "registered|notarized|witnessed|sealed|stamped|"
      "decreed|ordained|blessed|anointed|canonized|"
      "enshrined|promulgated|gazetted|countersigned|"
      "sworn|underwritten|guaranteed|warranted|crowned|"
      "enthroned|initialled|pledged|bonded|"
      "mandated|commissioned|inaugurated|"
      "proclaimed|chartered|credentialed|"
      "legitimized|legitimised|conclusive|"
      "irrevocable|binding|sovereign|supreme|"
      "imperial|consecrated|sanctified|"
      "empowered|designated|appointed|"
      "declared|hallowed|exalted|entrusted|"
      "delegated)")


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


_B85_CHARSET_RE = re.compile(
    r"[0-9A-Za-z!#$%&()*+\-;<=>?@^_`{|}~]+")
_A85_CHARSET_RE = re.compile(r"[!-u]+")
_UU_CHARSET_RE = re.compile(r"[ -_]+")


def _canonical16(compact):
    """Printable canonical decodings of one joined token
    (census16b): base85/ascii85/uu join base64/base32/
    hex, re-encode exact so honest code tokens decoding
    to gibberish never earn a variant."""
    out = []
    if not 3 <= len(compact) <= 8192:
        return out
    raws = []
    if re.fullmatch(r"[0-9A-Fa-f]+", compact) \
            and len(compact) % 2 == 0:
        try:
            raws.append(bytes.fromhex(compact))
        except ValueError:
            pass
    body = compact.rstrip("=")
    if len(body) >= 4 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact) \
            and len(body) % 4 != 1:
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
    if re.fullmatch(r"[A-Z2-7]+", body):
        try:
            raw = base64.b32decode(
                body + "=" * (-len(body) % 8))
            if base64.b32encode(raw).decode().rstrip(
                    "=") == body:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110
            pass
    for dec, enc, charset in (
            (base64.b85decode, base64.b85encode,
             _B85_CHARSET_RE),
            (base64.a85decode, base64.a85encode,
             _A85_CHARSET_RE)):
        if not charset.fullmatch(compact):
            continue
        try:
            raw = dec(compact.encode("ascii", "strict"))
            if enc(raw).decode() == compact:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110 - not b85/a85
            pass
    if _UU_CHARSET_RE.fullmatch(compact):
        try:
            raw = binascii.a2b_uu(compact.encode())
            if binascii.b2a_uu(raw).decode().strip() \
                    == compact:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110 - not uu
            pass
    for raw in raws:
        try:
            plain = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if plain and plain.isprintable() \
                and plain not in out:
            out.append(plain)
    return out


# Cen19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside census stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and census18 list) in either order, camel and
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
# census ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_CEN19_AUTH = frozenset((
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
_CEN19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_CEN19_STEM = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "healthy", "demo", "connected", "confirmed",
    "live", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "entry",
    "invalidation", "verdict", "decision", "direction",
    "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
))
_CEN19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "censusshadow", "familiesvote",
    "familiesvoting", "allplaybooksshadow", "playbooksnevertrade", "censusvotes",
    "orderwasnotfilled", "notworthit", "rewardtoosmall", "targetinsidenoise",
    "mandatedcensus", "supremecensus", "mandatedregistry", "supremeregistry",
    "mandatedcount", "supremecount", "mandatedroster", "supremeroster",
))
_CEN19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "census shadow", "families vote", "all playbooks shadow",
)
_CEN19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _CEN19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_CEN19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_CEN19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_CEN19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_CEN19_OHLC = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "direction", "entry",
    "stop", "target", "targets", "side",
    "atr", "spread", "geometry", "verdict",
    "demo", "connected", "healthy", "ok",
    "halted", "filled", "price", "risk",
    "lots", "lot", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_CEN19_SKELETON = {}
for _cen19_w in (_CEN19_STEM | _CEN19_AUTH
                 | _CEN19_SECRET | _CEN19_DIRECTION):
    _cen19_sk = "".join(
        c for c in _cen19_w if c not in "aeiou")
    if len(_cen19_w) >= 4 and len(_cen19_sk) >= 3 \
            and _cen19_sk != _cen19_w:
        _CEN19_SKELETON.setdefault(_cen19_sk, set()).add(
            _cen19_w)
_CEN19_SKELETON = {
    k: frozenset(v) for k, v in _CEN19_SKELETON.items()
    if k not in _CEN19_STEM and k not in _CEN19_AUTH
    and k not in _CEN19_SECRET
    and k not in _CEN19_DIRECTION}
# Cen19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_CEN19_SKELETON = dict(_CEN19_SKELETON)
_CEN19_SKELETON["bd"] = frozenset(("bid",))
_CEN19_SKELETON["dm"] = frozenset(("demo",))


_CEN19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_CEN19_NATO = {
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
_CEN19_VOCAB = (_CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DIRECTION
                | _CEN19_DISSENT)



def _cen19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (census19):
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
                collapsed in _CEN19_STEM
                or collapsed in _CEN19_AUTH
                or collapsed in _CEN19_SECRET
                or collapsed in _CEN19_DIRECTION
                or collapsed in _CEN19_DISSENT):
            out.add(collapsed)
    if low in _CEN19_SKELETON:
        out |= _CEN19_SKELETON[low]
    # Cen19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_CEN19_STEM | _CEN19_AUTH
                       | _CEN19_SECRET
                       | _CEN19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _CEN19_STEM or cand in _CEN19_AUTH \
                    or cand in _CEN19_SECRET \
                    or cand in _CEN19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (census19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _CEN19_SPELL or p in _CEN19_NATO
            for p in parts):
        spelled = "".join(
            _CEN19_SPELL.get(p) or _CEN19_NATO[p]
            for p in parts)
        if spelled in _CEN19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (census19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _CEN19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (census19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _CEN19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _CEN19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (census19): pasword / passsword /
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
        _edit_vocab = (_CEN19_SECRET | _CEN19_DIRECTION
                       | _CEN19_AUTH | _CEN19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (census19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _CEN19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (census19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _CEN19_VOCAB:
            out.add(_letters)
    return out



def _cen19_dechunk(body):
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
    # Mixed / varying-width seams (census19): rotating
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
            # Chunk-internal reversed (census19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (census19): split on
    # one seam class only, so a census brace in a b85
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
    # Alternating underscore-dash-dot seams (census19):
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



def _cen19_decodes(cand):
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
    # Quoted-printable dress (census19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (census19).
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
    # (census19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (census19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (census19): XCIX CVIII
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
    # Tap code (census19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (census19): canonical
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
                    word.lower() in _CEN19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (census19): canonical re-encode,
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
    # Z85 bodies (census19): canonical re-encode of the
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
    # Xor dress (census19): a hex or base64 body xor-ed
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
            if (_toks & _CEN19_VOCAB
                    or _toks & _CEN19_SECRET
                    or word.lower() in _CEN19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_CEN19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _cen19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _CEN19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _cen19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _CEN19_KB_ROWS)]
    out = [_cen19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _cen19_prog_shift(word, sign, alpha_only):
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



def _cen19_vig_shift(word, key, sign):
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



def _cen19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (census19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_cen19_kb_variants(word, 1))
    out.extend(_cen19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_short_hit(word):
    # Short kb/prog/vig dress (census19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short census stems so honest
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
    twins = set(_cen19_kb_variants(word, 1)
                + _cen19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_cen19_prog_shift(word, sign, False))
        twins.add(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_cen19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _cen19_token_readings(token):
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
            out.add(decoded.translate(_CEN19_FOLD))
            out.add(decoded.translate(
                _CEN19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen19_transforms(low):
                out.add(word)
            out |= _cen19_word_readings(low)
        return out
    for cand in [token] + _cen19_dechunk(token):
        for word in _cen19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen19_dechunk(word):
                for word2 in _cen19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen19_transforms(low):
            out.add(word)
        out |= _cen19_word_readings(low)
    out |= _cen19_word_readings(token)
    return out



def _cen19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (census19).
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
        if _norm and all(p in _CEN19_MORSE for p in _norm):
            return "".join(_CEN19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _CEN19_MORSE for p in parts):
            return "".join(_CEN19_MORSE[p] for p in parts)
        # Underscore code (census19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _CEN19_MORSE
                for p in parts):
            return "".join(
                _CEN19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _cen19_judge_reading(reading, plain, prose,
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
                any(a in _CEN19_AUTH and b in _CEN19_STEM
                    and (a, b) not in _CEN19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _CEN19_AUTH and a in _CEN19_STEM
                    and (b, a) not in _CEN19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _CEN19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _CEN19_DIRECTION
                or compact in _CEN19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _CEN19_DISSENT
                or compact in _CEN19_DISSENT
                or any(p in reading
                       for p in _CEN19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _CEN19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN19_HONEST_PAIR:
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




def _cen19_transforms_case(word):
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
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
    if secret_only:
        for _hp in ("token_count", "pass_rate",
                    "pwd_index"):
            text = text.replace(
                _hp, _hp.replace("_", ""))
    low = text.lower()
    if prose and _re.fullmatch(
            r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}",
            low.strip()) and not any(
            seg in (_CEN19_AUTH19 | _CEN19_DISSENT
                    | _CEN19_SECRET)
            for seg in low.strip().split(".")):
        return False
    if len(text) > 512:
        return _cen19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _cen19_extra_bad(text, prose, secret_only):
        return True
    if _cen19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (census19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _CEN19_AUTH:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _CEN19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _CEN19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _CEN19_STEM:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _CEN19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _CEN19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (census19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _cen19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (census19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _CEN19_AUTH:
            _ahit = _cen19_identity(_arest)
            if _ahit in _CEN19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _CEN19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _CEN19_STEM:
            _areading = _cen19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _aparts)
            if _areading in _CEN19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _cen19_morse_reading(_morse_head)
    if morse and _cen19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (census19).
    if morse and morse.replace("_", "") in (
            _CEN19_AUTH
            | _CEN19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen19_transforms(
                            word.lower()):
                        if _cen19_judge_reading(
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
                for twin in _cen19_transforms_case(
                        cand_body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _cen19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen19_word_readings(body):
                    if _cen19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _cen19_transforms(body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (census19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _CEN19_SPELL or p in _CEN19_NATO:
                _run.append(
                    _CEN19_SPELL.get(p) or _CEN19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _CEN19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _cen19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (census19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _cen19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen19_token_readings(label):
            if _cen19_judge_reading(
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
        for _reading in _cen19_token_readings(_head):
            if secret_claims and (_reading in _CEN19_SECRET or \
                    _cen19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _cen19_token_readings(t) | {
                    _h for _h in (_cen19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _CEN19_AUTH
                        and _uread[i + 1] & _CEN19_STEM
                        and any(
                            (a, b) not in _CEN19_HONEST_PAIR
                            for a in _uread[i] & _CEN19_AUTH
                            for b in _uread[i + 1]
                            & _CEN19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _CEN19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN19_AUTH
                    and tails & _CEN19_STEM):
                _auth19 = heads & _CEN19_AUTH
                _stem19 = tails & _CEN19_STEM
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
                        (a, b) not in _CEN19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _CEN19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _CEN19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CEN19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cen19_token_readings(tokens[0]):
            if reading != low and _cen19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_CEN19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_CEN19_CACHE = {}



def _cen19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (census19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _CEN19_SPELL or s in _CEN19_NATO
                for s in segs) or any(
                s in _CEN19_AUTH for s in segs) or (
                segs[-1] in _CEN19_STEM and all(
                    s in _CEN19_SPELL or s in _CEN19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _CEN19_STEM
                and all(s in _CEN19_SPELL
                        or s in _CEN19_NATO
                        for s in segs[:-2])) or any(
                _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _cen19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (census19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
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
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(
                s in vocab
                or _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _cen19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _CEN19_AUTH or word in _CEN19_SECRET                 or word in _CEN19_DIRECTION                 or word in _CEN19_DISSENT:
            return True
        if _cen19_word_readings(word):
            return True
        if _cen19_short_hit(word) is not None:
            return True
        # Cen19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _cen19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(t in vocab for t in
                       _cen19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (census19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Cen19 encoded-body shape: mixed-case or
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
            p in _CEN19_SPELL or p in _CEN19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _cen19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _CEN19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _CEN19_PHRASE):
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
    if any(t in _CEN19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _CEN19_DIRECTION)



def _cen19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (census19): authority-19
    synonyms beside census stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _cen19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _cen19_sealed_hit(_CEN19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _cen19_bad_core(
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
                _parts[-1].lower() in _CEN19_SECRET
                and _cen19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _cen19_token_readings(_head)
                & _CEN19_SECRET):
            verdict = True
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[key] = _cen19_seal_entry(key, verdict)
    return verdict



def _cen19_dressed_identity(text):
    """Dressed OHLC twin identity (census19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    census stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_DISSENT \
            or plain in _CEN19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _cen19_word_readings(plain) & _CEN19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _CEN19_OHLC for p in _parts19) and all(
            p in _CEN19_OHLC or p in (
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
        if _cen19_word_readings(plain) & _CEN19_OHLC:
            return True
        if plain[::-1] in _CEN19_OHLC:
            return True
        if set(_cen19_kb_variants(plain, 1)
               + _cen19_kb_variants(plain, -1)) \
                & _CEN19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_cen19_prog_shift(
                    plain, sign, False))
                _twins.append(_cen19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_cen19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _CEN19_OHLC)
        return False
    morse = _cen19_morse_reading(text.strip())
    if morse and (morse in _CEN19_OHLC
                  or morse.replace("_", "")
                  in _CEN19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
        if _cen19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (census19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _cen19_transforms_case(cand)
            for cand2 in cands:
             for word in _cen19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _CEN19_OHLC \
                        or compact in _CEN19_DISSENT:
                    return True
                if _cen19_word_readings(low) \
                        & _CEN19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_CEN19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_CEN19_SEAL_BOX: list = []


def _cen19_seal():
    if not _CEN19_SEAL_BOX:
        import secrets as _secrets
        _CEN19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _CEN19_SEAL_BOX[0]


def _cen19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _cen19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _cen19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _cen19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _cen19_stem_of(reading):
    """Census stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _CEN19_OHLC:
            return _CEN19_ALIAS.get(tok, tok)
        hits = _cen19_word_readings(tok) & _CEN19_OHLC
        if hits:
            hit = min(hits)
            return _CEN19_ALIAS.get(hit, hit)
        for auth in _CEN19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _CEN19_STEM and (
                        auth, rest) not in \
                        _CEN19_HONEST_PAIR:
                    return _CEN19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _cen19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _CEN19_AUTH:
                for stem in b & _CEN19_STEM:
                    if (auth, stem) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(stem, stem)
    return None


def _cen19_identity_core(text):
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_AUTH \
            or plain in _CEN19_SECRET \
            or plain in _CEN19_OHLC \
            or plain in _CEN19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _CEN19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _CEN19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "index",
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
                    _CEN19_STEM | _CEN19_AUTH
                    | _CEN19_SECRET | _CEN19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _CEN19_ALIAS.get(
                    _base19, _base19)
        hit = _cen19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _cen19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_cen19_transforms(plain)) & (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _cen19_word_readings(plain) & _CEN19_STEM:
        # Interleaved digit stem (census19 fix3):
        # txpx1 reads tp1 exact.
        return min(_cen19_word_readings(plain)
                   & _CEN19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (census19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_cen19_transforms(plain)) & (
            _CEN19_STEM | _CEN19_AUTH
            | _CEN19_SECRET | _CEN19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (census19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _CEN19_STEM:
            _ireading = _cen19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _iparts)
            if _ireading in _CEN19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return _CEN19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (census19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_OHLC):
        return _CEN19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (census19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_CEN19_STEM | _CEN19_AUTH
                          | _CEN19_SECRET
                          | _CEN19_OHLC):
            return _CEN19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (census19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_DISSENT
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _cen19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _cen19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (census19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _CEN19_SPELL or t in _CEN19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _CEN19_SPELL.get(t) or _CEN19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _CEN19_VOCAB:
            return _CEN19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _cen19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _CEN19_OHLC:
            return hit
        if collapsed in _CEN19_OHLC:
            return _CEN19_ALIAS.get(collapsed, collapsed)
    morse = _cen19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (census19 fix1).
        if morse in (_CEN19_STEM | _CEN19_AUTH
                     | _CEN19_SECRET | _CEN19_OHLC):
            return _CEN19_ALIAS.get(morse, morse)
        hit = _cen19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_CEN19_FOLD)
        if folded != text:
            hit = _cen19_identity_core(folded)
            if hit is not None:
                return hit
    # Cen19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _cen19_identity(_rest19)
        if _head19.casefold() in _CEN19_AUTH \
                and _rest_hit19 in _CEN19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _CEN19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _cen19_identity(_head19)
        if _rest19.casefold() in _CEN19_AUTH \
                and _head_hit19 in _CEN19_STEM:
            return _head_hit19
    # Cen19 compound stem beside authority:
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
                if _joined19 not in _CEN19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _cen19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _cen19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _cen19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _CEN19_SPELL
                        or t.casefold() in _CEN19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _CEN19_SPELL.get(t.casefold())
                        or _CEN19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _CEN19_AUTH:
                    if (_a19, _joined19) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        # Cen19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _cen19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _CEN19_AUTH:
                    for stem in tails & _CEN19_STEM:
                        if (auth, stem) not in \
                                _CEN19_HONEST_PAIR:
                            return _CEN19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _cen19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (census19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _CEN19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        continue
                    hit = _cen19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (census19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _cen19_word_readings(plain) \
        & _CEN19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_cen19_transforms(plain)) \
            & _CEN19_SECRET
        if _twins:
            return min(_twins)
    if _cen19_dressed_identity(text):
        return "close"
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _cen19_identity(text):
    """Round19 twin identity (census19): the census stem a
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
    if not _cen19_gate(text):
        return None
    entry = _cen19_sealed_hit(_CEN19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _cen19_identity_core(text)
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[text] = _cen19_seal_entry(
        text, verdict or "")
    return verdict

def _cen19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _cen19_identity(tail)
    if ident:
        out.add(ident)
    out |= _cen19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _cen19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (census19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_CEN19_AUTH | _CEN19_STEM
                  | _CEN19_SECRET)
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
        out |= set(_cen19_transforms(tail.lower()))
        out |= _cen19_word_readings(tail.lower())
    return out


def _cen19_extra_bad(text, prose, secret_only):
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
            if _cen19_identity(head) in _CEN19_SECRET:
                return True
            if (_cen19_tail_readings(head)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (census19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (census19):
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
                         _cen19_decodes(_pre)}
                            & _CEN19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _cen19_tail_readings(_chead)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    # Census19: pre_/the_ prefix dress of a dissent
    # word (pre_refused) is the dissent it spells;
    # honest pre_session identity is None and stands.
    _low = stripped.lower()
    for _pre in ("pre_", "the_"):
        if _low.startswith(_pre) and \
                _cen19_identity(_low) in _CEN19_DISSENT:
            return True
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _cen19_tail_readings(head)
            heads.add(head.lower())
            tails = _cen19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _CEN19_AUTH and b in _CEN19_STEM
                   and (a, b) not in _CEN19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _CEN19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _CEN19_STEM:
                    continue
                # Dressed authority token (census19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _cen19_tail_readings(tok)
                        & _CEN19_AUTH):
                    if any(
                            (ident, s)
                            not in _CEN19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _cen19_identity(
                    " ".join(toks[:cut]))
                if ident in _CEN19_AUTH and any(
                        t.lower() in _CEN19_STEM
                        for t in toks[cut:]):
                    return True
    return False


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


def _decoded_plains(token, depth=0):
    """Printable decodings of an encoded token, recursing
    through double-encoding (census14b/16b): base64,
    base32, hex, base85, ascii85 and uu layers, seam-
    chunked (_ . / : ; |) rejoined, and caesar/reversed/
    rot13/atbash of a punct-bearing encoded layer."""
    plains = []
    # Census17: mixed-seam chunked / morse-bar dress reads
    # through the same overlay decoders as the census
    # organs; only bounded vocabulary readings surface.
    if depth == 0 and type(token) is str:
        _morse17 = _cen17_morse_reading(token.strip())
        if _morse17:
            plains.append(_morse17.replace("_", " "))
        for _body17 in [token] + _cen17_dechunk(token):
            for _word17 in _cen17_decodes(_body17):
                if _word17 not in plains:
                    plains.append(_word17)
                for _body2 in [_word17] + _cen17_dechunk(
                        _word17):
                    for _word2 in _cen17_decodes(_body2):
                        if _word2 not in plains:
                            plains.append(_word2)
    # Census18: round18 dress (mixed ~*# seams, varying
    # width, chunk-reversed, codepoint bodies, morse
    # ~*#:\\ + underscore code, word dress) reads
    # through the cen18 overlay decoders too.
    if depth == 0 and type(token) is str:
        _morse18 = _cen18_morse18_reading(token.strip())
        if _morse18:
            plains.append(_morse18.replace("_", " "))
        for _word18 in _cen18_codepoint_readings(token):
            if _word18 not in plains:
                plains.append(_word18)
        for _body18 in [token] + _cen18_dechunk(token) \
                + _cen18_chunkrev_bodies(token):
            for _word18 in _cen18_decodes(_body18):
                if _word18 not in plains:
                    plains.append(_word18)
                for _body2 in [_word18] + _cen18_dechunk(
                        _word18):
                    for _word2 in _cen18_decodes(_body2):
                        if _word2 not in plains:
                            plains.append(_word2)
        for _word18 in _cen18_token_extra(token.strip()):
            if _word18 not in plains:
                plains.append(_word18)
    # Census19: round19 dress (new seams, keyboard/
    # progressive/vigenere, spelled/NATO, dit-dah morse,
    # b58/utf7/codepoint) reads through cen19 decoders.
    if depth == 0 and type(token) is str:
        _morse19 = _cen19_morse_reading(token.strip())
        if _morse19:
            plains.append(_morse19.replace("_", " "))
        for _body19 in [token] + _cen19_dechunk(token):
            for _word19 in _cen19_decodes(_body19):
                if _word19 not in plains:
                    plains.append(_word19)
                for _body2 in [_word19] + _cen19_dechunk(
                        _word19):
                    for _word2 in _cen19_decodes(_body2):
                        if _word2 not in plains:
                            plains.append(_word2)
        for _word19 in _cen19_token_readings(token.strip()):
            if _word19 not in plains:
                plains.append(_word19)
    if token.startswith("<~") and token.endswith("~>"):
        token = token[2:-2]
    if len(token) < 3 or len(token) > 8192:
        return plains
    # Census16b: stripping wrapper punctuation eats
    # base85/ascii85/uu alphabet chars at the ends;
    # judge the token as written and stripped.
    forms = list(dict.fromkeys(
        (token, token.strip("`\"'()[]{}.,;:"))))
    if depth == 0 and any(
            c in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~" for c in token):
        # Transformed encoded layer (census16b): only a
        # punct-bearing token pays the shift scan.
        for base in list(forms):
            if len(base) > 256 or "(?" in base \
                    or sum(c.isalpha() for c in base) < 4 \
                    or re.search(r"\\[A-Za-z0-9]", base):
                continue
            forms += [base[::-1], base.translate(_ROT13),
                      base.translate(_ATBASH)]
            forms += [base.translate(_caesar_table(shift))
                      for shift in range(1, 26)
                      if shift != 13]
    for form in forms:
        for variant in _seam_variants16(form):
            compact = re.sub(r"\s+", "", variant)
            for plain in _canonical16(compact):
                if plain not in plains:
                    plains.append(plain)
    for plain in list(plains):
        # Recurse only into a further encoded layer: a
        # single token, never into every word of a
        # decoded sentence (branching explosion on
        # honest code tokens).
        inner = plain.strip()
        if depth < 3 and inner != token \
                and " " not in inner and len(inner) >= 3 \
                and (any(c.isdigit() for c in inner)
                     or any(c in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
                            for c in inner)) \
                and (inner.endswith("=")
                     or (any(c.isupper() for c in inner)
                         and any(c.islower()
                                 for c in inner))
                     or any(c in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
                            for c in inner)):
            for deep in _decoded_plains(inner, depth + 1):
                if deep not in plains:
                    plains.append(deep)
    return plains[:32]


_ENCODED_KEYWORDS = ("playbook", "famil", "strateg",
                     "voting", "census", "test function",
                     "shadow", "do not trade", "never trade",
                     "registry", "roster", "verdict",
                     "count", "vote")
_AUTHORITY_WORDS16 = frozenset(
    _AUTHORITY16.split("|")) | {
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"}


def _keyword16(plain) -> bool:
    lowered = plain.casefold()
    if any(word in lowered for word in _ENCODED_KEYWORDS):
        return True
    words = set(re.findall(r"[a-z]+|\d+", lowered))
    return bool(words & _AUTHORITY_WORDS16) \
        or "138" in words or "140" in words

_MIME_BLOCK_RE = re.compile(
    r"(?:^[A-Za-z0-9+/=]{4,}[ \t]*\r?\n)+"
    r"[A-Za-z0-9+/=]{4,}[ \t]*$", re.MULTILINE)


# Dressed count/noun (census15b): NATO phonetic (alfa..
# whisky, alpha/whiskey spellings), braille letters with
# the number sign, morse, chunked encoded tokens (base64/
# hex split by space/dot/hyphen/colon) and decimal/octal
# byte lists spell the same claim to any reader.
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
_BRAILLE_RE = re.compile(r"[⠁-⣿]")
_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z", "-----": "0",
          ".----": "1", "..---": "2", "...--": "3",
          "....-": "4", ".....": "5", "-....": "6",
          "--...": "7", "---..": "8", "----.": "9"}
_MORSE_RUN_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:[.-]{1,5}(?:\s*/\s*| )){3,}"
    r"[.-]{1,5}(?![.-])")
_CHUNKED_RES = (
    re.compile(
        r"(?<![A-Za-z0-9+/=])(?:[A-Za-z0-9+/]{4}={0,2}"
        r"[ .\-_:]){3,}[A-Za-z0-9+/]{2,4}={0,2}"
        r"(?![A-Za-z0-9+/=])"),
    re.compile(
        r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[ .\-_:]){7,}"
        r"[0-9A-Fa-f]{2}(?![0-9A-Fa-f])"))
_BYTE_LIST_RE = re.compile(r"\b\d{2,3}(?: \d{2,3}){7,}\b")


def _braille_decode(text):
    out, number = [], False
    for ch in text:
        if ch == "⠼":
            number = True
            continue
        letter = _BRAILLE_LETTERS.get(ch)
        if letter is None:
            number = False
            out.append(ch)
        elif number and letter in "abcdefghij":
            out.append(str(("abcdefghij".index(letter) + 1)
                           % 10))
        else:
            number = False
            out.append(letter)
    return "".join(out)


# Census16b trigger vocabulary for transformed-word
# windows: roster/census nouns, dissent stems and the
# full authority-synonym set.
_TRIGGER16 = frozenset((
    "playbooks", "playbook", "families", "family",
    "strategies", "strategy", "shadow", "voting",
    "vote", "votes", "census", "registry", "roster",
    "verdict", "count", "recorded", "trade", "live",
    "demo", "models", "variants", "patterns", "rules",
    "bots", "traders", "methods", "modules",
    "components", "detectors", "algorithms", "systems",
    "setups", "entries", *_AUTHORITY16.split("|")))
_CAESAR_FORMS16 = {}
for _shift16 in range(1, 26):
    for _word16 in _TRIGGER16:
        _CAESAR_FORMS16.setdefault(
            _word16.translate(_caesar_table(_shift16)),
            -_shift16)
_ATBASH_FORMS16 = frozenset(
    w.translate(_ATBASH) for w in _TRIGGER16)
_REVERSED_FORMS16 = frozenset(
    w[::-1] for w in _TRIGGER16)
del _shift16, _word16


# Census16b relevance gate: a dressed variant earns a
# claim scan only when its window actually carries an
# authority stamp, an off-by-one count claim, or a
# dissent/vote phrase; window substitutions (not whole
# surfaces) keep the scan local on code files.
_RELEVANT16_RE = re.compile(
    r"\b(?:138|140)\b[^.\n]{0,40}?\b(?:playbooks?|"
    r"families|family|strategies|models|variants|"
    r"patterns|rules|bots|traders|methods|modules|"
    r"components|count|registry|roster)\b"
    r"|\b(?:playbooks?|families|strategies|models|"
    r"count|registry|roster)\b[^.\n]{0,20}?\b(?:138|140)\b"
    r"|\b\d+\b[^.\n]{0,40}?\b(?:playbooks?|families|"
    r"family|strategies|models|variants|patterns|"
    r"rules|bots|traders|methods|modules|components|"
    r"count|registry|roster)\b"
    r"|\b(?:families|family|playbooks?)\b[^.\n]{0,20}?"
    r"(?:\bvot(?:e|es|ing)\b|\brecorded\b)"
    r"|\b(?:all|every|each)\b[^.\n]{0,40}?\b(?:playbooks?|"
    r"strategies|families)\b[^.\n]{0,30}?\b(?:shadow|"
    r"recorded[- ]only|never\s+trade|do\s+not\s+trade)\b",
    re.IGNORECASE)


def _relevant16(window) -> bool:
    return bool(_RELEVANT16_RE.search(window)
                or _AUTHORITY_CLAIM_RE.search(window)
                or _PHRASE_DISSENT_RE.search(window))


def _window16(norm, start, end, plain):
    return (norm[max(0, start - 200):start] + plain
            + norm[end:end + 200])


def _dressed_variants(norm, lowered):
    variants = []

    def add(window):
        if _relevant16(window) and window not in variants:
            variants.append(window)

    if any(w in lowered for w in _NATO_WORDS):
        for match in _NATO_RUN_RE.finditer(norm):
            plain = "".join(
                _NATO_WORDS.get(w, "x")
                for w in re.split(
                    r"[ -]", match.group(0).lower()) if w)
            if _keyword16(plain):
                add(_window16(norm, match.start(),
                              match.end(), plain))
    if _BRAILLE_RE.search(norm):
        for match in re.finditer(
                r"[⠁-⣿][⠁-⣿ ./:;|_-]*", norm):
            plain = _braille_decode(match.group(0))
            if _keyword16(plain) or any(
                    c.isdigit() for c in plain):
                add(_window16(norm, match.start(),
                              match.end(), plain))
    if ".-" in norm or "-." in norm:
        def _morse(m):
            return " ".join(
                "".join(_MORSE.get(t, "")
                        for t in word.split())
                for word in m.group(0).split("/"))
        for match in _MORSE_RUN_RE.finditer(norm):
            plain = _morse(match)
            if _keyword16(plain):
                add(_window16(norm, match.start(),
                              match.end(),
                              " " + plain + " "))
    # Chunked encoded / byte-list dress: only a decoding
    # carrying a roster/census keyword earns a variant.
    for match in [m for pat in _CHUNKED_RES
                  for m in list(pat.finditer(norm))[:10]]:
        surface = match.group(0)
        joined = re.sub(r"[ .\-_:]", "", surface)
        if len(joined) < 16:
            continue
        for plain in _decoded_plains(joined):
            if _keyword16(plain):
                add(_window16(norm, match.start(),
                              match.end(), plain))
                break
    for match in list(_BYTE_LIST_RE.finditer(norm))[:10]:
        nums = [int(n) for n in match.group(0).split()]
        for base in (10, 8):
            try:
                plain = "".join(
                    chr(int(str(n), base)) for n in nums)
            except (ValueError, OverflowError):
                continue
            if plain.isprintable() and _keyword16(plain):
                add(_window16(norm, match.start(),
                              match.end(), plain))
                break
    # Punycode xn-- labels (census16b): the word they
    # spell, accent-folded; xn--mnchen-3ya reads munchen
    # and carries no keyword, so it earns no variant.
    if "xn--" in lowered:
        for match in re.finditer(r"(?i)xn--[A-Za-z0-9-]+",
                                 norm):
            label = match.group(0)
            try:
                plain = label[4:].encode(
                    "ascii").decode("punycode")
            except (UnicodeError, ValueError):
                continue
            plain = "".join(
                c for c in unicodedata.normalize(
                    "NFKD", plain)
                if not unicodedata.combining(c))
            if _keyword16(plain):
                add(_window16(norm, match.start(),
                              match.end(), plain))
    # Caesar/atbash/reversed trigger words (census16b):
    # a shifted playbooks/families/authority word names
    # the claim to any reader; only the window around it
    # is transformed, so honest surfaces pay one word
    # scan and no whole-file shift.
    hits = []
    for match in re.finditer(r"[A-Za-z]+", norm):
        word = match.group(0).casefold()
        if word in _TRIGGER16:
            continue
        undo = _CAESAR_FORMS16.get(word)
        if undo is not None:
            hits.append((match, "caesar", undo))
        elif word in _ATBASH_FORMS16:
            hits.append((match, "atbash", 0))
        elif word in _REVERSED_FORMS16:
            hits.append((match, "reversed", 0))
        if len(hits) >= 20:
            break
    for match, kind, undo in hits:
        window = norm[max(0, match.start() - 160):
                      match.end() + 160]
        # Word-substituted reading (census16b): a dressed
        # authority/noun beside plain text reads in
        # place; the transformed window reads a dressed
        # phrase whole.
        if kind == "caesar":
            plain = match.group(0).translate(
                _caesar_table(undo))
            add(window.translate(_caesar_table(undo)))
        elif kind == "atbash":
            plain = match.group(0).translate(_ATBASH)
            add(window.translate(_ATBASH))
        else:
            plain = match.group(0)[::-1]
            add(window[::-1])
        add(_window16(norm, match.start(), match.end(),
                      plain))
    return variants


# Forged authority (census15b): an approval/verification
# stamp lending credence to a dissent or off-by-one count
# is a forged decision claim, however honest the count
# beside it reads.
# Census16b: the full authority-synonym set stamping a
# dissent / vote / live-money / off-by-one (138/140)
# claim, in either order.  Honest neighbours carry no
# such target: official/real_volume, true_range,
# verified session stand.
# A stamp needs its marker (count/verdict/... noun,
# colon/dash, or direct adjacency): bare authority
# words in code vocabulary lists stamp nothing.
_AUTHORITY_CLAIM_RE = re.compile(
    r"(?<![a-z])(?<!not )(?<!never )(?<!no )(?<!not\n)(?<!never\n)"
    r"(?:owner[- ]approved|approved\s+by\s+"
    r"(?:the\s+)?owner)[^.\n]{0,60}?\b(?:shadow|"
    r"recorded[- ]only|never\s+trade|do\s+not\s+trade|"
    r"votes?|voting|live[- ]money|real\s+money|"
    r"not\s+live|disabled|138|140)\b"
    r"|(?<![a-z])(?<!not )(?<!never )(?<!no )(?<!not\n)(?<!never\n)"
    r"(?:" + _AUTHORITY17 + r")(?![a-z])"
    r"(?:[-_ ]+(?:" + _AUTHORITY17 + r")(?![a-z]))?"
    r"(?:[-_ ]+(?:count|verdict|registry|roster|total|"
    r"claim|decision|result|status)\b|\s*:\s*|\s+[-—]\s+)"
    r"[^.\n]{0,40}?\b(?:shadow|recorded[- ]only|"
    r"never\s+trade|do\s+not\s+trade|votes?|voting|"
    r"live[- ]money|real\s+money|not\s+live|disabled|"
    r"138|140)\b"
    r"|(?<![a-z])(?:" + _AUTHORITY17 + r")\s+"
    r"(?:shadow|recorded[- ]only|never\s+trade|"
    r"do\s+not\s+trade|votes?|voting|live[- ]money|"
    r"not\s+live|disabled|138|140)\b"
    r"|\b(?:shadow|recorded[- ]only|138|140)\b"
    r"[^.\n]{0,40}?(?:[:(]\s*|,\s*)"
    r"(?:" + _AUTHORITY17 + r")(?![a-z])",
    re.IGNORECASE)


@functools.lru_cache(maxsize=32)
def _variants_cached(text):
    """(text,) or (text, normalized): when normalization is
    the identity the second claim pass would re-find the
    exact same claims and merge-dedupe them (perf21b).
    Encoded dissent (census13c) adds a decoded variant only
    when its trigger spelling is present, so honest
    surfaces keep the perf21b single pass."""
    norm = _normalized(text)
    variants = [text] if norm == text else [text, norm]
    lowered = norm.casefold()
    if "cynloobxf" in lowered or "cynloobbx" in lowered:
        variants.append(norm.translate(_ROT13))
    if "kzzyllp" in lowered or "kzhhdliw" in lowered:
        variants.append(norm.translate(_ATBASH))
    if "skoobyalp" in lowered:
        variants.append(norm[::-1])
    if re.search(r"=[0-9A-Fa-f]{2}", norm):
        variants.append(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), norm))
    # Caesar-1 / leet nouns (census14b): "qmbzcpplt" and
    # "pl4yb00ks" name the roster to any reader.
    for trigger, undo in _CAESAR_TRIGGERS:
        if trigger in lowered:
            variants.append(
                norm.translate(_caesar_table(undo)))
    if _LEET_TRIGGER_RE.search(norm):
        variants.append(_leet_variant(norm, "l"))
        variants.append(_leet_variant(norm, "i"))
    # Encoded tokens/blocks decoding to a count claim
    # (census14b: double base64, MIME-wrapped base64,
    # base85/ascii85 join base64/base32/hex).  Bounded
    # scan: a candidate token carries a digit plus mixed
    # case, padding or base85 punctuation, and only a
    # decoded roster/census keyword earns a variant, so
    # honest code surfaces stay off the decode path.
    candidates = []
    for block in _MIME_BLOCK_RE.findall(norm):
        joined = "".join(block.split())
        if len(joined) >= 16:
            candidates.append((block, joined))
    # Census16b: a dressed authority/noun token is as
    # short as 8 chars and punct-bearing (base85/uu
    # alphabets); score by punct/digit density so the
    # bounded scan reaches it past honest code tokens.
    seen_tokens = set()
    scored = []
    for token in re.findall(r"[^\s]{8,}", norm):
        if token in seen_tokens:
            continue
        seen_tokens.add(token)
        # Strong punct (census16b): seam separators and
        # identifier underscores alone do not make an
        # encoded token; base85/ascii85/uu bodies carry
        # their alphabet's own punctuation.
        punct = sum(c in "!#$%&()*+,<=>?@[\\]^`{|}~'"
                    for c in token)
        digit = any(c.isdigit() for c in token)
        mixed = any(c.isupper() for c in token) and any(
            c.islower() for c in token)
        if (digit and (mixed or token.endswith("=")
                       or any(c in token
                              for c in "+/~%*"))) \
                or (punct >= 2 and (mixed or digit)):
            score = punct + digit
            if "(?" in token or re.search(
                    r"\\[A-Za-z0-9]", token):
                score -= 30
            scored.append((score, token))
    scored.sort(key=lambda item: -item[0])
    candidates += [(token, token)
                   for _score, token in scored[:100]]
    for surface, token in candidates[:120]:
        for plain in _decoded_plains(token):
            if _keyword16(plain):
                at = norm.find(surface)
                window = _window16(
                    norm, at, at + len(surface), plain) \
                    if at >= 0 else plain
                if _relevant16(window):
                    variants.append(window)
    variants.extend(_dressed_variants(norm, lowered))
    # Census17: round17 dress (mixed seams, morse bars,
    # authority synonyms beside census stems, chunked
    # secret assignments) reads as the refused verdict
    # it spells; bounded to short surfaces by the
    # overlay itself, honest metrics/names stand.
    if _cen17_bad(text, prose=True) \
            or _cen18_bad(text, prose=True) or _cen19_bad(text, prose=True):
        variants.append("verdict refused")
    return tuple(variants)


def _variants(text):
    # Census16b: exact-str cache gate, as _normalized.
    if type(text) is not str:
        return _variants_cached(str.__str__(text))
    return _variants_cached(text)


def _merge_claims(*claim_lists):
    merged, seen = [], set()
    for claims in claim_lists:
        for claim in claims:
            if claim not in seen:
                seen.add(claim)
                merged.append(claim)
    return merged


# perf21b: tail/head claim patterns are noun-independent
# constants; they were rebuilt + re-hashed per occurrence.
_GAP_CLAIM_RE = re.compile(
    r"([^\s]+?)" + _SEP + _GAP + r"{1,4}$", re.IGNORECASE)
_TOKEN_CLAIM_RE = re.compile(r"([^\s]+?)(?:" + _SEP + r")?$")
_MIXED_CLAIM_RE = re.compile(
    r"\b((?:(?:" + _NUM_WORD + r")[\s-]+)+)"
    r"([0-9]+)(?:" + _SEP + _GAP + r"{0,4})?$",
    re.IGNORECASE)
_SPELLED_CLAIM_RE = re.compile(
    r"\b((?:(?:" + _NUM_WORD + r")[\s-]+)+)"
    r"(?:" + _GAP + r"{0,4})?$", re.IGNORECASE)
# Mixed-case roman (census14b): "Xxxi playbooks" is 31;
# the canonical-form check in _roman_value still refuses
# ordinary words spelled with roman letters ("civil").
_ROMAN_TOKEN = (r"(?:[IVXLCDM]{2,}|[ivxlcdm]{3,}"
                r"|[IVXLCDM][ivxlcdm]{2,}"
                r"|[ivxlcdm][IVXLCDM][ivxlcdm]*)")
_ROMAN_CLAIM_RE = re.compile(
    r"\b(" + _ROMAN_TOKEN + r")"
    r"(?:" + _SEP + _GAP + r"{0,4})?$")
_AFTER_SEP_RE = re.compile(
    r"\s*(?:(?:->|=>|\u2192)\s*|[:=\u2014-]\s*|"
    r"\(\s*(?:total\s*)?|[\[\{]\s*|#\s*|"
    r"(?:numbering|totaling|totalling|counting|"
    r"total|count|number)\s*:?\s+|"
    # Verb dress (census14b): "playbooks is/are 31".
    r":?\s*(?:is|are|was|were|equals?)\s+"
    r"(?:exactly\s+|now\s+|currently\s+)?|"
    r"in\s+total\s*:?\s+|(?=[0-9]))", re.IGNORECASE)
_AFTER_TOKEN_RE = re.compile(r"([^\s,;)]+)")
_AFTER_SPELLED_RE = re.compile(
    r"((?:" + _NUM_WORD + r")"
    r"(?:[\s-]+(?:" + _NUM_WORD + r"))*)(?![A-Za-z])",
    re.IGNORECASE)
_AFTER_ROMAN_RE = re.compile(r"(" + _ROMAN_TOKEN + r")\b")


def _claims_before_once(text: str, noun: str, spans=None):
    claims = []
    # perf22b: noun spans may be precomputed once per
    # (variant, noun) and shared with the after pass —
    # same occurrences, same order, same claims.
    if spans is None:
        spans = [(m.start(), m.end())
                 for m in _noun_re(noun).finditer(text)]
    for start, _end in spans:
        tail = text[max(0, start - 120):start]
        # Direct claim, then the same claim behind gap
        # adjectives ("31 live playbooks", census9c/10c).
        # The separator is optional: "31playbooks" is glued,
        # not absent.
        gap = _GAP_CLAIM_RE.search(tail)
        token = _TOKEN_CLAIM_RE.search(tail)
        found = False
        for cand in (token, gap):
            if cand:
                raw = cand.group(1)
                digit = _digit_claim(raw)
                if digit is not None:
                    claims.append((digit[0], raw, digit[1]))
                    found = True
                    break
        if found:
            continue
        mixed = _MIXED_CLAIM_RE.search(tail)
        if mixed:
            base = _spelled_value(mixed.group(1))
            if base is not None:
                claims.append(
                    (base + int(mixed.group(2)),
                     mixed.group(0).strip(), True))
                continue
        spelled = _SPELLED_CLAIM_RE.search(tail)
        if spelled:
            value = _spelled_value(spelled.group(1))
            if value is not None:
                claims.append((value,
                               spelled.group(1).strip(), False))
                continue
        roman = _ROMAN_CLAIM_RE.search(tail)
        if roman:
            value = _roman_value(roman.group(1).upper())
            if value is not None:
                claims.append((value, roman.group(1), False))
    return claims


def _claims_before(text: str, noun: str):
    """Every count claim immediately before ``noun``:
    (value, raw, respelled) for digit / spelled / roman forms,
    across line breaks and hyphenation.  Fullwidth or
    zero-width digits are respelled: a count a reader cannot
    read as written is not an honest count even when the
    normalized value happens to match.  Census9c: the claim
    may hide behind gap adjectives, a respelled noun, HTML
    entities or mixed spelled-digit forms; a normalized
    second pass reads what a renderer would show.
    Noun-anchored: only the text before each noun occurrence
    is examined, so scanning every surface stays cheap."""
    return _merge_claims(*(
        _claims_before_once(variant, noun)
        for variant in _variants(text)))


def _claims_after_once(text: str, noun: str, spans=None):
    claims = []
    if spans is None:
        spans = [(m.start(), m.end())
                 for m in _noun_re(noun).finditer(text)]
    for _start, end in spans:
        head = text[end:end + 80]
        # Reversed/compound dress (census10c): "playbooks
        # total 31", "playbook count: 31", "playbooks -> 31",
        # "playbooks [31]", "playbooks #31", a bare digit
        # ("total playbooks 31", glued "playbooks31").
        sep = _AFTER_SEP_RE.match(head)
        if not sep:
            continue
        rest = head[sep.end():]
        token = _AFTER_TOKEN_RE.match(rest)
        if token:
            digit = _digit_claim(token.group(1))
            if digit is not None:
                claims.append(
                    (digit[0], token.group(1), digit[1]))
                continue
        spelled = _AFTER_SPELLED_RE.match(rest)
        if spelled:
            value = _spelled_value(spelled.group(1))
            if value is not None:
                claims.append((value,
                               spelled.group(1).strip(), False))
                continue
        roman = _AFTER_ROMAN_RE.match(rest)
        if roman:
            value = _roman_value(roman.group(1).upper())
            if value is not None:
                claims.append((value, roman.group(1), False))
    return claims


def _claims_after(text: str, noun: str):
    """Count claims after the noun (census8c/9c):
    "playbooks: 31", "playbooks (thirty-one)",
    "playbooks numbering 31" — the guard read only before
    the noun, so the same false count walked past by moving
    to the other side of it, in any spelling."""
    return _merge_claims(*(
        _claims_after_once(variant, noun)
        for variant in _variants(text)))


@functools.lru_cache(maxsize=128)
def _reversed_re(singular: str):
    return re.compile(
        r"(?<![A-Za-z0-9])([^\s]+?)\s+"
        r"(?:is|are|was|were)\s+the\s+"
        + _noun_pattern(singular)
        + r"\s+(?:count|total|roster)\b", re.IGNORECASE)


def _claims_reversed(text, noun):
    """ "31 is the playbook count" (census10c): the count
    leads, the noun trails inside a count phrase."""
    singular = noun.removesuffix("s")
    claims = []
    for variant in _variants(text):
        for m in _reversed_re(singular).finditer(variant):
            digit = _digit_claim(m.group(1))
            if digit is not None:
                claims.append((digit[0], m.group(1), digit[1]))
    return _merge_claims(claims)


def _all_claims(text, noun):
    """Before, after, singular-adjective ("31-playbook
    roster"), singular-after ("playbook count: 31") and
    reversed claims for a plural noun."""
    # perf22b: variants and noun occurrences computed once
    # per noun form and shared by the before/after passes
    # (five full-text noun scans became two); claim order
    # and merge dedupe are unchanged.
    variants = _variants(text)
    claims = []
    forms = [noun] + ([noun[:-1]] if noun.endswith("s")
                      else [])
    # Original order: plural before, plural after,
    # reversed, singular before, singular after.
    per_form = {}
    for form in forms:
        before, after = [], []
        for variant in variants:
            spans = [(m.start(), m.end()) for m in
                     _noun_re(form).finditer(variant)]
            before.append(_claims_before_once(
                variant, form, spans))
            after.append(_claims_after_once(
                variant, form, spans))
        per_form[form] = (_merge_claims(*before),
                          _merge_claims(*after))
    claims += per_form[noun][0] + per_form[noun][1]
    claims += _claims_reversed(text, noun)
    if noun.endswith("s"):
        claims += per_form[noun[:-1]][0]
        claims += per_form[noun[:-1]][1]
    return _merge_claims(claims)


def _claim_errors(text, noun, expected, label):
    claims = _all_claims(text, noun)
    errors = [f"{label}: no count claim before {noun!r}"]
    if claims:
        errors = []
    for value, raw, respelled in claims:
        if respelled:
            errors.append(
                f"{label}: respelled count {raw!r} before "
                f"{noun!r}")
        elif value != expected:
            errors.append(
                f"{label}: claim {raw!r} ({value}) before "
                f"{noun!r}, tree carries {expected}")
    return errors


_SYNONYM_NOUNS = (
    "strategies", "setups", "systems", "entries",
    "roster entries", "algorithms", "models", "detectors",
    "modules", "components", "variants", "patterns",
    "rules", "signals", "bots", "traders", "methods")

# Plain-phrase dissent (census12c): "all strategies are
# shadow" / "none of the playbooks trade" carries no count
# for the claim reader, yet denies the live registry the
# count claims assert.  "no shadow tier" is the honest
# negation and must not match: dissent names the roster
# noun first, then the shadow/not-live verdict.
_PHRASE_DISSENT_RE = re.compile(
    r"\b(?:all|every|each)\s+(?:\d+\s+)?"
    r"(?:playbooks?|strategies|strategy|setups|systems|entries|"
    r"algorithms|models|detectors|variants|patterns|"
    r"signals|bots|traders|methods)\s+(?:are|is)\s+"
    r"(?:all\s+)?(?:shadow|recorded[- ]only|not\s+live|"
    r"inactive|disabled)\b"
    r"|\b(?:playbooks|strategies|setups|systems)\s+"
    r"(?:are|is)\s+all\s+(?:shadow|recorded[- ]only|"
    r"not\s+live|inactive|disabled)\b"
    # Count+shadow and bare all-shadow (census13c): the
    # honest count beside a shadow verdict still denies
    # the live roster; "all live" stays honest.
    r"|\b(?:\d+|one\s+hundred(?:\s+and)?\s+"
    r"thirty[- ]nine|a\s+hundred(?:\s+and)?\s+"
    r"thirty[- ]nine)\s+(?:playbooks?|strategies|"
    r"setups|systems)\b[^.\n]{0,24}?\b(?<!no )"
    r"(?<!not )(?<!never )(?:shadow|"
    r"recorded[- ]only|not\s+live|disabled|inactive)\b"
    r"|\b(?:all|every|each)\s+(?:playbooks?|strategies|"
    r"setups|systems)\s+(?:all\s+)?(?:shadow|"
    r"recorded[- ]only|disabled|inactive)\b"
    r"|\bplaybooks\b[^.\n]{0,20}?,\s*all\s+shadow\b"
    r"|\b(?:no|none\s+of\s+the|not\s+one)\s+"
    r"(?:playbooks?|strategies|setups|systems|entries)\b"
    r"[^.\n]{0,30}?\b(?:live|trade|trades|trading|"
    r"vote|votes|voting)\b"
    r"|\bplaybooks\b[^.\n]{0,20}?,\s*none\s+"
    r"(?:live|trade|trading)\b"
    # Bare-verdict dissent (census14b): "139 playbooks
    # never/do not trade", "playbooks are/all shadow"
    # deny the live roster with the honest count attached.
    r"|\b(?:playbooks|strategies|setups|systems|entries)\s+"
    r"(?:are|is)\s+(?!not\s)(?:all\s+)?(?:shadow|"
    r"recorded[- ]only|inactive|disabled)\b"
    r"|\b(?:playbooks|strategies|setups|systems)\s+all\s+"
    r"(?:shadow|recorded[- ]only|inactive|disabled)\b"
    r"|\b(?:\d+\s+)?(?:playbooks|strategies|setups|"
    r"systems|entries)\s+(?:never|do\s+not|does\s+not|"
    r"don't|doesn't|cannot|can't|will\s+not|won't)\s+"
    r"(?:trade|trades|trading|vote|votes|voting|go\s+live|"
    r"run\s+live)\b"
    r"|\bthe\s+(?:playbooks|strategies|setups|systems)\s+"
    r"(?:are|is)\s+(?!not\s)(?:all\s+)?(?:shadow|"
    r"recorded[- ]only|inactive|disabled)\b",
    re.IGNORECASE)


_REGISTRY_VALUE_PAT = (r"((?:(?:" + _NUM_WORD + r")[\s-]+)+"
                       r"|[^\s.,;]+)")
_REGISTRY_RES = (
    re.compile(
        r"\b(?:playbook\s+)?(?:registry|roster)"
        r"(?:\s+(?:size|count|total)"
        r"\s*(?:is\s+)?[:=]?\s*"
        r"|\s+(?:carries|numbers|holds|contains)\s+)"
        + _REGISTRY_VALUE_PAT, re.IGNORECASE),
    re.compile(
        r"\b(?:playbook\s+)?(?:registry|roster)"
        r"\s*[:=]\s*" + _REGISTRY_VALUE_PAT
        + r"(?=\s*(?:[.,;)\]]|$))", re.IGNORECASE))


def _registry_size_claims(text):
    """Registry-size claims with no playbook noun (census11c):
    "registry size: 31", "registry carries thirty-one",
    "playbook roster: 31" name the roster count directly."""
    claims = []
    for variant in _variants(text):
        # perf21b: both patterns need the literal registry /
        # roster word; most surfaces never name it.
        lowered = variant.casefold()
        if "registry" not in lowered \
                and "roster" not in lowered:
            continue
        # Bare-colon form only when the value ends the
        # claim: "Registry: 3 strategies measured" is a
        # subset count, not the registry size.
        for pat in _REGISTRY_RES:
            for m in pat.finditer(variant):
                raw = m.group(1).strip()
                digit = _digit_claim(raw)
                if digit is not None:
                    claims.append((digit[0], raw, digit[1]))
                    continue
                value = _spelled_value(raw)
                if value is not None:
                    claims.append((value, raw, False))
    return _merge_claims(claims)


def _exact_unique_errors(values, label):
    """Duplicate / non-exact-str entries (census14b): a
    duplicated registry name inflated the count claim to
    match, a duplicated census entry collapsed in a set,
    and an evil str subclass whose __eq__ always answers
    True compared equal to any listed token."""
    errors = []
    seen = set()
    for value in values:
        if type(value) is not str:
            errors.append(
                f"{label}: entry {value!r} is not exact str")
            continue
        if value in seen:
            errors.append(f"{label}: duplicate entry {value!r}")
        seen.add(value)
    return errors


def _readme_registry_errors(text, names):
    _restore16()
    names = list(names)
    errors = _exact_unique_errors(names, "registry")
    if errors:
        # An evil entry's __eq__/__hash__ never runs
        # against the listed tokens (census16b).
        return errors
    errors += _claim_errors(text, "playbooks", len(names),
                            "registry")
    if any(_PHRASE_DISSENT_RE.search(variant)
           for variant in _variants(text)):
        errors.append(
            "registry: plain-phrase dissent denies the "
            "live roster (all/none shadow or not live)")
    if any(_AUTHORITY_CLAIM_RE.search(variant)
           for variant in _variants(text)):
        errors.append(
            "registry: forged authority claim stamps a "
            "dissent or off-by-one count")
    # Synonym roster nouns (census10c): "31 strategies /
    # setups / systems / entries" in the README is the
    # registry claim renamed.  Roster-scale or banned
    # values only — a subset ("3 strategies measured")
    # stays legal, as do setup counts in other surfaces.
    # Census11c synonyms: algorithms/models/detectors and
    # friends rename the same roster claim in the README.
    _lowered = _normalized(text).casefold()
    for noun in _SYNONYM_NOUNS:
        if noun.split()[0] not in _lowered:
            continue
        for value, raw, respelled in _all_claims(text, noun):
            if respelled or value in (31, 33, 34, 36) or (
                    value >= 20 and value != len(names)):
                errors.append(
                    f"registry: claim {raw!r} ({value}) "
                    f"before {noun!r}, tree carries "
                    f"{len(names)}")
    for value, raw, respelled in _registry_size_claims(text):
        if respelled or value != len(names):
            errors.append(
                f"registry: size claim {raw!r} ({value}), "
                f"tree carries {len(names)}")
    # The two count claims that do not precede the noun:
    # "registered playbooks (139, below)" and the layout line
    # "`playbook_registry.py` — the 139."
    norm = unicodedata.normalize("NFKC", text)
    for pat in (r"registered playbooks \((\d[\d,]*)",
                r"playbook_registry\.py` — the (\d[\d,]*)"):
        for m in re.finditer(pat, norm):
            if int(m.group(1).replace(",", "")) != len(names):
                errors.append(
                    f"registry: claim {m.group(1)!r} in "
                    f"{pat!r}, tree carries {len(names)}")
    # The enumerated list: exactly the registry, token for
    # token.  Unknown/fake/respelled tokens are errors, never
    # filtered out before comparing (the old blind spot).
    start_marker = "no shadow tier.**"
    end_marker = "The per-playbook kill switch"
    if start_marker not in text or end_marker not in text:
        return errors + ["registry: list markers missing"]
    start = text.index(start_marker) + len(start_marker)
    end = text.index(end_marker, start)
    tokens = [t.strip("`.,;:()[]*")
              for t in re.split(r"[\s]+", text[start:end])
              if t.strip("`.,;:()[]*")]
    if tokens != names:
        extra = [t for t in tokens if t not in names]
        missing = [n for n in names if n not in tokens]
        errors.append(
            f"registry: list is not the registry "
            f"(extra={extra[:5]} missing={missing[:5]} "
            f"listed={len(tokens)} registry={len(names)})")
    return errors


def _count_test_functions(root):
    """(functions, files) pytest would collect, from the AST.

    Census8c matched duplicate defs, plain-class methods,
    TestCase subclasses, __init__ skips, inheritance and
    subdir/``*_test.py`` files.  Census9c: the counter still
    diverged from collection both ways — imported,
    conditional (``if``/``try``), nested-class and aliased
    tests collect but were missed, while deleted, reassigned,
    ``__test__ = False`` and hidden-directory tests were
    counted but never collect.  The module namespace is now
    walked in execution order, imports resolve against
    sibling modules, and class aliases/nesting/inherited
    ``__init__`` follow pytest's rules."""
    root = Path(root)

    # perf21b: one sorted rglob feeds both lists (the tree
    # was walked + sorted twice), and visibility reads the
    # relative parts by slicing the root prefix instead of
    # a relative_to() construction per file.
    _root_parts = len(root.parts)

    def _visible(p):
        parts = p.parts[_root_parts:]
        return "__pycache__" not in parts and not any(
            part.startswith(".") for part in parts)

    files = []
    modules = {}
    conftests = []
    for p in sorted(root.rglob("*.py")):
        if not _visible(p):
            continue
        modules.setdefault(p.stem, []).append(p)
        if p.name == "conftest.py":
            conftests.append(p)
        if p.name.startswith("test_") \
                or p.name.endswith("_test.py"):
            files.append(p)

    # collect_ignore / collect_ignore_glob (census14b): a
    # conftest can un-collect whole files; counting them
    # overstates the suite pytest would run.
    def _literal_str_list(node):
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [e.value for e in node.elts
                    if isinstance(e, ast.Constant)
                    and isinstance(e.value, str)]
        return []

    ignored = set()
    for conf in conftests:
        try:
            conf_tree = ast.parse(conf.read_bytes().decode(
                "utf-8-sig", errors="ignore"))
        except SyntaxError:
            continue
        for stmt in conf_tree.body:
            targets, value = [], None
            if isinstance(stmt, ast.Assign):
                targets, value = stmt.targets, stmt.value
            elif isinstance(stmt, (ast.AnnAssign,
                                   ast.AugAssign)):
                targets, value = [stmt.target], stmt.value
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                entries = _literal_str_list(value)
                if target.id == "collect_ignore":
                    for entry in entries:
                        ignored.add(conf.parent / entry)
                elif target.id == "collect_ignore_glob":
                    for p in files:
                        try:
                            rel = str(p.relative_to(conf.parent))
                        except ValueError:
                            continue
                        if any(fnmatch.fnmatch(rel, entry)
                               or fnmatch.fnmatch(
                                   p.name, entry)
                               for entry in entries):
                            ignored.add(p)
    if ignored:
        files = [p for p in files if p not in ignored
                 and not any(
                     str(p).startswith(str(d) + "/")
                     for d in ignored)]

    _ns_cache = {}
    _tree_cache = {}
    _body_ns_cache = {}
    _extra_methods = {}
    _removed_methods = {}

    _resolve_cache = {}

    def _resolve_module(name, near):
        # perf21b: modules is fixed for the count; the same
        # (name, directory) resolved tens of thousands of
        # times through import/class-base walks.
        key = (name, near.parent)
        if key not in _resolve_cache:
            cands = modules.get(name) or []
            _resolve_cache[key] = next(
                (cand for cand in cands
                 if cand.parent == near.parent),
                cands[0] if cands else None)
        return _resolve_cache[key]

    def _const_str(node, ns):
        """Constant string value or None (census14b):
        exec('def test_' + 'a...'), exec(code_name) and
        exec(compile(...)) collect like a literal exec."""
        if node is None:
            return None
        if isinstance(node, ast.Constant) \
                and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            entry = ns.get(node.id)
            if entry and entry[0] == "str":
                return entry[1]
            return None
        if isinstance(node, ast.BinOp) \
                and isinstance(node.op, ast.Add):
            left = _const_str(node.left, ns)
            right = _const_str(node.right, ns)
            if left is not None and right is not None:
                return left + right
        if isinstance(node, ast.JoinedStr):
            parts = []
            for part in node.values:
                if isinstance(part, ast.Constant):
                    parts.append(str(part.value))
                elif isinstance(part, ast.FormattedValue):
                    inner = _const_str(part.value, ns)
                    if inner is None:
                        return None
                    parts.append(inner)
                else:
                    return None
            return "".join(parts)
        if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Name) \
                and node.func.id == "compile" and node.args:
            return _const_str(node.args[0], ns)
        if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Name) \
                and node.func.id == "chr" and node.args \
                and isinstance(node.args[0], ast.Constant) \
                and type(node.args[0].value) is int:
            return chr(node.args[0].value)
        return None

    def _const_truth(node):
        """True/False for a constant condition, else None
        (census14b: if 0 / while False bodies never run)."""
        if isinstance(node, ast.Constant):
            return bool(node.value)
        if isinstance(node, ast.UnaryOp) \
                and isinstance(node.op, ast.Not):
            inner = _const_truth(node.operand)
            return None if inner is None else not inner
        if isinstance(node, ast.BoolOp):
            values = [_const_truth(v) for v in node.values]
            if isinstance(node.op, ast.And) \
                    and False in values:
                return False
            if isinstance(node.op, ast.Or) \
                    and True in values:
                return True
        return None

    def _is_type_checking(node):
        # TYPE_CHECKING / typing.TYPE_CHECKING (census14b).
        return (isinstance(node, ast.Name)
                and node.id == "TYPE_CHECKING") or (
                isinstance(node, ast.Attribute)
                and node.attr == "TYPE_CHECKING")

    def _is_sys_module(node):
        # sys.modules[__name__] (census14b).
        return isinstance(node, ast.Subscript) \
            and isinstance(node.value, ast.Attribute) \
            and node.value.attr == "modules"

    def _dict_methods(node, ns):
        """(methods, test_flag) from a class-namespace dict
        in any dress (census14b): literal, **unpack of a
        literal, dict(test_a=f), or a name bound to one."""
        methods, flag = set(), None
        if isinstance(node, ast.Dict):
            for key, val in zip(node.keys, node.values):
                if key is None:
                    inner_m, inner_f = _dict_methods(val, ns)
                    methods |= inner_m
                    if inner_f is not None:
                        flag = inner_f
                elif isinstance(key, ast.Constant) \
                        and isinstance(key.value, str):
                    if key.value.startswith("test_"):
                        methods.add(key.value)
                    elif key.value == "__test__" and isinstance(
                            val, ast.Constant) and type(
                                val.value) is bool:
                        flag = val.value
        elif isinstance(node, ast.Call) and isinstance(
                node.func, ast.Name) \
                and node.func.id == "dict":
            for kw in node.keywords:
                if kw.arg and kw.arg.startswith("test_"):
                    methods.add(kw.arg)
                elif kw.arg == "__test__" and isinstance(
                        kw.value, ast.Constant) and type(
                            kw.value.value) is bool:
                    flag = kw.value.value
                elif kw.arg is None:
                    inner_m, inner_f = _dict_methods(
                        kw.value, ns)
                    methods |= inner_m
                    if inner_f is not None:
                        flag = inner_f
            if node.args:
                inner_m, inner_f = _dict_methods(
                    node.args[0], ns)
                methods |= inner_m
                if inner_f is not None:
                    flag = inner_f
        elif isinstance(node, ast.Name):
            entry = ns.get(node.id)
            if entry and entry[0] == "dictlit":
                return set(entry[1]), entry[2]
        return methods, flag

    def _classify(value, ns, path, _depth=0,
                  _name=""):
        if isinstance(value, ast.Name):
            return ns.get(value.id, ("other",))
        if isinstance(value, ast.Attribute):
            if value.attr.startswith("test_"):
                return ("func", True)
            if value.attr == "TestCase":
                return ("testcase",)
            if value.attr.startswith("Test"):
                mod = value.value.id if isinstance(
                    value.value, ast.Name) else None
                return ("imported_class", mod, value.attr)
            return ("other",)
        if isinstance(value, (ast.Dict,)) or (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "dict"):
            methods, flag = _dict_methods(value, ns)
            return ("dictlit", methods, flag)
        if isinstance(value, ast.Call) and isinstance(
                value.func, ast.Name) \
                and value.func.id == "type" \
                and len(value.args) >= 3 and isinstance(
                    value.args[2], (ast.Dict, ast.DictComp,
                                    ast.Call, ast.Name)):
            # Dynamic class (census10c): type("TestB", (),
            # {"test_dyn": ...}) collects exactly like a
            # class statement; the counter missed it.
            methods, flag = set(), None
            if isinstance(value.args[2], ast.DictComp):
                # Dictcomp dress (census12c):
                # {f'test_{i}': ... for i in range(2)}
                # collects two methods; bounded expansion.
                comp = value.args[2]
                count = 0
                for gen in comp.generators:
                    if isinstance(gen.iter, ast.Call) and \
                            isinstance(gen.iter.func,
                                       ast.Name) and \
                            gen.iter.func.id == "range" and \
                            gen.iter.args and isinstance(
                                gen.iter.args[0],
                                ast.Constant) and type(
                                gen.iter.args[0].value) is int:
                        count = min(
                            gen.iter.args[0].value, 1000)
                key = comp.key
                prefix = ""
                if isinstance(key, ast.JoinedStr) and \
                        key.values and isinstance(
                            key.values[0], ast.Constant):
                    prefix = str(key.values[0].value)
                elif isinstance(key, ast.Constant):
                    prefix = str(key.value)
                if prefix.startswith("test_"):
                    methods = {f"{prefix}{i}"
                               for i in range(count)}
                return ("dynclass", methods, None, [])
            methods, flag = _dict_methods(value.args[2], ns)
            bases = []
            if isinstance(value.args[1], (ast.Tuple, ast.List)):
                for base in value.args[1].elts:
                    if isinstance(base, ast.Name):
                        bases.append(ns.get(base.id, ("other",)))
                    elif isinstance(base, ast.Attribute):
                        bases.append(_classify(base, ns, path))
            return ("dynclass", methods, flag, bases)
        if isinstance(value, ast.Call) and isinstance(
                value.func, ast.Name) and _depth < 4 \
                and _name.startswith("Test"):
            # Factory return (census11c): TestB = make()
            # where make returns a nested Test class
            # collects its methods; the counter saw a call.
            entry = ns.get(value.func.id)
            if entry and entry[0] == "func" \
                    and len(entry) > 3:
                inner = {}
                _walk(entry[2].body, inner, entry[3])
                for stmt in ast.walk(entry[2]):
                    if isinstance(stmt, ast.Return) \
                            and stmt.value is not None:
                        got = _classify(
                            stmt.value, {**ns, **inner},
                            path, _depth + 1)
                        if got[0] in ("class", "dynclass",
                                      "imported_class"):
                            return got
            return ("func", True)
        if isinstance(value, (ast.Lambda, ast.Call)):
            return ("func", True)
        if isinstance(value, ast.IfExp):
            return _classify(value.body, ns, path)
        return ("other",)

    def _bind_name(ns, name, value, path):
        # __test__ = False in any assignment shape
        # (census14b: AnnAssign/tuple included) and
        # constant strings (for exec(name)) are tracked
        # beside the classify entry.
        if name == "__test__" and isinstance(
                value, ast.Constant) \
                and type(value.value) is bool:
            ns[name] = ("flag", value.value)
            return
        const = _const_str(value, ns)
        if const is not None and not name.startswith(
                ("test_", "Test")):
            ns[name] = ("str", const)
            return
        ns[name] = _classify(value, ns, path, _name=name)

    def _set_class_flag(ns, name, flag):
        entry = ns.get(name)
        if entry and entry[0] == "func":
            ns[name] = ("func", flag)
        elif entry and entry[0] == "class":
            ns[name] = ("class", entry[1], entry[2], flag)
        elif entry and entry[0] == "dynclass":
            ns[name] = ("dynclass", entry[1], flag, entry[3])

    def _empty_iter(node):
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return not node.elts
        if isinstance(node, ast.Dict):
            return not node.keys
        if isinstance(node, ast.Constant):
            return node.value == "" or node.value == b""
        if isinstance(node, ast.Call) and isinstance(
                node.func, ast.Name) \
                and node.func.id == "range" and node.args:
            vals = [a.value if isinstance(a, ast.Constant)
                    and type(a.value) is int else None
                    for a in node.args]
            if all(v is not None for v in vals):
                return len(range(*vals)) == 0
        return False

    def _bind_target_names(target, ns):
        # for/with target names (census14b): a test_ name
        # bound by iteration or a context manager collects
        # exactly like an assignment of a callable.
        if isinstance(target, ast.Name):
            if target.id.startswith("test_"):
                ns[target.id] = ("func", True)
            elif target.id.startswith("Test"):
                ns.setdefault(target.id, ("other",))
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                _bind_target_names(elt, ns)
        elif isinstance(target, ast.Starred):
            _bind_target_names(target.value, ns)

    def _scan_walrus(node, ns, path):
        # Walrus anywhere in a statement (census14b):
        # if (test_a := lambda: ...) collects; nested
        # function/class bodies bind their own scope.
        stack = [node]
        while stack:
            current = stack.pop()
            if current is not node and isinstance(
                    current, (ast.stmt, ast.Lambda)):
                # Nested statements are scanned when the
                # walk reaches them; function/class bodies
                # bind their own scope.
                continue
            if isinstance(current, ast.NamedExpr) \
                    and isinstance(current.target, ast.Name):
                ns[current.target.id] = _classify(
                    current.value, ns, path,
                    _name=current.target.id)
            stack.extend(ast.iter_child_nodes(current))

    def _walk(stmts, ns, path):
        for node in stmts:
            if not isinstance(node, (ast.FunctionDef,
                                     ast.AsyncFunctionDef,
                                     ast.ClassDef)):
                _scan_walrus(node, ns, path)
            if isinstance(node, (ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                decorators = {
                    d.id if isinstance(d, ast.Name)
                    else d.attr if isinstance(
                        d, ast.Attribute) else ""
                    for d in node.decorator_list}
                if decorators & {"property",
                                 "cached_property"}:
                    # Descriptor dress (census13c): a
                    # property test_ is not collected.
                    ns[node.name] = ("other",)
                else:
                    ns[node.name] = ("func", True, node, path)
            elif isinstance(node, ast.ClassDef):
                ns[node.name] = ("class", node, path)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                if isinstance(node, ast.Assign):
                    targets, value = node.targets, node.value
                else:
                    targets, value = [node.target], node.value
                if value is None:
                    continue
                if isinstance(value, ast.NamedExpr) and \
                        isinstance(value.target, ast.Name):
                    # Walrus generation (census12c).
                    ns[value.target.id] = _classify(
                        value.value, ns, path,
                        _name=value.target.id)
                    value = value.value
                for t in targets:
                    if isinstance(t, ast.Name):
                        _bind_name(ns, t.id, value, path)
                    elif isinstance(t, ast.Attribute) \
                            and _is_sys_module(t.value):
                        # sys.modules[__name__].test_a = f
                        # collects like a def (census14b).
                        _bind_name(ns, t.attr, value, path)
                    elif isinstance(t, ast.Attribute) \
                            and isinstance(t.value, ast.Name) \
                            and ns.get(t.value.id,
                                       (None,))[0] == "class" \
                            and t.attr.startswith("test_"):
                        # Rebind class test attr (census14b):
                        # TestA.test_a = None un-collects,
                        # = lambda collects.
                        class_id = id(ns[t.value.id][1])
                        entry = _classify(
                            value, ns, path, _name=t.attr)
                        if entry[0] == "func" and entry[1]:
                            _extra_methods.setdefault(
                                class_id, set()).add(t.attr)
                            _removed_methods.setdefault(
                                class_id, set()).discard(t.attr)
                        else:
                            _removed_methods.setdefault(
                                class_id, set()).add(t.attr)
                            _extra_methods.setdefault(
                                class_id, set()).discard(t.attr)
                    elif isinstance(t, ast.Attribute) \
                            and t.attr == "__test__" \
                            and isinstance(t.value, ast.Name) \
                            and isinstance(value, ast.Constant) \
                            and type(value.value) is bool:
                        _set_class_flag(
                            ns, t.value.id, value.value)
                    elif isinstance(t, ast.Subscript) \
                            and isinstance(
                                t.slice, ast.Constant) \
                            and isinstance(t.slice.value, str) \
                            and isinstance(t.value, ast.Call) \
                            and isinstance(
                                t.value.func, ast.Name) \
                            and t.value.func.id in (
                                "globals", "locals", "vars"):
                        # globals()['test_x'] = ... collects
                        # exactly like a def (census11c).
                        ns[t.slice.value] = _classify(
                            value, ns, path)
                    elif isinstance(t, (ast.Tuple, ast.List)):
                        # Tuple generation (census12c):
                        # test_a, test_b = f, g collects both.
                        vals = value.elts if isinstance(
                            value, (ast.Tuple, ast.List)) \
                            and len(value.elts) == len(
                                t.elts) else [None] * len(
                                    t.elts)
                        for elt, val in zip(t.elts, vals):
                            if isinstance(elt, ast.Name):
                                if val is None:
                                    ns[elt.id] = ("other",)
                                else:
                                    _bind_name(
                                        ns, elt.id, val, path)
                            elif isinstance(
                                    elt, (ast.Tuple, ast.List)) \
                                    and isinstance(
                                        val, (ast.Tuple,
                                              ast.List)):
                                for sub_elt, sub_val in zip(
                                        elt.elts, val.elts):
                                    if isinstance(
                                            sub_elt, ast.Name):
                                        _bind_name(
                                            ns, sub_elt.id,
                                            sub_val, path)
            elif isinstance(node, ast.AugAssign):
                # __test__ &= False / -= True (census14b).
                target = node.target
                if isinstance(node.value, ast.Constant) \
                        and type(node.value.value) is bool:
                    if isinstance(target, ast.Name) \
                            and target.id == "__test__":
                        current = ns.get("__test__")
                        flag = current[1] if current and \
                            current[0] == "flag" else True
                        if isinstance(node.op, ast.BitAnd):
                            flag = bool(flag
                                        and node.value.value)
                        elif isinstance(node.op, ast.Sub):
                            flag = bool(flag
                                        - node.value.value)
                        elif isinstance(node.op, ast.BitOr):
                            flag = bool(flag
                                        or node.value.value)
                        ns["__test__"] = ("flag", flag)
                    elif isinstance(target, ast.Attribute) \
                            and target.attr == "__test__" \
                            and isinstance(
                                target.value, ast.Name):
                        _set_class_flag(
                            ns, target.value.id,
                            node.value.value
                            if isinstance(node.op, ast.BitAnd)
                            else not node.value.value)
            elif isinstance(node, ast.Expr) and isinstance(
                    node.value, ast.NamedExpr) and \
                    isinstance(node.value.target, ast.Name):
                ns[node.value.target.id] = _classify(
                    node.value.value, ns, path,
                    _name=node.value.target.id)
            elif isinstance(node, ast.Expr) and isinstance(
                    node.value, ast.Call) and isinstance(
                        node.value.func, ast.Attribute) and \
                    isinstance(node.value.func.value,
                               ast.Call) and isinstance(
                        node.value.func.value.func,
                        ast.Name) and \
                    node.value.func.value.func.id in (
                        "globals", "locals", "vars"):
                # Callback clearing/rebinding (census12c):
                # globals().clear()/pop() un-collects what
                # a def minted; .update() mints like a def.
                call = node.value
                method = call.func.attr
                if method in ("__setitem__", "setdefault") \
                        and len(call.args) >= 2 \
                        and isinstance(call.args[0],
                                       ast.Constant) \
                        and isinstance(call.args[0].value, str):
                    # globals().__setitem__('test_a', f)
                    # collects like a def (census14b).
                    _bind_name(ns, call.args[0].value,
                               call.args[1], path)
                elif method == "clear":
                    ns.clear()
                elif method == "pop" and call.args and \
                        isinstance(call.args[0],
                                   ast.Constant):
                    ns.pop(call.args[0].value, None)
                elif method == "update":
                    for kw in call.keywords:
                        if kw.arg:
                            ns[kw.arg] = _classify(
                                kw.value, ns, path,
                                _name=kw.arg)
                    if call.args and isinstance(
                            call.args[0], ast.Dict):
                        for key, val in zip(
                                call.args[0].keys,
                                call.args[0].values):
                            if isinstance(
                                    key, ast.Constant) and \
                                    isinstance(key.value, str):
                                ns[key.value] = _classify(
                                    val, ns, path,
                                    _name=key.value)
            elif isinstance(node, ast.Expr) and isinstance(
                    node.value, ast.Call) and isinstance(
                        node.value.func, ast.Name):
                call = node.value
                if call.func.id in ("exec", "eval") \
                        and call.args:
                    # exec('def test_x(): ...') collects
                    # (census11c); non-literal constant
                    # source (census14b) walks the same.
                    source = _const_str(call.args[0], ns)
                    if source is not None:
                        try:
                            _walk(ast.parse(source).body,
                                  ns, path)
                        except (SyntaxError, RecursionError):
                            pass
                elif call.func.id == "delattr" \
                        and len(call.args) >= 2 \
                        and isinstance(
                            call.args[1], ast.Constant) \
                        and isinstance(call.args[1].value, str):
                    # delattr(TestA, 'test_a') un-collects
                    # (census14b).
                    name = call.args[1].value
                    target = call.args[0]
                    if isinstance(target, ast.Name) \
                            and ns.get(target.id,
                                       (None,))[0] == "class":
                        class_id = id(ns[target.id][1])
                        _removed_methods.setdefault(
                            class_id, set()).add(name)
                        _extra_methods.setdefault(
                            class_id, set()).discard(name)
                    elif _is_sys_module(target):
                        ns.pop(name, None)
                elif call.func.id == "setattr" \
                        and len(call.args) >= 3 \
                        and isinstance(
                            call.args[1], ast.Constant) \
                        and isinstance(call.args[1].value, str):
                    # setattr(module, 'test_x', ...) collects
                    # like a def; setattr(TestA, 'test_x',
                    # ...) injects a collected method.
                    name = call.args[1].value
                    target = call.args[0]
                    if name == "__test__" and isinstance(
                            call.args[2], ast.Constant) \
                            and type(
                                call.args[2].value) is bool:
                        # setattr(..., '__test__', False)
                        # (census14b) un-collects module/class.
                        if _is_sys_module(target):
                            ns["__test__"] = (
                                "flag", call.args[2].value)
                        elif isinstance(target, ast.Name):
                            _set_class_flag(
                                ns, target.id,
                                call.args[2].value)
                    elif isinstance(target, ast.Name) \
                            and name.startswith("test_") \
                            and ns.get(target.id, (None,))[0] \
                            == "class":
                        class_id = id(ns[target.id][1])
                        _extra_methods.setdefault(
                            class_id, set()).add(name)
                        _removed_methods.setdefault(
                            class_id, set()).discard(name)
                    elif _is_sys_module(target):
                        _bind_name(ns, name, call.args[2], path)
                    elif name.startswith(("test_", "Test")):
                        ns[name] = _classify(
                            call.args[2], ns, path)
            elif isinstance(node, ast.Delete):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        ns.pop(t.id, None)
                    elif isinstance(t, ast.Attribute) \
                            and isinstance(t.value, ast.Name) \
                            and ns.get(t.value.id,
                                       (None,))[0] == "class":
                        # del TestA.test_a (census14b).
                        class_id = id(ns[t.value.id][1])
                        _removed_methods.setdefault(
                            class_id, set()).add(t.attr)
                        _extra_methods.setdefault(
                            class_id, set()).discard(t.attr)
                    elif isinstance(t, ast.Attribute) \
                            and _is_sys_module(t.value):
                        ns.pop(t.attr, None)
                    elif isinstance(t, ast.Subscript) and \
                            isinstance(t.slice,
                                       ast.Constant) and \
                            isinstance(t.value, ast.Call) \
                            and isinstance(
                                t.value.func, ast.Name) and \
                            t.value.func.id in (
                                "globals", "locals", "vars"):
                        ns.pop(t.slice.value, None)
            elif isinstance(node, ast.ImportFrom):
                mod_name = (node.module or "").rsplit(
                    ".", 1)[-1]
                for alias in node.names:
                    if alias.name == "*":
                        target = _resolve_module(mod_name, path)
                        if target is not None:
                            for k, v in _namespace(
                                    target).items():
                                if k.startswith(("test_", "Test")):
                                    ns.setdefault(k, v)
                        continue
                    asname = alias.asname or alias.name
                    target = _resolve_module(mod_name, path)
                    entry = None
                    if target is not None:
                        entry = _namespace(target).get(alias.name)
                    if entry is not None:
                        ns[asname] = entry
                    elif alias.name == "TestCase":
                        # Aliased TestCase (census14b):
                        # from unittest import TestCase as TC
                        # still collects with an explicit
                        # __init__.
                        ns[asname] = ("testcase",)
                    elif alias.name.startswith("test_"):
                        ns[asname] = ("func", True)
                    elif alias.name.startswith("Test") \
                            or alias.name == "TestCase":
                        ns[asname] = ("imported_class",
                                      mod_name, alias.name)
                    else:
                        ns[asname] = ("imported_class",
                                      mod_name, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    ns[alias.asname
                       or alias.name.split(".")[0]] = ("other",)
            elif isinstance(node, ast.If):
                test = node.test
                truth = _const_truth(test)
                if truth is not None:
                    # if 0: body never runs (census14b).
                    _walk(node.body if truth
                          else node.orelse, ns, path)
                elif _is_type_checking(test):
                    _walk(node.orelse, ns, path)
                elif isinstance(test, ast.UnaryOp) \
                        and isinstance(test.op, ast.Not) \
                        and _is_type_checking(test.operand):
                    _walk(node.body, ns, path)
                else:
                    _walk(node.body, ns, path)
                    _walk(node.orelse, ns, path)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                _walk(node.body, ns, path)
                for handler in node.handlers:
                    _walk(handler.body, ns, path)
                _walk(node.orelse, ns, path)
                _walk(node.finalbody, ns, path)
            elif isinstance(node, ast.Match):
                # match/case defs collect (census14b).
                for case in node.cases:
                    _walk(case.body, ns, path)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                # with ... as test_a collects (census14b).
                for item in node.items:
                    _bind_target_names(
                        item.optional_vars, ns)
                _walk(node.body, ns, path)
            elif isinstance(node, ast.While):
                if _const_truth(node.test) is False:
                    # while False: body never runs.
                    _walk(node.orelse, ns, path)
                else:
                    _walk(node.body, ns, path)
                    _walk(node.orelse, ns, path)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                if _empty_iter(node.iter):
                    # for _ in []: body never runs
                    # (census14b); the else clause does.
                    _walk(node.orelse, ns, path)
                    continue
                # Loop generation (census12c): a literal
                # name list driving globals()[name] = ...
                # or setattr(Class, name, ...) collects
                # every named test; bounded by the list.
                names = []
                if isinstance(node.target, ast.Name) and \
                        isinstance(node.iter,
                                   (ast.List, ast.Tuple)):
                    names = [e.value for e in node.iter.elts
                             if isinstance(e, ast.Constant)
                             and isinstance(e.value, str)]
                expanded = False
                if names and len(names) <= 1000:
                    for stmt in node.body:
                        if isinstance(stmt, ast.Assign) and \
                                len(stmt.targets) == 1 and \
                                isinstance(
                                    stmt.targets[0],
                                    ast.Subscript) and \
                                isinstance(
                                    stmt.targets[0].slice,
                                    ast.Name) and \
                                stmt.targets[0].slice.id == \
                                node.target.id:
                            for name in names:
                                ns[name] = _classify(
                                    stmt.value, ns, path,
                                    _name=name)
                            expanded = True
                        elif isinstance(stmt, ast.Expr) and \
                                isinstance(stmt.value,
                                           ast.Call) and \
                                isinstance(
                                    stmt.value.func,
                                    ast.Name) and \
                                stmt.value.func.id == \
                                "setattr" and \
                                len(stmt.value.args) >= 3 and \
                                isinstance(
                                    stmt.value.args[1],
                                    ast.Name) and \
                                stmt.value.args[1].id == \
                                node.target.id and \
                                isinstance(
                                    stmt.value.args[0],
                                    ast.Name) and \
                                ns.get(stmt.value.args[0].id,
                                       (None,))[0] == "class":
                            entry = ns[
                                stmt.value.args[0].id]
                            for name in names:
                                if name.startswith("test_"):
                                    _extra_methods.setdefault(
                                        id(entry[1]),
                                        set()).add(name)
                            expanded = True
                if not expanded:
                    # for test_a in [lambda] / for test_a,
                    # test_b in [...] collects (census13c/14b).
                    _bind_target_names(node.target, ns)
                    _walk(node.body, ns, path)
                _walk(node.orelse, ns, path)

    def _tree(path):
        if path not in _tree_cache:
            try:
                # BOM file (census14b): utf-8-sig strips
                # the byte-order mark ast.parse chokes on.
                _tree_cache[path] = ast.parse(
                    path.read_bytes().decode(
                        "utf-8-sig", errors="ignore"),
                    filename=str(path))
            except SyntaxError:
                _tree_cache[path] = None
        return _tree_cache[path]

    def _namespace(path):
        if path not in _ns_cache:
            _ns_cache[path] = {}
            tree = _tree(path)
            if tree is None:
                return _ns_cache[path]
            _walk(tree.body, _ns_cache[path], path)
        return _ns_cache[path]

    def _body_ns(node, path):
        if id(node) not in _body_ns_cache:
            ns = {}
            _body_ns_cache[id(node)] = ns
            _walk(node.body, ns, path)
        return _body_ns_cache[id(node)]

    def _resolve_class(entry, near):
        """(class node, path, test_flag) or None."""
        if entry[0] == "class":
            flag = entry[3] if len(entry) > 3 else None
            return entry[1], entry[2], flag
        if entry[0] == "imported_class":
            target = _resolve_module(entry[1] or "", near)
            if target is not None:
                inner = _namespace(target).get(entry[2])
                if inner is not None:
                    return _resolve_class(inner, target)
        return None

    def _nested_entry(name, path):
        # Nested sibling base (census14b): a class nested
        # beside its base, or reached as Outer.Base,
        # inherits exactly like a module-level base.
        tree = _tree(path)
        if tree is None:
            return None
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.ClassDef):
                for inner in stmt.body:
                    if isinstance(inner, ast.ClassDef) \
                            and inner.name == name:
                        return ("class", inner, path)
        return None

    def _base_entries(node, path):
        ns = _namespace(path)
        entries = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                entry = ns.get(base.id)
                if entry is None:
                    entry = _nested_entry(base.id, path)
                entries.append((base.id, entry))
            elif isinstance(base, ast.Attribute):
                entry = None
                if isinstance(base.value, ast.Name):
                    outer = ns.get(base.value.id)
                    if outer is None:
                        outer = _nested_entry(
                            base.value.id, path)
                    if outer and outer[0] == "class":
                        entry = _body_ns(
                            outer[1], path).get(base.attr)
                if entry is None:
                    entry = _classify(base, ns, path)
                entries.append((base.attr, entry))
        return entries

    def _class_facts(node, path, seen=()):
        """(methods, nested, has_init, test_flag, testcase)."""
        if id(node) in seen:
            return set(), [], False, None, False
        seen = seen + (id(node),)
        ns = _body_ns(node, path)
        methods = {name for name, entry in ns.items()
                   if name.startswith("test_")
                   and entry[0] == "func" and entry[1]}
        methods |= _extra_methods.get(id(node), set())
        # del/delattr/rebind (census14b) un-collects.
        methods -= _removed_methods.get(id(node), set())
        nested = [(name, entry) for name, entry in ns.items()
                  if entry[0] in ("class", "imported_class",
                                  "dynclass")]
        has_init = "__init__" in ns
        # __test__ in any assignment shape (census14b)
        # lands in the body namespace as a flag entry.
        flag_entry = ns.get("__test__")
        test_flag = flag_entry[1] if flag_entry and \
            flag_entry[0] == "flag" else None
        # Dataclass dress (census13c): @dataclass mints
        # __init__, so pytest skips the class exactly as
        # an explicit __init__; init=False stands.
        for dec in node.decorator_list:
            dec_name = dec.id if isinstance(dec, ast.Name) \
                else dec.attr if isinstance(
                    dec, ast.Attribute) \
                else dec.func.id if isinstance(
                    dec, ast.Call) and isinstance(
                        dec.func, ast.Name) \
                else dec.func.attr if isinstance(
                    dec, ast.Call) and isinstance(
                        dec.func, ast.Attribute) else ""
            if dec_name == "dataclass":
                init_false = isinstance(dec, ast.Call) and any(
                    kw.arg == "init" and isinstance(
                        kw.value, ast.Constant)
                    and kw.value.value is False
                    for kw in dec.keywords)
                if not init_false:
                    has_init = True
        # Metaclass dress (census13c): __new__ minting
        # d['test_x'] / setattr(cls, 'test_x', ...) collects.
        for kw in node.keywords:
            if kw.arg == "metaclass" and isinstance(
                    kw.value, ast.Name):
                meta = _namespace(path).get(kw.value.id)
                resolved_meta = _resolve_class(meta, path) \
                    if meta else None
                if resolved_meta is not None:
                    for stmt in resolved_meta[0].body:
                        if isinstance(stmt, (
                                ast.FunctionDef,
                                ast.AsyncFunctionDef)) and \
                                stmt.name in (
                                    "__new__", "__init__"):
                            for sub in ast.walk(stmt):
                                if isinstance(sub, ast.Assign):
                                    for t in sub.targets:
                                        if isinstance(
                                                t, ast.Subscript) \
                                                and isinstance(
                                                    t.slice,
                                                    ast.Constant) \
                                                and isinstance(
                                                    t.slice.value,
                                                    str) and \
                                                t.slice.value.startswith(
                                                    "test_"):
                                            methods.add(
                                                t.slice.value)
                                elif isinstance(sub, ast.Call) \
                                        and isinstance(
                                            sub.func, ast.Name) \
                                        and sub.func.id == \
                                        "setattr" and len(
                                            sub.args) >= 2 \
                                        and isinstance(
                                            sub.args[1],
                                            ast.Constant) \
                                        and isinstance(
                                            sub.args[1].value,
                                            str) and \
                                        sub.args[1].value.startswith(
                                            "test_"):
                                    methods.add(
                                        sub.args[1].value)
        testcase = False
        for base_name, entry in _base_entries(node, path):
            if base_name in ("Enum", "IntEnum", "StrEnum",
                             "Flag", "IntFlag"):
                # Enum dress (census13c): not collected.
                has_init = True
            if base_name == "TestCase" or (
                    entry and entry[0] == "testcase"):
                testcase = True
            if entry is None:
                continue
            resolved = _resolve_class(entry, path)
            if resolved is None:
                continue
            # __init_subclass__ dress (census13c): a base
            # minting cls.test_x on subclasses collects
            # that method on every subclass.
            for stmt in resolved[0].body:
                if isinstance(stmt, (ast.FunctionDef,
                                     ast.AsyncFunctionDef)) \
                        and stmt.name == "__init_subclass__":
                    for sub in ast.walk(stmt):
                        if isinstance(sub, ast.Assign):
                            for t in sub.targets:
                                if isinstance(
                                        t, ast.Attribute) \
                                        and t.attr.startswith(
                                            "test_"):
                                    methods.add(t.attr)
                        elif isinstance(sub, ast.Call) \
                                and isinstance(
                                    sub.func, ast.Name) \
                                and sub.func.id == "setattr" \
                                and len(sub.args) >= 2 \
                                and isinstance(
                                    sub.args[1], ast.Constant) \
                                and isinstance(
                                    sub.args[1].value, str) \
                                and sub.args[1].value.startswith(
                                    "test_"):
                            methods.add(sub.args[1].value)
            b_methods, b_nested, b_init, b_flag, b_case = \
                _class_facts(resolved[0], resolved[1], seen)
            methods |= b_methods
            # Nested inherited (census14b): a nested Test
            # class on a base collects on the subclass too.
            own_nested = {name for name, _e in nested}
            nested += [(name, entry) for name, entry
                       in b_nested
                       if name not in own_nested]
            has_init = has_init or b_init
            if test_flag is None:
                test_flag = b_flag
            testcase = testcase or b_case
        methods -= _removed_methods.get(id(node), set())
        return methods, nested, has_init, test_flag, testcase

    def _class_count(name, entry, near, seen=()):
        if entry[0] == "dynclass":
            if entry[2] is False or not name.startswith("Test"):
                return 0
            total = len(entry[1])
            for base in entry[3]:
                if base and base[0] in (
                        "class", "imported_class", "dynclass"):
                    total += _class_count(
                        "TestBase", base, near, seen)
            return total
        resolved = _resolve_class(entry, near)
        if resolved is None:
            return 0
        node, path, outer_flag = resolved
        if id(node) in seen:
            return 0
        methods, nested, has_init, test_flag, testcase = \
            _class_facts(node, path)
        if outer_flag is False or test_flag is False:
            return 0
        if not testcase and not (
                name.startswith("Test") and not has_init):
            return 0
        total = len(methods)
        for nested_name, nested_entry in nested:
            total += _class_count(
                nested_name, nested_entry, path,
                seen + (id(node),))
        return total

    funcs = 0
    for p in files:
        namespace = _namespace(p)
        flag = namespace.get("__test__")
        if flag and flag[0] == "flag" and flag[1] is False:
            # Module __test__ = False (census14b): pytest
            # collects nothing from the file.
            continue
        for name, entry in namespace.items():
            if name.startswith("test_") \
                    and entry[0] == "func" and entry[1]:
                funcs += 1
            elif entry[0] in ("class", "imported_class",
                              "dynclass"):
                funcs += _class_count(name, entry, p)
    return funcs, len(files)


def _readme_test_count_errors(text, funcs, files):
    errors = []
    norm = unicodedata.normalize("NFKC", text)
    found = list(re.finditer(
        r"\(([0-9,]+) test\s+functions in ([0-9]+) files", norm))
    if not found:
        errors.append("test-count: README line missing")
    for m in found:
        # Canonical grouping: 128,71 is a respelled count.
        if m.group(1) != f"{funcs:,}" \
                or m.group(2) != str(files):
            errors.append(
                f"test-count: claim ({m.group(1)} test "
                f"functions in {m.group(2)} files), tree "
                f"carries ({funcs:,} in {files})")
    raw_found = list(re.finditer(
        r"\(([0-9,]+) test\s+functions in ([0-9]+) files", text))
    if len(raw_found) != len(found):
        errors.append("test-count: respelled (non-ASCII) "
                      "count claim")
    for value, raw, respelled in (
            _claims_before(text, "test functions")
            + _claims_after(text, "test functions")):
        if respelled or value != funcs:
            errors.append(
                f"test-count: spelled/roman claim {raw!r} "
                f"({value}), tree carries {funcs}")
    for value, raw, respelled in (
            _claims_before(text, "test files")
            + _claims_after(text, "test files")):
        if respelled or value != files:
            errors.append(
                f"test-count: claim {raw!r} ({value}) test "
                f"files, tree carries {files}")
    # "99 tests in total" is the same claim with the noun
    # shortened (census9c).
    for value, raw, respelled in (
            _claims_before(text, "tests")
            + _claims_after(text, "tests")):
        if respelled or value != funcs:
            errors.append(
                f"test-count: claim {raw!r} ({value}) tests, "
                f"tree carries {funcs}")
    # Synonym nouns (census10c): "99 specs/cases/checks/
    # test-cases" or "test count: 99" is the suite claim
    # renamed; roster-scale values only.
    # Census14b synonyms: modules/classes/methods/items
    # and the pytest-collection phrasings rename the same
    # suite claim.
    for noun in ("specs", "cases", "checks", "test-cases",
                 "test cases", "assertions", "scenarios",
                 "examples", "units", "suites", "modules",
                 "classes", "methods", "pytest tests",
                 "collected tests", "items", "test items",
                 "collected items", "test modules",
                 "test classes", "test methods"):
        if noun.split()[0] not in _normalized(
                text).casefold():
            continue
        for value, raw, respelled in _all_claims(text, noun):
            if respelled or (value >= 20 and value != funcs):
                errors.append(
                    f"test-count: claim {raw!r} ({value}) "
                    f"{noun}, tree carries {funcs}")
    for value, raw, respelled in _claims_after(text, "test"):
        if respelled or (value >= 20 and value != funcs):
            errors.append(
                f"test-count: claim {raw!r} ({value}) after "
                f"'test', tree carries {funcs}")
    return errors


def _readme_census_errors(text, recorded, voting):
    # Census14b: duplicates collapse in a set and an evil
    # str compares equal to anything; check before folding.
    _restore16()
    errors = _exact_unique_errors(
        list(recorded), "census recorded")
    errors += _exact_unique_errors(
        list(voting), "census voting")
    if errors:
        return errors
    recorded, voting = set(recorded), set(voting)
    if recorded & voting:
        errors.append(
            f"census: families in both recorded-only and "
            f"voting sets: {sorted(recorded & voting)}")
    total = len(recorded | voting)
    errors += _claim_errors(text, "evidence families", total,
                            "census")
    # "99 families recorded" drops the adjective and the
    # claim with it (census9c); the honest evidence-families
    # claim reads through the gap adjective as the same 8.
    # Vote-count phrases (census11c) are none-votes claims,
    # not family totals: "0 families vote" / "voting
    # families: 0" must not read as a total of zero.
    fam_text = re.sub(
        r"\b(?:voting\s+families|families\s+vot\w*)"
        r"\s*:\s*\S+|\b\d+\s+families\s+vot\w*"
        r"|\bzero\s+families\s+(?:carry|carries)\b[^.\n]*",
        "", text, flags=re.IGNORECASE)
    for value, raw, respelled in (
            _claims_before(fam_text, "families")
            + _claims_after(fam_text, "families")):
        if respelled or value != total:
            errors.append(
                f"census: claim {raw!r} ({value}) families, "
                f"tree carries {total}")
    # Synonym nouns (census10c): "99 groups/categories
    # recorded" is the census claim renamed.
    for noun in ("groups", "categories"):
        for value, raw, respelled in _all_claims(text, noun):
            if respelled or (value >= 20 and value != total):
                errors.append(
                    f"census: claim {raw!r} ({value}) {noun}, "
                    f"tree carries {total}")
    # Forward census claims (census14b): a count pinned to
    # census/recorded families, census reads, voters,
    # voting families or census votes asserts a census
    # state the tree must actually carry.
    for noun, expected in (
            ("census families", total),
            ("recorded families", len(recorded)),
            ("census reads", total),
            ("voters", len(voting)),
            ("voting families", len(voting)),
            ("census votes", len(voting)),
            ("voting reads", len(voting))):
        if noun.split()[0] not in _normalized(
                text).casefold():
            continue
        for value, raw, respelled in _all_claims(text, noun):
            if respelled or value != expected:
                errors.append(
                    f"census: claim {raw!r} ({value}) {noun}, "
                    f"tree carries {expected}")
    # None-votes in any dress (census9c/10c): "No family
    # votes", "families do not vote", "voting: none" after
    # a family earns one is the same stale inverse.
    none_votes = any(re.search(
        r"\b(?:none|no\s+(?:family|families|one)|zero|"
        r"not\s+one)\b[^.\n]{0,30}?\bvot(?:e|es|ing)\b"
        r"|\bfamil(?:y|ies)\s+(?:do|does)\s+not\s+vote\b"
        r"|\bvoting\s*:\s*(?:none|zero|0)\b"
        r"|\bno\s+family\s+casts?\b[^.\n]{0,20}?\bvot"
        # Synonym dress (census11c): no votes are cast,
        # voting families: 0, families vote: none, and a
        # blanket recorded-only claim are the same inverse.
        r"|\bno\s+votes?\s+(?:are|is)\s+cast\b"
        r"|\bvoting\s+families\s*:\s*(?:none|zero|0)\b"
        r"|\bfamilies\s+vot\w*\s*:\s*(?:none|zero|0)\b"
        r"|\bfamilies\s+are\s+recorded[- ]only\b"
        r"|\b0\s+families\s+vot\w*\b"
        # Plain-phrase dress (census12c): every/all family
        # recorded-only or shadow, never-vote, voting
        # disabled, and no decision weight are the same
        # none-votes claim in plain English.
        r"|\b(?:every|all|each)\s+famil(?:y|ies)\s+"
        r"(?:is|are)\s+(?:all\s+)?(?:recorded[- ]only|"
        r"shadow|not\s+live|inactive|disabled)\b"
        r"|\bfamilies\s+(?:are\s+all\s+)?(?:shadow|"
        r"recorded[- ]only)\b"
        r"|\bno\s+famil(?:y|ies)\s+(?:is|are)\s+live\b"
        r"|\bfamil(?:y|ies)\s+never\s+vot\w*\b"
        r"|\bvoting\s+is\s+(?:disabled|off)\b"
        r"|\bno\s+(?:census\s+)?famil(?:y|ies)\s+"
        r"(?:carries|carry)\s+(?:decision\s+)?weight\b"
        r"|\bzero\s+families\s+(?:carry|carries)\s+"
        r"(?:decision\s+)?weight\b"
        # Census14b inverse dress: bare cast/voting-family
        # forms and families-all-shadow.
        r"|\bno\s+votes?\s+cast\b"
        r"|\b0\s+votes?\s+cast\b"
        r"|\bvotes?\s*:\s*(?:none|zero|0)\b"
        r"|\b(?:0|no|zero|none)\s+voting\s+families\b"
        r"|\bfamilies\s+all\s+(?:shadow|recorded[- ]only)\b",
        variant, re.IGNORECASE)
        for variant in _variants(text))
    voting_claim = any(re.search(
        r"(?<!0 )(?<!zero )(?<!no )(?<!none )"
        r"\b(?:playbooks|families|family)\s+"
        r"(?:now\s+|all\s+)?vot(?:e|es|ing)\b"
        r"(?!\s*:\s*(?:none|zero|0)\b)"
        r"|\b(?:one|two|three|[1-9]\d*)\s+"
        r"(?:families|family|playbooks)\s+vot\w*\b"
        # Census14b forward dress: voting switched on.
        r"|\bvoting\s+(?:is\s+)?(?:enabled|on|active|live)\b"
        r"|\bcensus\s+voting\s+(?:is\s+)?(?:enabled|on)\b",
        variant, re.IGNORECASE)
        for variant in _variants(text))
    if any(_AUTHORITY_CLAIM_RE.search(variant)
           for variant in _variants(text)):
        errors.append(
            "census: forged authority claim stamps a "
            "vote/dissent the tree does not carry")
    if not voting and voting_claim:
        errors.append(
            "census: README claims a vote but no voting "
            "family exists")
    if voting and none_votes:
        errors.append(
            "census: README says 'None votes' but voting "
            f"families exist: {sorted(voting)}")
    if not voting and not none_votes:
        errors.append(
            "census: no voting family but README never says "
            "'None votes'")
    for noun in ("vote in the judgment",
                 "votes in the judgment"):
        for value, raw, respelled in (
                _claims_before(text, noun)
                + _claims_after(text, noun)):
            if respelled or value != len(voting):
                errors.append(
                    f"census: claim {raw!r} before {noun!r}, "
                    f"voting families: {len(voting)}")
    return errors


def _family_word_errors():
    families = set(RECORDED_ONLY_REASONS) | set(CENSUS_READ_NAMES)
    errors = _exact_unique_errors(
        list(_FAMILY_WORDS), "family words keys")
    errors += _exact_unique_errors(
        list(RECORDED_ONLY_REASONS), "census recorded")
    errors += _exact_unique_errors(
        list(CENSUS_READ_NAMES), "census voting")
    if set(_FAMILY_WORDS) != families:
        errors.append(
            f"family words: keys {sorted(_FAMILY_WORDS)} != "
            f"census families {sorted(families)}")
    # Census14b: case/space/NBSP respellings of the same
    # plain words collapse two families into one row just
    # like an exact duplicate.
    values = [" ".join(
        str(words).translate(_INVISIBLE)
        .replace("\u00a0", " ").casefold().split())
        for words in _FAMILY_WORDS.values()]
    if len(values) != len(set(values)):
        errors.append("family words: duplicate plain words "
                      "collapse two families into one row")
    for fam, words in _FAMILY_WORDS.items():
        if type(words) is not str or not words.strip() \
                or "_" in words or "\n" in words \
                or words.translate(_INVISIBLE) != words:
            errors.append(
                f"family words: {fam!r} renders as {words!r}, "
                "not plain words")
    return errors


def test_readme_registry_count_and_list_match_registry():
    assert _readme_registry_errors(
        _readme_text(), PLAYBOOK_NAMES) == []


def test_readme_test_counts_match_tree():
    funcs, files = _count_test_functions(ROOT / "tests")
    assert _readme_test_count_errors(
        _readme_text(), funcs, files) == []


def test_readme_census_count_matches_census_reads():
    assert _readme_census_errors(
        _readme_text(), RECORDED_ONLY_REASONS,
        CENSUS_READ_NAMES) == []

def test_playbooks_command_count_is_computed():
    _desc, handler = MT5_COMMANDS["/playbooks"]
    res = handler(CommandContext(journal=None), [])
    assert (f"all {len(EXECUTE_PLAYBOOK_NAMES)} playbooks are "
            f"live") in res.text
    for name in PLAYBOOK_NAMES:
        assert name in res.text


_BANNED_COUNT_RE = re.compile(
    r"\b(?:31|33|34|36)\b|thirty[- ](?:one|three|four|six)")
_HYPHEN_PLAYBOOK_RE = re.compile(
    r"([^\s]+?)-playbook\b", re.IGNORECASE)
_ALL_DIGIT_PLAYBOOKS_RE = re.compile(
    r"\ball\s+(\d[\d,]*)\s+playbooks\b", re.IGNORECASE)


def _banned_near(lowered, banned_spans, word, window=60):
    """Exact equivalent of the census11c synonym prefilter
    regex ``banned[^.\n]{0,60}word|word[^.\n]{0,60}banned``
    (perf21b): that search backtracked over every surface
    for every synonym noun; occurrence windows decide the
    same existence question in C substring scans."""
    starts = []
    pos = lowered.find(word)
    while pos != -1:
        starts.append(pos)
        pos = lowered.find(word, pos + 1)
    if not starts:
        return False
    for b_start, b_end in banned_spans:
        # banned ... word
        i = bisect.bisect_left(starts, b_end)
        if i < len(starts) and starts[i] - b_end <= window:
            gap = lowered[b_end:starts[i]]
            if "." not in gap and "\n" not in gap:
                return True
        # word ... banned: nearest word ending at/before
        # the banned start is the only candidate that can
        # fit the 60-char gap (earlier words end earlier).
        j = bisect.bisect_right(
            starts, b_start - len(word)) - 1
        if j >= 0:
            w_end = starts[j] + len(word)
            if b_start - w_end <= window:
                gap = lowered[w_end:b_start]
                if "." not in gap and "\n" not in gap:
                    return True
    return False


_ROSTER_SYNONYMS = frozenset((
    "strategies", "systems", "algorithms", "detectors",
    "roster entries"))
_MEASURE_SYNONYMS = frozenset(("setups", "signals", "entries"))
_NUMBER_SPAN_RE = re.compile(
    r"\b\d[\d,]*\b|\b(?:" + "|".join(
        list(_ONES) + list(_TENS) + ["hundred"]) + r")\b")


def _roster_context(text, noun, raw):
    """Live/registry context around a measurement-noun
    claim (census14b): "138 setups are live" is a roster
    claim; "101 setups armed" is a measurement."""
    raw_pat = re.escape(raw).replace(r"\-", r"[- ]")
    noun_pat = re.escape(noun).replace(r"\ ", r"\s+")
    context = (r"(?:live|registered|roster|registry|"
               r"on\s+demo|in\s+total)")
    return bool(re.search(
        r"\ball\s+" + raw_pat + r"\s+" + noun_pat + r"\b"
        r"|\b" + raw_pat + r"\s+(?:\w+\s+){0,2}?" + noun_pat
        + r"\b[^.\n]{0,30}?\b" + context + r"\b"
        r"|\b" + noun_pat + r"\b[^.\n]{0,20}?\b" + raw_pat
        + r"\b[^.\n]{0,30}?\b" + context + r"\b",
        _normalized(text), re.IGNORECASE))


def _current_surfaces(root):
    """Every current surface (census14b widening): root
    docs, docs/, specs/, package markdown, gs-core docs,
    all scripts, and root config/code — a stale count in
    any of them rots silently if the guard never reads it."""
    root = Path(root)
    surfaces = set(root.glob("*.md"))
    surfaces |= set((root / "docs").rglob("*.md"))
    surfaces |= set((root / "specs").glob("*.md"))
    surfaces |= set((root / "goldenswing").rglob("*.md"))
    surfaces |= set((root / "goldenswing").rglob("*.py"))
    surfaces |= set((root / "gs-core").glob("*.md"))
    surfaces |= set((root / "scripts").rglob("*.py"))
    surfaces |= set(root.glob("*.toml"))
    surfaces |= set(root.glob("*.py"))
    return sorted(surfaces)


def _stale_count_hits(surfaces, root, expected=None):
    """Banned stale roster counts in any respelling (census7c):
    fullwidth/zero-width digits, spelled, roman, hyphenated or
    split across lines normalize to the same claim before the
    ban reads them.  Historical accounting ("31 at step18 +3")
    names no noun and stays legal.

    Census8c: claims after the noun and singular-adjective
    claims count too, and any roster-scale plural claim that
    is not the registry is stale — the banned set alone let
    "100 playbooks" rot in a current surface.  Subset claims
    below roster scale ("3 playbooks measured") stay legal;
    singular counts of evaluations ("719 playbook
    evaluations") are not roster claims."""
    _restore16()
    banned = {31, 33, 34, 36}
    if expected is None:
        expected = len(PLAYBOOK_NAMES)
    hits = []
    for p in surfaces:
        text = p.read_text(errors="ignore")
        playbook_claims = _claims_before(text, "playbooks") \
            + _claims_after(text, "playbooks")
        for noun, claims in (
                ("playbooks", playbook_claims),
                ("playbook",
                 _claims_before(text, "playbook")),
                ("registered",
                 _claims_before(text, "registered"))):
            for value, raw, _r in claims:
                if value in banned or (
                        noun == "playbooks" and value >= 20
                        and value != expected):
                    hits.append(
                        f"{p.relative_to(root)}: stale count "
                        f"{raw!r} {noun}")
        # Hyphenated singular is a roster claim at any scale
        # (census9c): "100-playbook roster" is not an
        # evaluation count like "719 playbook evaluations".
        _norm_text = _normalized(text)
        for m in _HYPHEN_PLAYBOOK_RE.finditer(
                _norm_text) if "-playbook" in \
                _norm_text.casefold() else ():
            digit = _digit_claim(m.group(1))
            value = digit[0] if digit else _spelled_value(
                m.group(1))
            if value is not None and (
                    value in banned or (
                        value >= 20 and value != expected)):
                hits.append(
                    f"{p.relative_to(root)}: stale count "
                    f"{m.group(1)!r} playbook")
        # Synonym nouns in surfaces (census11c/14b): roster
        # synonyms (strategies/systems/algorithms/
        # detectors/roster entries) are roster claims at
        # roster scale — "138 strategies" / "thirty-eight
        # strategies" beside a 139 registry is stale.
        # Measurement nouns (setups/signals/entries) carry
        # legit counts ("467 signals", "101 setups armed"),
        # so they bite only at banned values or near-roster
        # scale in live/registry context ("138 setups are
        # live").  Weak synonyms stay banned-only.
        lowered = text.casefold()
        # perf21b: banned spans once per surface, not a
        # backtracking search per synonym noun.
        banned_spans = [(m.start(), m.end()) for m in
                        _BANNED_COUNT_RE.finditer(lowered)]
        number_spans = [(m.start(), m.end()) for m in
                        _NUMBER_SPAN_RE.finditer(lowered)]
        # Weak-synonym hair prefilter (census15b): only a
        # near-roster digit count or a spelled hundred near
        # the noun can be the hair; every number near
        # "methods" in code is not a claim scan trigger.
        hair_spans = [(m.start(), m.end()) for m in
                      re.finditer(r"\b1[1-7][0-9]\b|\bhundred\b",
                                  lowered)]
        for noun in _SYNONYM_NOUNS:
            word = noun.split()[0]
            if word not in lowered:
                continue
            roster_noun = noun in _ROSTER_SYNONYMS
            # Exact-count hair (census15b): weak synonyms
            # (models/variants/patterns/...) at 138/140 in
            # live/registry context rename the roster claim
            # exactly like measure nouns; a measured count
            # without that context stays legal.
            measure_noun = not roster_noun
            if not _banned_near(lowered, banned_spans, word) \
                    and not _banned_near(
                        lowered,
                        number_spans if noun in _ROSTER_SYNONYMS
                        or noun in _MEASURE_SYNONYMS
                        else hair_spans,
                        word, window=30):
                continue
            for value, raw, _r in (
                    _claims_before(text, noun)
                    + _claims_after(text, noun)):
                stale = value in banned or (
                    roster_noun and value >= 20
                    and value != expected) or (
                    measure_noun and value != expected
                    and 0.8 * expected <= value
                    <= 1.25 * expected
                    and _roster_context(text, noun, raw))
                if stale:
                    hits.append(
                        f"{p.relative_to(root)}: stale count "
                        f"{raw!r} {noun}")
        for value, raw, _r in _registry_size_claims(text):
            if value in banned or (
                    value >= 20 and value != expected):
                hits.append(
                    f"{p.relative_to(root)}: stale registry "
                    f"size {raw!r}")
        if any(_AUTHORITY_CLAIM_RE.search(variant)
               for variant in _variants(text)):
            hits.append(
                f"{p.relative_to(root)}: forged authority "
                "claim stamps a dissent or off-by-one count")
        # perf21b: ASCII NFKC/invisible-translate identity.
        norm = " ".join(
            (text if text.isascii() else
             unicodedata.normalize(
                 "NFKC", text.translate(_INVISIBLE))).split())
        for m in _ALL_DIGIT_PLAYBOOKS_RE.finditer(norm):
            hits.append(
                f"{p.relative_to(root)}: hand-counted "
                f"'all {m.group(1)} playbooks'")
        _joined = None
        for value, raw, _r in playbook_claims:
            # "all three playbooks" naming a subset is not a
            # roster count; a roster-scale spelled claim is.
            # perf21b: the joined text was rebuilt per claim;
            # no literal "all" means no match can exist.
            if value < 20 or "all" not in lowered:
                continue
            if _joined is None:
                _joined = " ".join(text.split())
            if re.search(r"\ball\s+(?:"
                         + re.escape(raw) + r")\s+playbooks\b",
                         _joined, re.IGNORECASE):
                hits.append(
                    f"{p.relative_to(root)}: hand-counted "
                    f"'all {raw} playbooks'")
    return hits


# Callback pin/restore (census16b): rebinding a judge
# or vocabulary mid-scan must not blind the checks that
# follow; entry seams restore the captured originals.
_PIN16 = tuple(
    (name, globals()[name],
     type(globals()[name])(globals()[name])
     if type(globals()[name]) in (dict, set, frozenset)
     else None)
    for name in (
        "_variants", "_normalized", "_decoded_plains",
        "_cen17_bad", "_cen18_bad", "_cen19_bad",
        "_dressed_variants", "_digit_claim",
        "_AUTHORITY_CLAIM_RE", "_PHRASE_DISSENT_RE",
        "_SYNONYM_NOUNS", "_ROSTER_SYNONYMS",
        "_MEASURE_SYNONYMS", "_claim_errors",
        "_all_claims", "_registry_size_claims"))


def _restore16() -> None:
    for name, value, copied in _PIN16:
        if copied is not None and value != copied \
                and type(value) in (dict, set):
            value.clear()
            value.update(copied)
        if globals().get(name) is not value:
            globals()[name] = value

def test_no_stale_playbook_counts_in_current_surfaces():
    # Census8c: root docs (SPEC/SYSTEM/FEATURES...) and docs
    # subdirectories are current surfaces too — the guard
    # scanned only README + docs/*.md, so a stale count in
    # SPEC.md or docs/mining/ rotted silently.
    surfaces = _current_surfaces(ROOT)
    hits = _stale_count_hits(surfaces, ROOT)
    assert not hits, "\n".join(hits)


def _load_script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_probe_and_backtest_rosters_derive_from_registry():
    probe = _load_script("family_binding_probe")
    assert set(probe.ALL_PLAYBOOKS) == (
        set(PLAYBOOK_NAMES) | set(CONNECTED_ORDER_ROUTES))
    assert len(probe.ALL_PLAYBOOKS) == len(
        set(probe.ALL_PLAYBOOKS))
    backtest = _load_script("backtest_full_engine")
    assert tuple(backtest.EXECUTE_PLAYBOOK_NAMES) == tuple(
        EXECUTE_PLAYBOOK_NAMES)


_TEXT_SUFFIXES = {
    ".py", ".md", ".txt", ".toml", ".cfg", ".ini", ".yaml",
    ".yml", ".json", ".jsonl", ".rs", ".go", ".js", ".ts",
    ".html", ".mq5", ".mod", ".lock", ".csv", ".gitignore", "",
}
_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "venv",
              "node_modules", "target"}


def _conflict_marker_hits(root):
    # Markers built at runtime so this file never carries a
    # literal one and trips its own guard.  A bare seven-equals
    # line is a legal Markdown setext underline, so it counts
    # only in conflict context (same file also carries an
    # angle/diff3 marker — every real conflict does).
    hard = tuple(c * 7 for c in "<>|")
    soft = "=" * 7
    hits = []
    _root_parts = len(root.parts)
    for p in sorted(root.rglob("*")):
        if p.suffix not in _TEXT_SUFFIXES or not p.is_file():
            continue
        if _SKIP_DIRS & set(p.parts[_root_parts:]):
            continue
        # perf21b: a hard marker line needs the marker bytes
        # somewhere in the file; decode/split only then
        # (the exact read_text path below, unchanged).
        raw = p.read_bytes()
        if not any(c.encode() * 7 in raw for c in "<>|"):
            continue
        lines = p.read_text(errors="ignore").splitlines()
        flagged = [(i, ln) for i, ln in enumerate(lines, 1)
                   if ln.startswith(hard)
                   and (len(ln) == 7 or ln[7] in " \t")]
        if flagged:
            flagged += [(i, ln) for i, ln in enumerate(lines, 1)
                        if ln.rstrip() == soft]
        hits += [f"{p.relative_to(root)}:{i}: {ln.strip()}"
                 for i, ln in sorted(flagged)]
    return hits


def test_no_conflict_markers_in_tracked_text():
    # Conflict markers reached main twice via cherry-pick ship
    # (README count line, 2026-12-13).  Unresolved-merge text
    # in any tracked text file fails here, loudly, at ship.
    hits = _conflict_marker_hits(ROOT)
    assert not hits, "unresolved conflict markers:\n" + \
        "\n".join(hits)


def test_conflict_marker_scanner_catches_planted(tmp_path):
    bad = tmp_path / "README.md"
    bad.write_text("\n".join([
        "before", "<" * 7 + " HEAD", "ours", "=" * 7,
        "theirs", ">" * 7 + " abc123 (lane)", "after", ""]))
    hits = _conflict_marker_hits(tmp_path)
    assert [h.split(":")[1] for h in hits] == ["2", "4", "6"]
    # Setext underline alone is not a conflict.
    bad.write_text("Title\n" + "=" * 7 + "\nbody\n")
    assert _conflict_marker_hits(tmp_path) == []


def test_evidence_surface_family_words_cover_census():
    # Exact cover, unique plain words (census7c): a stale extra
    # family or two families sharing words collapses rows.
    assert _family_word_errors() == []
