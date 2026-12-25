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
import bisect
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

_INVISIBLE = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff"
             "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"),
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
_GAP = (r"(?:[\(\[]?(?:" + _GAP_ADJ + r")(?:-[a-z]+)?"
        r"[\)\]]?" + _SEP + r")")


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
    return r"(?<![A-Za-z])" + r"[\u200b\u200c\u200d\ufeff-]?".join(
        re.escape(c) if c != " " else r"\s+"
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


@functools.lru_cache(maxsize=64)
def _normalized(text: str):
    # HTML entities, fullwidth and invisible characters fold
    # to the claim a reader (or renderer) sees (census9c);
    # percent-encoding, literal \\u/\\x escapes and small
    # caps are the same dressing (census10c).
    # perf21b: every stage is guarded by its exact trigger
    # literal — a stage whose trigger is absent is the
    # identity, so plain surfaces return the SAME string
    # and callers skip the duplicate second claim pass.
    if "&" in text:
        text = html.unescape(text)
    # Double-encoded dress (census11c): "%2531" is "%31" is
    # "31"; percent decoding iterates to the reader's text.
    if "%" in text:
        for _ in range(3):
            decoded = text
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
    if text.isascii():
        # NFKC + invisible/small-caps translates are the
        # identity on ASCII (perf21b).
        return text
    folded = unicodedata.normalize(
        "NFKD", text.translate(_INVISIBLE))
    folded = "".join(
        ch for ch in folded
        if not unicodedata.category(ch).startswith("M")
        and not "\ufe00" <= ch <= "\ufe0f")
    return unicodedata.normalize(
        "NFKC", folded).translate(_SMALL_CAPS).translate(
        _CONFUSABLES)


@functools.lru_cache(maxsize=32)
def _variants(text):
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
    # Base64/base32/hex tokens decoding to a count claim:
    # bounded token scan, only a decoded roster noun or
    # digit run earns a variant.
    # Alignment triggers for an encoded roster noun keep
    # honest surfaces off the token decode scan entirely.
    if not any(trigger in norm for trigger in (
            "cGxheW", "BsYXli", "wbGF5Y", "ZmFtaW",
            "GZhbW", "BmYW1p", "706c6179", "66616d69",
            "OBWGC6", "MZQW22", "GMYSA4", "KBQXG4",
            "OBQXG4")):
        return tuple(variants)
    for token in re.findall(r"[A-Za-z0-9+/=_-]{12,}", norm):
        if not any(c.isdigit() for c in token):
            continue
        cands = []
        if re.fullmatch(r"[0-9A-Fa-f]+", token) \
                and len(token) % 2 == 0:
            try:
                cands.append(bytes.fromhex(token))
            except ValueError:
                pass
        padded = token.rstrip("=")
        if len(padded) % 4 != 1:
            try:
                cands.append(base64.b64decode(
                    padded + "=" * (-len(padded) % 4),
                    altchars=b"-_", validate=False))
            except Exception:  # noqa: BLE001, S110
                pass
        if re.fullmatch(r"[A-Z2-7]+", padded):
            try:
                cands.append(base64.b32decode(
                    padded + "=" * (-len(padded) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for cand in cands:
            try:
                plain = cand.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if plain.isprintable() and (
                    "playbook" in plain.casefold()
                    or "famil" in plain.casefold()):
                variants.append(norm.replace(token, plain))
    return tuple(variants)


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
_ROMAN_CLAIM_RE = re.compile(
    r"\b([IVXLCDM]{2,}|[ivxlcdm]{3,})"
    r"(?:" + _SEP + _GAP + r"{0,4})?$")
_AFTER_SEP_RE = re.compile(
    r"\s*(?:(?:->|=>|\u2192)\s*|[:=\u2014-]\s*|"
    r"\(\s*(?:total\s*)?|[\[\{]\s*|#\s*|"
    r"(?:numbering|totaling|totalling|counting|"
    r"total|count|number)\s*:?\s+|"
    r"in\s+total\s*:?\s+|(?=[0-9]))", re.IGNORECASE)
_AFTER_TOKEN_RE = re.compile(r"([^\s,;)]+)")
_AFTER_SPELLED_RE = re.compile(
    r"((?:" + _NUM_WORD + r")"
    r"(?:[\s-]+(?:" + _NUM_WORD + r"))*)", re.IGNORECASE)
_AFTER_ROMAN_RE = re.compile(r"([IVXLCDM]{2,}|[ivxlcdm]{3,})\b")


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
    r"(?:live|trade|trading)\b",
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


def _readme_registry_errors(text, names):
    names = list(names)
    errors = _claim_errors(text, "playbooks", len(names),
                           "registry")
    if _PHRASE_DISSENT_RE.search(_normalized(text)):
        errors.append(
            "registry: plain-phrase dissent denies the "
            "live roster (all/none shadow or not live)")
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
    for p in sorted(root.rglob("*.py")):
        if not _visible(p):
            continue
        modules.setdefault(p.stem, []).append(p)
        if p.name.startswith("test_") \
                or p.name.endswith("_test.py"):
            files.append(p)

    _ns_cache = {}
    _extra_methods = {}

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

    def _classify(value, ns, path, _depth=0,
                  _name=""):
        if isinstance(value, ast.Name):
            return ns.get(value.id, ("other",))
        if isinstance(value, ast.Attribute):
            if value.attr.startswith("test_"):
                return ("func", True)
            if value.attr.startswith("Test") or \
                    value.attr == "TestCase":
                mod = value.value.id if isinstance(
                    value.value, ast.Name) else None
                return ("imported_class", mod, value.attr)
            return ("other",)
        if isinstance(value, ast.Call) and isinstance(
                value.func, ast.Name) \
                and value.func.id == "type" \
                and len(value.args) >= 3 and isinstance(
                    value.args[2], (ast.Dict, ast.DictComp)):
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
            for key, val in zip(value.args[2].keys,
                                value.args[2].values):
                if isinstance(key, ast.Constant) and isinstance(
                        key.value, str):
                    if key.value.startswith("test_"):
                        methods.add(key.value)
                    elif key.value == "__test__" and isinstance(
                            val, ast.Constant) and type(
                                val.value) is bool:
                        flag = val.value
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

    def _walk(stmts, ns, path):
        for node in stmts:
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
                        ns[t.id] = _classify(
                            value, ns, path, _name=t.id)
                    elif isinstance(t, ast.Attribute) \
                            and t.attr == "__test__" \
                            and isinstance(t.value, ast.Name) \
                            and isinstance(value, ast.Constant) \
                            and type(value.value) is bool:
                        entry = ns.get(t.value.id)
                        if entry and entry[0] == "func":
                            ns[t.value.id] = ("func", value.value)
                        elif entry and entry[0] == "class":
                            ns[t.value.id] = (
                                "class", entry[1], entry[2],
                                value.value)
                        elif entry and entry[0] == "dynclass":
                            ns[t.value.id] = (
                                "dynclass", entry[1],
                                value.value, entry[3])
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
                                ns[elt.id] = _classify(
                                    val, ns, path,
                                    _name=elt.id) if val \
                                    is not None else ("other",)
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
                if method == "clear":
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
                        and call.args and isinstance(
                            call.args[0], ast.Constant) \
                        and isinstance(call.args[0].value, str):
                    # exec('def test_x(): ...') collects
                    # (census11c); walk the literal source.
                    try:
                        _walk(ast.parse(
                            call.args[0].value).body, ns, path)
                    except (SyntaxError, RecursionError):
                        pass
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
                    if isinstance(target, ast.Name) \
                            and name.startswith("test_") \
                            and ns.get(target.id, (None,))[0] \
                            == "class":
                        _extra_methods.setdefault(
                            id(ns[target.id][1]),
                            set()).add(name)
                    elif name.startswith(("test_", "Test")):
                        ns[name] = _classify(
                            call.args[2], ns, path)
            elif isinstance(node, ast.Delete):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        ns.pop(t.id, None)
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
                if isinstance(test, ast.Constant) \
                        and type(test.value) is bool:
                    _walk(node.body if test.value
                          else node.orelse, ns, path)
                elif isinstance(test, ast.Name) \
                        and test.id == "TYPE_CHECKING":
                    _walk(node.orelse, ns, path)
                else:
                    _walk(node.body, ns, path)
                    _walk(node.orelse, ns, path)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                _walk(node.body, ns, path)
                for handler in node.handlers:
                    _walk(handler.body, ns, path)
                _walk(node.orelse, ns, path)
                _walk(node.finalbody, ns, path)
            elif isinstance(node, (ast.With, ast.AsyncWith,
                                   ast.While)):
                _walk(node.body, ns, path)
                _walk(getattr(node, "orelse", []), ns, path)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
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
                    if isinstance(node.target, ast.Name) \
                            and node.target.id.startswith(
                                "test_"):
                        # for test_a in [lambda]: pass
                        # collects (census13c).
                        ns[node.target.id] = ("func", True)
                    _walk(node.body, ns, path)
                _walk(node.orelse, ns, path)

    def _namespace(path):
        if path not in _ns_cache:
            _ns_cache[path] = {}
            try:
                tree = ast.parse(
                    path.read_text(errors="ignore"),
                    filename=str(path))
            except SyntaxError:
                return _ns_cache[path]
            _walk(tree.body, _ns_cache[path], path)
        return _ns_cache[path]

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

    def _base_entries(node, path):
        ns = _namespace(path)
        entries = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                entries.append((base.id, ns.get(base.id)))
            elif isinstance(base, ast.Attribute):
                entries.append((base.attr, _classify(
                    base, ns, path)))
        return entries

    def _class_facts(node, path, seen=()):
        """(methods, nested, has_init, test_flag, testcase)."""
        if id(node) in seen:
            return set(), [], False, None, False
        seen = seen + (id(node),)
        ns = {}
        _walk(node.body, ns, path)
        methods = {name for name, entry in ns.items()
                   if name.startswith("test_")
                   and entry[0] == "func" and entry[1]}
        methods |= _extra_methods.get(id(node), set())
        nested = [(name, entry) for name, entry in ns.items()
                  if entry[0] in ("class", "imported_class",
                                  "dynclass")]
        has_init = "__init__" in ns
        test_flag = None
        for stmt in node.body:
            if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name)
                    and t.id == "__test__"
                    for t in stmt.targets) and isinstance(
                    stmt.value, ast.Constant) \
                    and type(stmt.value.value) is bool:
                test_flag = stmt.value.value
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
            if base_name == "TestCase":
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
            b_methods, _b_nested, b_init, b_flag, b_case = \
                _class_facts(resolved[0], resolved[1], seen)
            methods |= b_methods
            has_init = has_init or b_init
            if test_flag is None:
                test_flag = b_flag
            testcase = testcase or b_case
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
        for name, entry in _namespace(p).items():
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
    for noun in ("specs", "cases", "checks", "test-cases",
                 "test cases", "assertions", "scenarios",
                 "examples", "units", "suites"):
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
    recorded, voting = set(recorded), set(voting)
    errors = []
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
    # None-votes in any dress (census9c/10c): "No family
    # votes", "families do not vote", "voting: none" after
    # a family earns one is the same stale inverse.
    none_votes = bool(re.search(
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
        r"(?:decision\s+)?weight\b",
        text, re.IGNORECASE))
    voting_claim = bool(re.search(
        r"(?<!0 )(?<!zero )(?<!no )(?<!none )"
        r"\b(?:playbooks|families|family)\s+"
        r"(?:now\s+|all\s+)?vot(?:e|es|ing)\b"
        r"(?!\s*:\s*(?:none|zero|0)\b)"
        r"|\b(?:one|two|three|[1-9]\d*)\s+"
        r"(?:families|family|playbooks)\s+vot\w*\b",
        text, re.IGNORECASE))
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
    errors = []
    if set(_FAMILY_WORDS) != families:
        errors.append(
            f"family words: keys {sorted(_FAMILY_WORDS)} != "
            f"census families {sorted(families)}")
    values = list(_FAMILY_WORDS.values())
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
    assert _readme_registry_errors(README, PLAYBOOK_NAMES) == []


def test_readme_test_counts_match_tree():
    funcs, files = _count_test_functions(ROOT / "tests")
    assert _readme_test_count_errors(README, funcs, files) == []


def test_readme_census_count_matches_census_reads():
    assert _readme_census_errors(
        README, RECORDED_ONLY_REASONS, CENSUS_READ_NAMES) == []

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


def _banned_near(lowered, banned_spans, word):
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
        if i < len(starts) and starts[i] - b_end <= 60:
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
            if b_start - w_end <= 60:
                gap = lowered[w_end:b_start]
                if "." not in gap and "\n" not in gap:
                    return True
    return False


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
        # Synonym nouns in surfaces (census11c): banned
        # values only — "67 signals" / "38 methods" are
        # legit non-roster counts in code and docs.
        lowered = text.casefold()
        # perf21b: banned spans once per surface, not a
        # backtracking search per synonym noun.
        banned_spans = [(m.start(), m.end()) for m in
                        _BANNED_COUNT_RE.finditer(lowered)]
        for noun in _SYNONYM_NOUNS:
            # Banned values only: no banned count near the
            # noun, no claim to read (keeps the surface
            # scan cheap on large code files).
            if not banned_spans or not _banned_near(
                    lowered, banned_spans, noun.split()[0]):
                continue
            for value, raw, _r in (
                    _claims_before(text, noun)
                    + _claims_after(text, noun)):
                if value in banned:
                    hits.append(
                        f"{p.relative_to(root)}: stale count "
                        f"{raw!r} {noun}")
        for value, raw, _r in _registry_size_claims(text):
            if value in banned or (
                    value >= 20 and value != expected):
                hits.append(
                    f"{p.relative_to(root)}: stale registry "
                    f"size {raw!r}")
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


def test_no_stale_playbook_counts_in_current_surfaces():
    # Census8c: root docs (SPEC/SYSTEM/FEATURES...) and docs
    # subdirectories are current surfaces too — the guard
    # scanned only README + docs/*.md, so a stale count in
    # SPEC.md or docs/mining/ rotted silently.
    surfaces = sorted(ROOT.glob("*.md"))
    surfaces += sorted((ROOT / "docs").rglob("*.md"))
    surfaces += sorted((ROOT / "goldenswing").rglob("*.py"))
    surfaces += sorted((ROOT / "scripts").glob("*.py"))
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
