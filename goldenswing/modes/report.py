"""Phase-5 report: MODES.md + data/modes_results.json.

Runs the three modes independently, then the swing routing study
(OFF → measured matrix → ON), and writes the numbers.  The verdict
prose in MODES.md is hand-written after the run, against these
numbers — the generator only guarantees the numbers are all here.
"""
from __future__ import annotations

import argparse
import base64 as _b64
import codecs as _codecs
import html as _html
import json
import math
import os
import sys
import re
import tempfile
import unicodedata
from urllib.parse import unquote as _unquote
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from ..backtest.data import REPO_ROOT
from .config import FAST_SCALP, SCALP, SWING, _authority_name
from .routing import (PHASE_GROUPS, _cell_consistent,
                      _fold_phase, _fold_playbook, matrix_rows)
from .runner import ModeRun, RoutingStudy, run_mode, run_swing_routing
from ..golden.detector import PLAYBOOKS


_MAX_RENDER = 1e15


def _plain_dict(b) -> dict:
    """Stored entries: a lying dict subclass's get/items must
    not fabricate stats the book never carried (modes6a).
    Duplicate canonical keys (lying-hash twins, respelled
    duplicates) are ambiguous evidence: the whole dict reads
    unknown rather than letting insertion order win (modes9c)."""
    if not isinstance(b, dict):
        return {}
    plain = dict.copy(b)
    seen = set()
    for k in plain:
        if isinstance(k, str):
            # Separator respellings are one key here:
            # win-rate == win_rate (modes9c).
            variants = _canon_variants(k)
            if variants & seen:
                return {}
            seen |= variants
    return plain


_NUMPY_SCALARS = frozenset({
    "float16", "float32", "float64", "longdouble",
    "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64"})


def _plain_float(v):
    # Exact Decimal/Fraction/numpy dress renders; masked and
    # lying-subclass shapes stay n/a (modes7a).
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, float):
            return float.__float__(v)
        if isinstance(v, int):
            return float(int.__int__(v))
        if type(v) is Decimal:
            return float(v) if v.is_finite() else None
        if type(v) is Fraction:
            return float(v)
        if type(v).__module__ == "numpy" \
                and type(v).__name__ in _NUMPY_SCALARS:
            return float(v)
    except OverflowError:
        return None
    return None


def _num(b, key: str, lo=None, hi=None):
    """Bounded finite stat or None — unknown is n/a, never a
    fabricated 0.0 win rate / PF / Sharpe.  Stored value, never
    a lying subclass's __float__ (modes6a)."""
    v = _plain_dict(b).get(key)
    v = _plain_float(v)
    if v is None:
        return None
    if not math.isfinite(v) or abs(v) > _MAX_RENDER:
        return None
    if lo is not None and v < lo:
        return None
    if hi is not None and v > hi:
        return None
    return v


def _fmt(v, fmt="{:.2f}"):
    """Render without rounding dressing: a nonzero value must
    never render as 0.00/+0.000/-0.00 (epsilon avg R, return,
    Sharpe, cost-R all read as exactly nothing at fixed
    precision — modes9c).  Precision grows until the rendered
    number carries the sign, then scientific notation."""
    if v is None:
        return "n/a"
    m = re.fullmatch(r"\{:\+?\.(\d+)f\}", fmt)
    if m is None:
        return fmt.format(v)
    sign = "+" if ":+" in fmt else ""
    decimals = int(m.group(1))
    for d in range(decimals, 7):
        text = format(v, f"{sign}.{d}f")
        if v == 0 or float(text) != 0.0:
            return text
    return format(v, f"{sign}.2e")


def _fmt_pct(v):
    """Win/share %: 99.99% must not render 100.0 and 0.04%
    must not render 0.0 — the boundary is the claim (modes9c)."""
    if v is None:
        return "n/a"
    for d in range(1, 7):
        text = format(v, f".{d}f")
        if v in (0.0, 100.0) or float(text) not in (0.0, 100.0):
            return text
    return "<100.0" if v > 50.0 else ">0.0"


def _fmt_pf(v):
    """PF: 0.9996 must not render 1.00 (break-even dressing)."""
    if v is None:
        return "n/a"
    for d in range(2, 7):
        text = format(v, f".{d}f")
        if v == 1.0 or float(text) != 1.0:
            return text
    return "<1.00" if v < 1.0 else ">1.00"


def _fmt_gate(v):
    """Threshold/cap gate: 59.99999 must not render 60."""
    if v is None:
        return "n/a"
    text = format(v, "g")
    if float(text) == v:
        return text
    for d in range(2, 8):
        text = format(v, f".{d}f").rstrip("0").rstrip(".")
        if float(text) != round(v) or v == round(v):
            return text
    return format(v, ".6g")


def _count(v):
    f = _plain_float(v)
    if f is None:
        return None
    if not math.isfinite(f) or f < 0 or f > 10 ** 12 \
            or f != int(f):
        return None
    return int(f)


def _n(v) -> str:
    n = _count(v)
    return str(n) if n is not None else "n/a"


_SECRET_WORDS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "credential",
    "credentials", "authorization", "bearer", "auth", "apikey",
    "privatekey", "accesskey", "sessionkey", "session",
    "cookie", "jwt", "private", "mnemonic", "pin", "otp",
    "passcode", "passphrase"})
_SECRET_TEXT_RES = (
    # Authorization: Bearer <value> — the old pattern redacted
    # only the word Bearer and leaked the credential (modes7a).
    re.compile(r"(?i)\b(authorization\s*[:=]\s*"
               r"(?:bearer|basic|digest)\s+)\S+"),
    re.compile(r"(?i)\b(bearer|basic|digest)\s+\S+"),
    re.compile(r"(?i)\b(token|secret|password|passwd|pwd|"
               r"api[_\- ]?key|private[_\- ]?key|credential|"
               r"authorization|cookie|session|jwt|private|"
               r"seed[ _\-]?phrase|mnemonic|pin|otp|passcode|"
               r"passphrase|gbxra|frperg|cnffjbeq|"
               r"t[_\.\- ]o[_\.\- ]k[_\.\- ]e[_\.\- ]n)"
               r"\b\s*(?:[:=]|is)\s*\S+"),
    # Compound secret keys (feed12b): refresh_token=/secret_key=/
    # session_id=/auth_code= leaked beside the bare pattern.
    # Honest token_count=/session_open=/pin_bar= carry no secret
    # suffix and survive verbatim.
    re.compile(r"(?i)\b(?!(?:fencing_token|currency_code)\s*[:=])([A-Za-z][A-Za-z0-9]*"
               r"(?:[_\-](?:token|secret|key|code|id|auth|"
               r"credential|password|passwd))+)"
               r"\s*(?:[:=]|is)\s*\S+"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)

_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f",
    "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s",
    "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})

_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    # Armenian / Cherokee / Canadian / IPA twins (feed13b).
    "\u0561": "a", "\u0562": "b", "\u0581": "c", "\u0564": "d",
    "\u0565": "e", "\u0563": "g", "\u0570": "h", "\u056b": "i",
    "\u056f": "k", "\u056c": "l", "\u0574": "m", "\u0576": "n",
    "\u0585": "o", "\u057a": "p", "\u0580": "r", "\u057d": "s",
    "\u057f": "t", "\u0578": "u", "\u057e": "v", "\u056d": "x",
    "\u0575": "y", "\u0566": "z",
    "\u13aa": "a", "\u13cf": "b", "\u13df": "c", "\u13a0": "d",
    "\u13a1": "e", "\u13ac": "e", "\u13bb": "h", "\u13a5": "i", "\u13e6": "k",
    "\u13de": "l", "\u13b7": "m", "\u13c1": "n", "\u13be": "o",
    "\u13e2": "p", "\u13d2": "r", "\u13cd": "s", "\u13d6": "t",
    "\u13a4": "u", "\u13a9": "y",
    "\u140a": "a", "\u1401": "e", "\u1403": "i", "\u1405": "o",
    "\u0251": "a", "\u025b": "e", "\u0259": "e", "\u026a": "i",
    "\u0131": "i", "\u0254": "o", "\u00f8": "o", "\u0275": "o",
    "\u028a": "u", "\u0283": "s", "\u0292": "z", "\u0261": "g",
    "\u0142": "l", "\u014b": "n", "\u028b": "v", "\u028c": "v"})


_LETTER_CLASS = {
    "a": "[a4@\\u0430\\u03b1]", "b": "[b8]", "c": "[c\\u0441\\u03f2]",
    "d": "[d]", "e": "[e3\\u0435\\u03b5]", "g": "[g9]",
    "i": "[i1!\\u0456\\u03b9]", "k": "[k\\u03ba]",
    "l": "[l1|]", "n": "[n\\u03bd]", "o": "[o0\\u043e\\u03bf]",
    "p": "[p\\u0440\\u03c1]", "r": "[r]", "s": "[s5$]",
    "t": "[t7\\u03c4]", "u": "[u]", "v": "[v\\u03bd]",
    "w": "[w]", "x": "[x\\u0445\\u03c7]", "y": "[y\\u0443]",
    "z": "[z2]",
}


def _word_rx(word: str) -> str:
    return "".join(_LETTER_CLASS.get(ch, ch) for ch in word)


_SECRET_WORD_RX = "|".join(_word_rx(w) for w in (
    "token", "secret", "password", "passwd", "credential",
    "credentials", "authorization", "bearer", "pwd"))
_SECRET_EXTRA_RES = (
    # URL credentials: https://user:<value>@host
    (re.compile(r"(://[^/\s:@]+:)[^/\s@]+(@)"),
     r"\1<redacted>\2"),
    # Known token shapes, bare: GitHub/Slack/JWT/Telegram bot.
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{8,}"),
     "<redacted>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{8,}"), "<redacted>"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{8,}"), "<redacted>"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
                r"\.[A-Za-z0-9_\-]{4,}"), "<redacted>"),
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_\-]{20,}"), "<redacted>"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}"), "<redacted>"),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{8,}"), "<redacted>"),
    (re.compile(r"\bnpm_[A-Za-z0-9]{20,}"), "<redacted>"),
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}"), "<redacted>"),
    # Leet/homoglyph secret words, assigned or bare before a
    # token-shaped value: t0ken=<v>, tоken=<v>, token <v>.
    (re.compile(r"(?i)\b(?:" + _SECRET_WORD_RX + r"|"
                + _word_rx("api") + r"[\s_\-]?" + _word_rx("key")
                + r"|" + _word_rx("private") + r"[\s_\-]?"
                + _word_rx("key")
                + r")\b\s*(?:[:=]|is)?\s*[\"']?[A-Za-z0-9_\-./+]{8,}"),
     "<redacted>"),
)


def _fold_secret_text(text: str) -> str:
    # Invisible tag chars encode ASCII invisibly: decode
    # them, never strip the letter they carry (feed13b).
    # A repr-escaped invisible (\\u200b in an error message)
    # is the same split dress.
    text = re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\U([0-9a-fA-F]{8})",
                  lambda m: chr(int(m.group(1), 16))
                  if int(m.group(1), 16) < 0x110000
                  else m.group(0), text)
    text = "".join(chr(ord(c) - 0xE0000)
                   if 0xE0020 <= ord(c) <= 0xE007E else c
                   for c in text)
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.translate(_SMALL_CAPS).translate(_CONFUSABLES)
    folded = "".join(c.casefold() if ord(c) > 127 else c
                     for c in folded)
    return folded.translate(_CONFUSABLES)


def _encoded_secret_blobs(text: str) -> str:
    """Base64/base32/hex blob decoding to a secret assignment
    is that assignment in encoded dress (feed13b); an honest
    encoded measurement (token_count=42) survives."""
    def _judge(token):
        cands = []
        if re.fullmatch(r"[0-9a-fA-F]{16,}", token) \
                and len(token) % 2 == 0:
            try:
                cands.append(bytes.fromhex(token).decode())
            except (ValueError, UnicodeDecodeError):
                pass
        for decoder in (_b64.b64decode, _b64.b32decode):
            try:
                raw = token.upper() \
                    if decoder is _b64.b32decode else token
                pad = (-len(raw) % (8 if decoder is _b64.b32decode
                                     else 4))
                cands.append(decoder(raw + "=" * pad).decode())
            except Exception:  # noqa: BLE001, S110 - not this dress
                pass
        return any(rx.search(_fold_secret_text(c))
                   for c in cands for rx in _SECRET_TEXT_RES)
    return re.sub(r"[A-Za-z0-9+/=_-]{16,}",
                  lambda m: "<redacted>" if _judge(m.group(0))
                  else m.group(0), text)


def _apply_redact(text: str) -> str:
    text = _encoded_secret_blobs(text)
    for rx in _SECRET_TEXT_RES:
        text = rx.sub(
            lambda m: (m.group(1) + "<redacted>"
                       if m.lastindex else "<redacted>"), text)
    for rx, repl in _SECRET_EXTRA_RES:
        text = rx.sub(repl, text)
    return text


def _redact(text: str) -> str:
    # Encoded respellings (%74oken=, &#116;oken=) and zero-width
    # splits carry the same secret: judge the decoded text, and
    # render the redacted decoded form rather than leaking the
    # encoded original (modes9c).
    text = "".join(chr(ord(c) - 0xE0000)
                   if 0xE0020 <= ord(c) <= 0xE007E else c
                   for c in text)
    decoded = "".join(ch for ch in text
                      if unicodedata.category(ch) != "Cf")
    # Fullwidth/small-caps secret words are the same assignment
    # (feed11b): judge and render the folded form.
    decoded = unicodedata.normalize(
        "NFKC", decoded).translate(_SMALL_CAPS)
    for _ in range(3):
        nxt = _unquote(_html.unescape(decoded))
        if nxt == decoded:
            break
        decoded = nxt
    redacted = _apply_redact(decoded)
    if redacted != decoded:
        return redacted
    # Homoglyph/accented/tag-split dress (feed13b): judge the
    # folded form; only a secret found there renders folded,
    # honest accented text survives verbatim.
    folded = _fold_secret_text(decoded)
    folded_redacted = _apply_redact(folded)
    return folded_redacted if folded_redacted != folded else decoded


_LEET_FOLD = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    "@": "a", "$": "s", "!": "i"})


def _canon_key(key: str) -> str:
    text = str.__str__(key)
    # Encoded respellings (%74oken, &#116;oken, \\u0077in_rate)
    # are the same key (feed13b duplicate twins).
    for _ in range(3):
        nxt = _unquote(_html.unescape(text))
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == text:
            break
        text = nxt
    # Homoglyph/accented/invisible fold (feed13b): Armenian/
    # Cherokee/Canadian/IPA/accented and tag/bidi/zero-width
    # twins are one key for duplicate and secret checks alike.
    text = _fold_secret_text(text).casefold()
    text = text.translate(_LEET_FOLD)
    # Separator dress is one key: win-rate == win rate ==
    # win.rate == win_rate.
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def _canon_variants(key: str) -> set:
    """Canonical forms a duplicate twin may hide behind:
    separator-squashed and tag-stripped spellings are the
    same key as the plain one (feed13b)."""
    canon = _canon_key(key)
    stripped = "".join(c for c in str.__str__(key)
                       if not 0xE0000 <= ord(c) <= 0xE007F)
    variants = {canon, canon.replace("_", "")}
    if stripped != key:
        other = _canon_key(stripped)
        variants |= {other, other.replace("_", "")}
    return variants


def _secret_key(key: str) -> bool:
    canon = _canon_key(key)
    words = [w for w in re.split(r"[^a-z0-9]+", canon) if w]
    joined = "".join(words)
    _suffix = {"token", "secret", "key", "code", "id", "auth",
               "credential", "password", "passwd"}
    # Honest compounds survive (feed12b): token_count,
    # session_open/session_bars/session_high, pin_bar are
    # measurements, not credentials -- the old substring match
    # nulled them in strict JSON.  A secret suffix or a second
    # secret word (session_open_token) is still a secret key.
    if words == ["fencing", "token"]:
        return False   # honest fencing counter (feed13b)
    if len(words) > 1 and words[0] in ("margin", "currency") \
            and not any(w in ("token", "secret", "key",
                              "credential", "password", "auth")
                        for w in words[1:]):
        return False   # margin_*/currency_* measurements
    if len(words) == 1:
        # Encoded secret key dress (feed13b): rot13/atbash/
        # base64/base32/hex of token/secret/... is that key.
        cand = words[0]
        decoded = [_codecs.decode(cand, "rot_13"),
                   cand.translate(str.maketrans(
                       "abcdefghijklmnopqrstuvwxyz",
                       "zyxwvutsrqponmlkjihgfedcba"))]
        if re.fullmatch(r"[0-9a-f]{4,}", cand) \
                and len(cand) % 2 == 0:
            try:
                decoded.append(
                    bytes.fromhex(cand).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        for decoder, blob in ((_b64.b64decode, cand),
                              (_b64.b32decode, cand.upper())):
            try:
                pad = (-len(blob) % (8 if decoder is _b64.b32decode
                                     else 4))
                decoded.append(
                    decoder(blob + "=" * pad).decode("ascii"))
            except Exception:  # noqa: BLE001, S110 - not this dress
                pass
        if any(d in _SECRET_WORDS for d in decoded):
            return True
    if len(words) > 1 and words[0] in ("token", "session", "pin") \
            and words[-1] not in _suffix \
            and not any(w in _SECRET_WORDS for w in words[1:]):
        return False
    if len(words) > 1 and words[-1] in _suffix:
        return True
    return any(w in _SECRET_WORDS for w in words) or any(
        w in joined for w in ("token", "secret", "password",
                              "passwd", "apikey", "privatekey",
                              "credential", "authorization",
                              "session", "cookie", "jwt"))


def _line(v, cap=200) -> str:
    raw = str.__str__(v) if isinstance(v, str) else str(v)
    raw = _redact(raw)
    text = "".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029"
        else " " for ch in raw)
    return " ".join(text.split())[:cap]


#: See execution.reporting._MD_UNDERSCORE_RE: intraword
#: underscores cannot form emphasis; escaping them only
#: mangles registry names (``fvg\\_limit``).
_MD_UNDERSCORE_RE = re.compile(r"(?<![^\W_])_|_(?![^\W_])")


def _md(v) -> str:
    text = (_line(v).replace("\\", "\\\\")
            .replace("|", "\\|").replace("[", "\\[")
            .replace("]", "\\]").replace("`", "'")
            .replace("<", "‹").replace(">", "›")
            .replace("*", "\\*").replace("~", "\\~"))
    text = _MD_UNDERSCORE_RE.sub(r"\\_", text)
    # Spreadsheet-formula label, never a name.
    return "'" + text if text[:1] in ("=", "+", "-", "@") \
        else text


def _book_row(label: str, b: dict, max_trades=None,
              max_hold=None) -> str:
    b = _plain_dict(b)
    trades = _count(b.get("trades"))
    if trades is None:
        # Stats without a measured trade count are fabricated
        # evidence in every column (modes10b).
        return (f"| {_md(label)} | n/a | n/a | n/a | n/a | "
                "n/a | n/a | n/a | n/a |")
    if max_trades is not None and trades > max_trades:
        # More book trades than signals simulated: the row is
        # fabricated, withheld whole (modes6a).
        return (f"| {_md(label)} | n/a | n/a | n/a | n/a | "
                "n/a | n/a | n/a | n/a |")
    if trades == 0:
        # Empty evidence: no win%/PF/return was measured.
        return (f"| {_md(label)} | 0 | n/a | n/a | n/a | "
                "n/a | n/a | n/a | n/a |")
    ret = _num(b, "return_pct")
    ret_negative = ret is not None and ret < 0
    dd = _num(b, "max_dd_pct", 0.0, 100.0)
    win = _num(b, "win_rate", 0.0, 100.0)
    pf = _num(b, "pf", 0.0)
    avg = _num(b, "avg_r")
    if win is not None and ((win == 0 and pf) or win == 100):
        pf = None   # 0% wins cannot profit; 100% PF is not finite
    if win is not None and ((win == 0 and avg is not None
                             and avg > 0)
                            or (win == 100 and avg is not None
                                and avg <= 0)):
        avg = None
    # PF/avg/return signs are one fact in three columns:
    # PF<1 cannot average positive R or return positive, and
    # the mirrors hold.  Contradictory columns read n/a.
    if pf is not None and avg is not None and (
            (pf < 1 and avg > 0.001)
            or (pf > 1 and avg < -0.001)
            or (pf == 1 and abs(avg) > 0.001)
            or (pf == 0 and avg > 0.001)):
        avg = None
        ret = None
    if win is not None and ret is not None and (
            (win == 100 and ret <= 0)
            or (win == 0 and ret > 0)):
        ret = None
    # Cross-column geometry (modes6a): win% of a trade count is
    # a count of wins; PF/avg/return signs agree; a negative
    # return was drawn down through.
    if win is not None and trades:
        wins = win * trades / 100.0
        # Tolerance is the 1-decimal rendering precision only:
        # 50.09% of 100 trades is not a count of wins (modes7a).
        if abs(wins - round(wins)) > trades * 0.0005 + 1e-9:
            win = None
    if pf is not None and ret is not None and (
            (pf > 1 and ret < -0.001) or (pf < 1 and ret > 0.001)
            or (pf == 1 and abs(ret) > 0.001)):
        ret = None
    if avg is not None and ret is not None and (
            (avg > 0.001 and ret < -0.001)
            or (avg < -0.001 and ret > 0.001)):
        ret = None
    if dd == 0 and (ret_negative
                    or (avg is not None and avg < 0)):
        dd = None
    if dd is not None and ret is not None and ret < 0 \
            and dd < -ret - 0.01:
        # Peak-to-trough drawdown is at least the end-to-end
        # loss: -50% return with 1% MaxDD is impossible.
        dd = None
    sharpe = _num(b, "sharpe")
    if sharpe is not None and (
            (sharpe < -0.001 and ((avg is not None and avg > 0.001)
                                  or (ret is not None
                                      and ret > 0.001)))
            or (sharpe > 0.001 and ((avg is not None
                                     and avg < -0.001)
                                    or (ret is not None
                                        and ret < -0.001)))):
        sharpe = None   # Sharpe sign against avg R / return
    hold = _num(b, "avg_hold", 0.0)
    if hold is not None and max_hold is not None \
            and hold > max_hold + 0.05:
        hold = None   # average hold beyond the exit horizon
    if hold is not None and (hold < 1.0 or abs(
            hold * trades - round(hold * trades))
            > max(1e-6, trades * 0.005)):
        # A mean of integer holds >= 1 (feed12b): avg_hold=0 or
        # 1.05 over 10 trades is fabricated geometry.
        hold = None
    return (f"| {_md(label)} | "
            f"{trades if trades is not None else 'n/a'} | "
            f"{_fmt_pct(win)} | "
            f"{_fmt_pf(pf)} | "
            f"{_fmt(ret, '{:+.2f}') + '%' if ret is not None else 'n/a'} | "
            f"{_fmt(dd) + '%' if dd is not None else 'n/a'} | "
            f"{_fmt(sharpe)} | "
            f"{_fmt(avg, '{:+.3f}')} | "
            f"{_fmt(hold, '{:.1f}')} |")


def _strict(obj, _seen=None, _depth=0, _budget=None):
    """Strict-JSON seam: non-finite floats become null, never bare
    NaN/Infinity tokens that blank strict parsers.

    Unknown types and unrenderable ints become null (unknown),
    never a default=str repr dressed as a stat; a non-str key or
    a circular structure is refused loudly — {1: "a", "1": "b"}
    used to stringify-collide and silently drop a value, a set
    crashed dumps, and 10**5000 crashed on the int digit limit."""
    # Stored plain values throughout: a lying subclass's
    # __float__/__abs__/__eq__/__hash__/items/__iter__ must not
    # dress a different value as the stat (modes6a).
    if _budget is None:
        _budget = [100000]
    _budget[0] -= 1
    if _budget[0] < 0:
        return None   # breadth flood: unknown, not a huge export
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, str):
        # Secret assignments inside string values, and lone
        # surrogates strict JSON cannot carry (modes7a).
        text = _redact(str.__str__(obj))
        return text.encode("utf-8", "replace").decode("utf-8")
    if isinstance(obj, float):
        plain = float.__float__(obj)
        return plain if math.isfinite(plain) else None
    if isinstance(obj, int):
        plain = int.__int__(obj)
        return plain if abs(plain) <= 10 ** 15 else None
    if isinstance(obj, (dict, list, tuple)):
        if _depth > 100:
            return None   # absurd nesting: unknown, not a crash
        seen = set() if _seen is None else _seen
        if id(obj) in seen:
            raise ValueError("circular structure is not strict JSON")
        seen.add(id(obj))
        try:
            if isinstance(obj, dict):
                out = {}
                for k, v in dict.copy(obj).items():
                    if not isinstance(k, str):
                        raise ValueError(  # noqa: TRY004 - refusal
                            "non-str JSON key would collide "
                            "or fabricate on stringification")
                    key = _redact(str.__str__(k)).encode(
                        "utf-8", "replace").decode("utf-8")
                    # Judge twins on the ORIGINAL key dress:
                    # redaction decodes tag chars, hiding the
                    # invisible suffix twin (feed13b).
                    _twins = [existing for existing in out
                              if _canon_variants(existing)
                              & (_canon_variants(key)
                                 | _canon_variants(
                                     str.__str__(k)))]
                    # Two secret-named separator twins
                    # (api-key / api key) both null: no honest
                    # value is dropped by keeping both.
                    if key in out or (_twins and not (
                            _secret_key(str.__str__(k)) and all(
                                _secret_key(t) for t in _twins))):
                        raise ValueError(
                            "duplicate JSON key would "
                            "silently drop a value")
                    # Secret-named values are unknown in an
                    # exported results file, never carried.
                    out[key] = None if _secret_key(key) else _strict(
                            v, seen, _depth + 1, _budget)
                return out
            items = list.copy(obj) if isinstance(obj, list) \
                else tuple.__getitem__(obj, slice(None))
            return [_strict(v, seen, _depth + 1, _budget)
                    for v in items]
        finally:
            seen.discard(id(obj))
    return None


def _shadow_num(b, key, lo=None, hi=None):
    """Shadow stat, n/a on an empty shadow book: n=0 measured
    no win rate, however the dict is dressed."""
    if _count(_plain_dict(b).get("n")) == 0:
        return None
    return _num(b, key, lo, hi)


def _parse_stamp(v):
    if not isinstance(v, str):
        return None
    text = str.__str__(v).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    # A naive stamp is absent, never localized by guess
    # (modes10b; the data layer's clock doctrine).  An offset
    # outside the real -12h..+14h band is an evil clock dress
    # naming no civil instant (feed13b).
    if not dt.tzinfo:
        return None
    try:
        offset = dt.utcoffset()
    except Exception:  # noqa: BLE001 - evil tzinfo
        return None
    if offset is None or not (-12 * 3600 <= offset.total_seconds()
                              <= 14 * 3600):
        return None
    return dt


def _window(start, end, years):
    """(start, end, years) rendered only when they agree: a
    future-dated, reversed, unparseable, or years-contradicting
    window is fabricated evidence, withheld as n/a (modes7a)."""
    lo, hi = _parse_stamp(start), _parse_stamp(end)
    if lo is None or hi is None or lo > hi \
            or hi > datetime.now(timezone.utc):
        return "n/a", "n/a", None
    span = (hi - lo).total_seconds() / (365.25 * 86400.0)
    if years is not None and abs(years - span) > max(
            0.02, 0.05 * span + 0.02):
        years = None
    return _line(start, 32), _line(end, 32), years


def _shadow_stats(b):
    """(win, avg, pf) with cross-column honesty: win% is a
    count of wins, PF/avg signs agree, 0%/100% bounds avg."""
    n = _count(_plain_dict(b).get("n"))
    win = _shadow_num(b, "win_rate")
    if win is not None and not 0.0 <= win <= 100.0:
        return None, None, None
    avg = _shadow_num(b, "avg_r")
    pf = _shadow_num(b, "pf", 0.0)
    if win is not None and n:
        wins = win * n / 100.0
        if abs(wins - round(wins)) > n * 0.0005 + 1e-9:
            win = None
    if win is not None and avg is not None and (
            (win == 0 and avg > 0) or (win == 100 and avg <= 0)):
        avg = None
    if pf is not None and avg is not None and (
            (pf < 1 and avg > 0.001) or (pf > 1 and avg < -0.001)
            or (pf == 1 and abs(avg) > 0.001)):
        pf = None
    if win is not None and ((win == 0 and pf) or win == 100):
        pf = None
    return win, avg, pf


def _mode_section(r: ModeRun) -> list[str]:
    # Snapshot every field once: flipping properties must not
    # render one run's counts under another's identity.
    m = r.mode
    m_name = getattr(m, "name", "?")
    m_interval = getattr(m, "interval", "?")
    m_killzone = getattr(m, "killzone_only", None)
    m_exit = getattr(m, "exit_style", "?")
    m_threshold = _num({"v": getattr(m, "threshold", None)}, "v",
                       1.0, 100.0)
    # Present-but-junk mode fields render unknown, never as the
    # configured run (feed12b): exit_style='live_trading', a
    # 9999d interval, threshold 999/0, junk kinds, horizon 0,
    # displacement/cost outside the config vocabulary.
    _iv_m = re.fullmatch(r"([1-9][0-9]{0,3})(m|h|d)",
                         str.__str__(m_interval)) \
        if isinstance(m_interval, str) else None
    interval_txt = _line(m_interval, 32) if _iv_m is not None \
        and int(_iv_m.group(1)) * {"m": 1, "h": 60, "d": 1440}[
            _iv_m.group(2)] <= 31 * 24 * 60 else "unknown"
    exit_txt = _line(m_exit, 64) if (
        str.__str__(m_exit) if isinstance(m_exit, str)
        else m_exit) in ("swing_v2", "nearest_pool") else "unknown"
    bars = _count(getattr(r, "bars", None))
    years = _num({"y": getattr(r, "years", None)}, "y", 0.0)
    raw_start = getattr(r, "start", None)
    raw_end = getattr(r, "end", None)
    start_txt, end_txt, years = _window(raw_start, raw_end, years)
    if bars is not None and isinstance(m_interval, str):
        # Bars/window/interval arithmetic: 1,000,000 5m bars
        # cannot fit in a one-day window — impossible sample
        # size withheld, never rendered as measured (modes9c).
        _iv = re.fullmatch(r"([1-9][0-9]*)(m|h|d)",
                           str.__str__(m_interval))
        _lo = _parse_stamp(raw_start)
        _hi = _parse_stamp(raw_end)
        if _iv is not None and _lo is not None and _hi is not None \
                and _hi >= _lo:
            _step_min = int(_iv.group(1)) * {
                "m": 1, "h": 60, "d": 1440}[_iv.group(2)]
            _max_bars = (_hi - _lo).total_seconds() / 60.0 \
                / _step_min + 2
            if bars > _max_bars:
                bars = None
    peers = _plain_dict(getattr(r, "peers_available", None))
    book = _plain_dict(getattr(r, "book", None))
    book_zero = _plain_dict(getattr(r, "book_zero_cost", None))
    cost_mean_raw = getattr(r, "cost_r_mean", None)
    cost_median_raw = getattr(r, "cost_r_median", None)
    cost_p90_raw = getattr(r, "cost_r_p90", None)
    exit_mix_raw = getattr(r, "exit_mix", None)
    kinds = getattr(m, "allowed_kinds", None)
    if kinds is None:
        kinds_txt = "all"
    elif isinstance(kinds, str):
        kinds_txt = _line(kinds, 64) if str.__str__(kinds) in (
            "continuation", "sweep_reversal") else "unknown"
    elif isinstance(kinds, (set, frozenset, list, tuple)):
        # An empty kind set blocks EVERY kind — it rendered "all",
        # the exact opposite of the filter that ran.
        if isinstance(kinds, list):
            kinds = list.copy(kinds)
        elif isinstance(kinds, tuple):
            kinds = tuple.__getitem__(kinds, slice(None))
        elif isinstance(kinds, frozenset):
            kinds = frozenset.copy(kinds)
        else:
            kinds = set.copy(kinds)
        kinds_txt = ("unknown" if len(kinds) > 64 or any(
                         not isinstance(k, str)
                         or str.__str__(k) not in (
                             "continuation", "sweep_reversal")
                         for k in kinds) else
                     ", ".join(sorted(_line(k, 64) for k in kinds
                                      if isinstance(k, str)))
                     or "none (every kind blocked)")
    else:
        kinds_txt = "unknown"
    cost = _num({"c": getattr(m, "cost_per_oz", None)}, "c", 0.0,
                10_000.0)
    if cost is not None and 0.0 < cost < 1e-9:
        cost = None
    horizon = _count(getattr(m, "horizon", None))
    if horizon is not None and not 1 <= horizon <= 1_000_000:
        horizon = None
    disp = _num({"d": getattr(m, "min_displacement", None)}, "d",
                0.0, 100.0)
    if disp is not None and 0.0 < disp < 1e-9:
        disp = None
    n_scan = _count(getattr(r, "n_scanned", None))
    n_filt = _count(getattr(r, "n_filtered", None))
    n_sim = _count(getattr(r, "n_simulated", None))
    skipped = (n_filt - n_sim if n_filt is not None
               and n_sim is not None and n_filt >= n_sim else None)
    signals_bad = (
        (bars is not None and n_scan is not None
         and n_scan > bars)
        or (n_scan is not None and n_filt is not None
            and n_filt > n_scan)
        or (n_scan is not None and n_sim is not None
            and n_sim > n_scan)
        or (n_filt is not None and n_sim is not None
            and n_sim > n_filt))
    def _n(v):
        return str(v) if v is not None else "n/a"
    # Cross-count honesty (modes6a): shadow is a subset of the
    # simulated outcomes, shadow60 a subset of shadow.  Counts
    # are _count-ed, never rendered raw.
    shadow = _plain_dict(getattr(r, "shadow", None))
    shadow60 = _plain_dict(getattr(r, "shadow60", None))
    shadow_n = _count(shadow.get("n"))
    shadow60_n = _count(shadow60.get("n"))
    shadow60_raw_n = shadow60_n
    if shadow_n is not None and n_sim is not None \
            and shadow_n > n_sim:
        shadow, shadow_n = {}, None
    if shadow60_n is not None and (
            (shadow_n is not None and shadow60_n > shadow_n)
            or (n_sim is not None and shadow60_n > n_sim)):
        shadow60, shadow60_n = {}, None
    peers_txt = ("unknown (too many recorded)" if len(peers) > 32
                 else ", ".join(
                     f"{_line(k, 64)} "
                     f"{'available' if v is True else 'UNAVAILABLE'}"
                     for k, v in sorted(
                         peers.items(), key=lambda kv: str(kv[0])))
                 or "none recorded")
    # The book is a subset of the shadow-at-gate outcomes at
    # whatever gate the mode actually ran (modes9c).
    book_max = n_sim
    if shadow60_raw_n is not None:
        book_max = min(x for x in (n_sim, shadow60_raw_n)
                       if x is not None)
    _real_trades = _count(book.get("trades"))
    _zero_trades = _count(book_zero.get("trades"))
    if _real_trades is not None and _zero_trades is not None \
            and _zero_trades < _real_trades:
        # Same signals at zero cost cannot book fewer trades
        # than at real cost (modes10b).
        book_zero = {}
    shadow_win, shadow_avg, shadow_pf = _shadow_stats(shadow)
    _s60_win, shadow60_avg, _s60_pf = _shadow_stats(shadow60)
    lines = [
        f"## Mode: {_line(m_name, 64)} ({interval_txt})",
        "",
        f"**Data:** GC=F {interval_txt}, "
        f"{f'{bars:,}' if bars is not None else 'n/a'} bars, "
        f"{start_txt} → {end_txt} "
        f"({_fmt(years, '{:.3f}')} years). RS peers at the same "
        f"interval: {peers_txt}.",
        "",
        f"Filters: killzone_only="
        f"{m_killzone if isinstance(m_killzone, bool) else 'unknown'}, "
        f"allowed_kinds={kinds_txt}, "
        f"min_displacement={_fmt(disp)}, "
        f"exit={exit_txt}, "
        f"horizon={_n(horizon)} bars, "
        f"cost=${_fmt(cost)}/oz.",
        "",
        ("Signals: counts inconsistent (filtered/simulated "
         "exceed scanned) — withheld, never rendered as "
         "measured." if signals_bad else
         f"Signals: {_n(n_scan)} scanned → {_n(n_filt)} after mode "
         f"filters → {_n(n_sim)} simulated "
         f"({_n(skipped)} skipped by the simulator)."),
        "",
        f"| Book @ ≥{_fmt_gate(m_threshold)} | Trades | Win% | PF | "
        "Return | MaxDD | Sharpe | "
        "Avg R | Avg hold (bars) |",
        "|---|---|---|---|---|---|---|---|---|",
        _book_row(f"real cost (${_fmt(cost)}/oz)", book,
                  max_trades=book_max,
                  max_hold=horizon),
        _book_row("zero cost (signal quality only)",
                  book_zero, max_trades=n_sim, max_hold=horizon),
        "",
        f"Shadow (all simulated signals, standalone): n="
        f"{_n(shadow_n)}, "
        f"win {_fmt_pct(shadow_win)}%, "
        f"avg R {_fmt(shadow_avg, '{:+.3f}')}, "
        f"PF {_fmt_pf(shadow_pf)}. "
        f"Shadow @≥{_fmt_gate(m_threshold)}: "
        f"n={_n(shadow60_n)}, "
        f"avg R {_fmt(shadow60_avg, '{:+.3f}')}.",
    ]
    cost_mean = _num({"v": cost_mean_raw}, "v", 0.0)
    if not n_sim:
        cost_mean = None   # nothing simulated, no cost measured
    if cost_mean is not None:
        _median = _num({"v": cost_median_raw}, "v", 0.0)
        _p90 = _num({"v": cost_p90_raw}, "v", 0.0)
        if _median is not None and _p90 is not None \
                and _median > _p90:
            _median = _p90 = None   # impossible quantiles
        if (_median is not None and cost_mean < 0.4 * _median) or \
                (_p90 is not None and cost_mean < 0.05 * _p90):
            # Non-negative costs: the mean cannot sit far below
            # its own median/p90.
            _median = _p90 = None
        lines += [
            "",
            f"**Cost in R** (per simulated trade, cost / risk at the "
            f"buffered stop): mean {_fmt(cost_mean, '{:.3f}')}R, median "
            f"{_fmt(_median, '{:.3f}')}R, "
            f"p90 {_fmt(_p90, '{:.3f}')}R. "
            f"For scale, $0.45/oz costs 0.022R on the swing "
            f"mode's H1 stops (VALIDATION.md).",
        ]
        mix = _plain_dict(exit_mix_raw)
        if not _count(book.get("trades")) or len(mix) > 16:
            mix = {}   # no book trades, no exit mix measured
        if any(not isinstance(k, str)
               or str.__str__(k) not in ("target", "stop",
                                         "timeout", "trail")
               for k in mix):
            # A junk exit reason is not a measured mix (feed12b).
            lines.append("Book exit mix: unknown (exit reason "
                         "outside the simulator vocabulary).")
            mix = {}
        parts, shares = [], []
        for k in sorted(mix, key=str):
            v = _num({"v": mix[k]}, "v", 0.0, 100.0)
            shares.append(v)
            parts.append(f"{_line(k, 64)} {_fmt_pct(v)}%")
        if parts and all(v is not None for v in shares) \
                and abs(sum(shares) - 100.0) > 1.0:
            lines.append(
                "Book exit mix: unknown (shares do not "
                "sum to 100%).")
        elif parts:
            lines.append("Book exit mix: " + ", ".join(parts) + ".")
    lines.append("")
    return lines


def _cap_render(table):
    """Cap strictly below the golden threshold, else n/a: a cap
    of 99 against a 60 gate mutes nothing while the prose
    claims a cap (modes6a)."""
    cap = _num({"v": getattr(table, "cap", None)}, "v", 0.0)
    thr = _num({"v": getattr(table, "golden_threshold", None)},
               "v", 0.0)
    thr = thr if thr is not None and thr >= 0.001 else 60.0
    return cap if cap is not None and 1e-9 <= cap < thr else None


def _muted_entries(raw):
    """Muted pairs from set/list/tuple/dict/generator dress:
    container shape must not drop measured dissent (feed13b).
    Bounded consumption; junk shapes are absent."""
    if isinstance(raw, dict):
        return list(dict.copy(raw).keys())[:1000]
    if isinstance(raw, (set, frozenset)):
        return list(set.copy(raw) if isinstance(raw, set)
                    else frozenset.copy(raw))[:1000]
    if isinstance(raw, list):
        return list.copy(raw)[:1000]
    if isinstance(raw, tuple):
        return list(tuple.__getitem__(raw, slice(None)))[:1000]
    entries = []
    try:
        for entry in raw:
            entries.append(entry)
            if len(entries) > 1000:
                break
    except TypeError:
        return []
    return entries[:1000]


def _routing_section(st: RoutingStudy) -> list[str]:
    # Snapshot once: flipping table/count properties must not
    # mix one study's cap with another's muted set or counts.
    table = getattr(st, "table", None)
    n_off_raw = getattr(st, "n_signals_off", None)
    n_on_raw = getattr(st, "n_signals_on", None)
    n_off = _count(n_off_raw)
    n_on = _count(n_on_raw)
    start_txt, end_txt, _yrs = _window(
        getattr(st, "start", None), getattr(st, "end", None),
        _num({"y": getattr(st, "years", None)}, "y", 0.0))
    off60 = _plain_dict(getattr(st, "off_book60", None))
    on60 = _plain_dict(getattr(st, "on_book60", None))
    off50 = _plain_dict(getattr(st, "off_book50", None))
    on50 = _plain_dict(getattr(st, "on_book50", None))
    off_shadow60 = _plain_dict(getattr(st, "off_shadow60", None))
    on_shadow60 = _plain_dict(getattr(st, "on_shadow60", None))
    # The sample floor is doctrine (feed12b): a duck table
    # claiming min_n=1 rendered "n >= 1" as the muting rule and
    # labelled under-sampled cells MUTED.
    _min_n_floor = _count(getattr(table, "min_n", None)) \
        if table else None
    min_n_render = max(30, _min_n_floor) \
        if _min_n_floor is not None else 30
    lines = [
        "## Phase→playbook routing (swing mode)",
        "",
        f"Matrix measured from the routing-OFF shadow book "
        f"({_n(n_off_raw)} simulated "
        f"signals, GC=F H1, "
        f"{start_txt} → {end_txt}). Playbooks: "
        f"**sweep_reversal** "
        f"(detector kind), **breakout** (continuation riding a fresh "
        f"BOS, age ≤ 5), **trend_continuation** (any other "
        f"continuation). Muting rule: avg R < 0 AND n ≥ "
        f"{min_n_render} "
        f"→ the playbook is capped at "
        f"{_fmt_gate(_cap_render(table)) if table else '59'} "
        f"in that phase.",
        "",
        "| Phase | " + " | ".join(
            f"{pb} n / win% / avg R" for pb in PLAYBOOKS) + " |",
        "|---|" + "---|" * len(PLAYBOOKS),
    ]
    cells = _plain_dict(getattr(st, "cells", None))
    muted_raw = _muted_entries(
        getattr(table, "muted", None) if table else None)
    muted_set = frozenset(
        (_fold_phase(k[0]), _fold_playbook(k[1]))
        for k in muted_raw
        if isinstance(k, (tuple, list)) and len(k) == 2
        and isinstance(k[0], str) and isinstance(k[1], str))
    min_n = min_n_render
    # Plain-key cell map: a lying-hash duplicate plain key is
    # ambiguous evidence, withheld whole (modes9c).
    plain_cells: dict = {}
    cells_ambiguous = False
    for k, v in cells.items():
        if not isinstance(k, tuple) or len(k) != 2 \
                or not isinstance(k[0], str) \
                or not isinstance(k[1], str):
            continue
        # Respelled cell keys fold like muted entries (feed12b):
        # ("Trend", "Breakouts") was exported by the payload
        # while the section rendered the cell unknown.
        plain_key = (_fold_phase(k[0]), _fold_playbook(k[1]))
        if plain_key in plain_cells:
            cells_ambiguous = True
            continue
        plain_cells[plain_key] = v
    # Cell counts sum to at most the OFF shadow book; more is
    # fabricated sample (modes6a).
    cell_total = sum(
        n for n in (_count(getattr(c, "n", None))
                    for c in plain_cells.values()) if n is not None)
    cells_bad = cells_ambiguous or (
        n_off is not None and cell_total > n_off)
    for ph in PHASE_GROUPS:
        row = [f"| {_md(ph)}"]
        for pb in PLAYBOOKS:
            c = plain_cells.get((ph, pb)) if not cells_bad else None
            n = _count(getattr(c, "n", None)) if c is not None else None
            if c is None:
                row.append("— (n unknown)")
            elif n == 0:
                row.append("— (n=0)")
            elif n is None:
                row.append("— (n unknown)")
            else:
                avg_raw = getattr(c, "avg_r", None)
                avg_r = _num({"v": avg_raw}, "v")
                win_r = _num({"v": getattr(c, "win_rate", None)},
                             "v")
                total_r = _num({"v": getattr(c, "total_r", None)},
                               "v")
                consistent = avg_r is not None and \
                    _cell_consistent(n, win_r, avg_r, total_r)
                if avg_r is not None and not consistent:
                    # Contradictory aggregates are corrupt
                    # evidence, never a rendered cell or MUTED.
                    win_r = avg_r = None
                # MUTED only where the measured rule holds: a
                # winning or under-sampled cell labelled MUTED
                # fabricates a routing decision (modes6a).  An
                # absent avg_r leaves the table's word standing.
                muted = (ph, pb) in muted_set \
                    and (avg_raw is None
                         or (consistent and avg_r < 0)) \
                    and not (min_n is not None and n < min_n)
                row.append(
                    f"{n} / {_fmt_pct(win_r)} / "
                    f"{_fmt(avg_r, '{:+.3f}')}"
                    + (" **MUTED**" if muted else ""))
        lines.append(" | ".join(row) + " |")
    for _book60, _book50_name in ((off60, "off50"),
                                  (on60, "on50")):
        _t60 = _count(_book60.get("trades"))
        _book50 = off50 if _book50_name == "off50" else on50
        _t50 = _count(_book50.get("trades"))
        if _t60 is not None and _t50 is not None and _t50 < _t60:
            # The @50 book is a superset of @60 (modes10b).
            if _book50_name == "off50":
                off50 = {}
            else:
                on50 = {}
    off60_max = min((x for x in (n_off, _count(
        off_shadow60.get("n"))) if x is not None), default=None)
    on60_max = min((x for x in (n_on, _count(
        on_shadow60.get("n"))) if x is not None), default=None)
    counts_note = ("(routing caps scores; it does not change "
                   "the emitted set)." if n_off is not None
                   and n_off == n_on else
                   "(counts inconsistent with a caps-only "
                   "routing change — withheld as evidence).")
    lines += [
        "",
        f"Signals emitted: OFF {_n(n_off_raw)} simulated, ON "
        f"{_n(n_on_raw)} simulated {counts_note}",
        "",
        "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | "
        "Avg R | Avg hold |",
        "|---|---|---|---|---|---|---|---|---|",
        _book_row("Routing OFF @ ≥60", off60, max_trades=off60_max,
                  max_hold=72),
        _book_row("Routing ON @ ≥60", on60, max_trades=on60_max,
                  max_hold=72),
        _book_row("Routing OFF @ ≥50", off50, max_trades=n_off,
                  max_hold=72),
        _book_row("Routing ON @ ≥50", on50, max_trades=n_on,
                  max_hold=72),
        "",
        f"Shadow @≥60 avg R: OFF "
        f"{_fmt(_shadow_stats(off_shadow60)[1], '{:+.3f}')} "
        f"(n={_n(off_shadow60.get('n'))}) → ON "
        f"{_fmt(_shadow_stats(on_shadow60)[1], '{:+.3f}')} "
        f"(n={_n(on_shadow60.get('n'))}) "
        f"— the ON shadow grade mechanically excludes the muted "
        f"cells from the ≥60 region, so it is not independent "
        f"evidence; the book comparison is the test.",
        "",
    ]
    return lines


def build_modes_report(swing: ModeRun, scalp: ModeRun, fast: ModeRun,
                       routing: RoutingStudy) -> str:
    # One run aliased into three slots (or one mode identity in
    # two slots) dresses a single read as three independent
    # modes: refused, never rendered (modes9c).
    runs = (swing, scalp, fast)
    if len({id(r) for r in runs}) != len(runs):
        raise ValueError("mode runs must be independent objects")
    identities = []
    for r in runs:
        mode = getattr(r, "mode", None)
        name = getattr(mode, "name", None)
        interval = getattr(mode, "interval", None)
        identities.append((
            str.__str__(name) if isinstance(name, str) else None,
            str.__str__(interval)
            if isinstance(interval, str) else None))
    if len(set(identities)) != len(identities) \
            or any(name is None or interval is None
                   for name, interval in identities):
        raise ValueError("mode runs must carry distinct "
                         "mode identities")
    if any(not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name)
           or _authority_name(name)
           or not re.fullmatch(r"[1-9][0-9]{0,3}(?:m|h|d)",
                               interval)
           for name, interval in identities):
        # An authority-dressed identity (live_trading / shadow /
        # demo) rendered as a mode section claims a tier the
        # backtest never ran in (feed11b).
        raise ValueError("mode runs must not claim an authority "
                         "mode identity")
    lines = [
        "# GoldenSwing — Modes + Phase Routing (Phase 5)",
        "",
        "**Method:** one market read (MarketReader + FeatureEngine), "
        "one detector (Phase-2 flags + Combo A {relstr, volume, "
        "phases}), three execution modes differing only in timeframe, "
        "entry filters, exit style and horizon.  Costs are NOT "
        "rescaled per mode: $0.45/oz round trip everywhere, so the "
        "cost-as-R at scalp timeframes is measured, not assumed.  "
        "Every mode run is independent (own data, own reader pass, "
        "own detector).",
        "",
        "**Reproduction anchors:** swing book @ ≥60 must equal "
        "VALIDATION.md combo A (+25.62% / PF 1.22 / 199 trades); the "
        "routing-OFF book is the same run by construction and must "
        "match it too.",
        "",
    ]
    lines += _mode_section(swing)
    lines += _routing_section(routing)
    lines += _mode_section(scalp)
    lines += _mode_section(fast)
    lines += [
        "## Verdicts",
        "",
        "VERDICTS_PLACEHOLDER",
        "",
        "## Caveats",
        "",
        "- The routing matrix is computed from the SAME window it "
        "routes on: the ON/OFF comparison tests the routing "
        "mechanism in-sample, it is not out-of-sample proof.  A "
        "walk-forward split (derive the table on window A, route on "
        "window B) is the honest next test and has NOT been run.",
        "- Scalp samples are ~60 days (yfinance intraday cap) against "
        "the swing mode's 2 years, inside the same bullish gold "
        "regime.  Scalp verdicts are weaker claims and are labelled "
        "as such.",
        "- Bar-count parameters of the shared reader/features rescale "
        "with the timeframe (48-bar AMD base = 48h on H1, 12h on "
        "M15, 4h on M5).  That is what 'same read, faster clock' "
        "means here; per-timeframe reparametrisation was NOT done "
        "and would be a different experiment.",
        "- The MTF feature family's HTF mapping assumes hourly bars "
        "(it keys HTF states to bar start + 1h).  MTF is computed but "
        "NOT scored in any mode (not in Combo A); on sub-hourly "
        "frames its values can be up to one bar early and must not "
        "be enabled there before that mapping is fixed.",
        "- GC=F 5m/15m volume is real futures volume; yfinance "
        "intraday bars can contain partial/odd-lot prints the live "
        "feed would differ on.  No slippage beyond the flat cost.",
        "",
    ]
    return "\n".join(lines)


def _write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, never through a symlink.

    The predictable ``<name>.tmp`` temp was a write-through: a planted
    symlink there redirected the report into its target.  Unique
    O_EXCL temp (mkstemp) in the parent, refuse a symlinked parent
    or result, re-check both before the replace."""
    if not isinstance(text, str):
        raise TypeError(f"report text must be str, got {type(text)}")
    path = Path(path)
    parent = path.parent
    if path.is_dir():
        raise ValueError(f"refusing to replace a directory: {path}")
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(f"refusing to write through symlink: {path}")
    parent.mkdir(parents=True, exist_ok=True)
    if any(p.is_symlink() for p in absolute.parents) \
            or path.is_symlink() \
            or (path.exists() and not path.is_file()):
        raise ValueError(f"refusing to write through symlink: {path}")
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=path.name + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if any(p.is_symlink() for p in absolute.parents) \
                or path.is_symlink():
            raise ValueError(
                f"refusing to write through symlink: {path}")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _run_to_json(r: ModeRun) -> dict:
    mode = r.mode
    name = getattr(mode, "name", None)
    interval = getattr(mode, "interval", None)
    return {
        "mode": str.__str__(name) if isinstance(name, str) else None,
        "interval": str.__str__(interval)
        if isinstance(interval, str) else None,
        "bars": r.bars, "start": r.start, "end": r.end,
        "years": r.years,
        "peers_available": _plain_dict(r.peers_available),
        "n_scanned": r.n_scanned, "n_filtered": r.n_filtered,
        "n_simulated": r.n_simulated, "book": _plain_dict(r.book),
        "book_zero_cost": _plain_dict(r.book_zero_cost),
        "shadow": _plain_dict(r.shadow),
        "shadow60": _plain_dict(r.shadow60),
        "cost_r_mean": r.cost_r_mean,
        "cost_r_median": r.cost_r_median, "cost_r_p90": r.cost_r_p90,
        "exit_mix": _plain_dict(r.exit_mix),
    }


def _routing_payload(routing: RoutingStudy) -> dict:
    """Cells/muted exported only in exact phase/playbook
    vocabulary: a 2-char string key unpacked into a fabricated
    cell, and 'trend|breakout'+'x' collided with
    'trend'+'breakout|x' by insertion order (modes7a)."""
    cells = {}
    for key, c in _plain_dict(getattr(routing, "cells", None)).items():
        if not isinstance(key, tuple) or len(key) != 2:
            continue
        ph = _fold_phase(key[0]) if isinstance(key[0], str) else None
        pb = _fold_playbook(key[1]) \
            if isinstance(key[1], str) else None
        if ph not in PHASE_GROUPS or pb not in PLAYBOOKS:
            continue
        name = f"{ph}|{pb}"
        if name in cells:
            cells[name] = None   # duplicate plain key: ambiguous
            continue
        cells[name] = {
            "n": getattr(c, "n", None),
            "win_rate": getattr(c, "win_rate", None),
            "avg_r": getattr(c, "avg_r", None),
            "total_r": getattr(c, "total_r", None)}
    table = getattr(routing, "table", None)
    muted_raw = _muted_entries(
        getattr(table, "muted", None) if table else None)
    muted = sorted({
        f"{_fold_phase(k[0])}|{_fold_playbook(k[1])}"
        for k in muted_raw
        if isinstance(k, (tuple, list)) and len(k) == 2
        and isinstance(k[0], str) and isinstance(k[1], str)
        and _fold_phase(k[0]) in PHASE_GROUPS
        and _fold_playbook(k[1]) in PLAYBOOKS})
    return {
        "cells": cells, "muted": muted,
        "off_book60": _plain_dict(routing.off_book60),
        "on_book60": _plain_dict(routing.on_book60),
        "off_book50": _plain_dict(routing.off_book50),
        "on_book50": _plain_dict(routing.on_book50),
        "off_shadow60": _plain_dict(routing.off_shadow60),
        "on_shadow60": _plain_dict(routing.on_shadow60),
    }


class _RedactedParser(argparse.ArgumentParser):
    """Argv errors never echo a secret dress (feed12b):
    --token=<v>, --refresh-data=<v> and bare positional values
    were printed verbatim to stderr by argparse."""

    _argv: list = []  # noqa: RUF012 - per-parse snapshot

    def parse_args(self, args=None, namespace=None):
        self._argv = list(sys.argv[1:] if args is None else args)
        return super().parse_args(args, namespace)

    def error(self, message):
        for token in self._argv:
            if token in ("--refresh-data", "-h", "--help"):
                continue
            if len(token) >= 4:
                message = message.replace(token, "<redacted>")
            if "=" in token:
                message = message.replace(
                    token.split("=", 1)[1], "<redacted>")
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {_redact(message)}\n")


def main5(argv: list[str] | None = None) -> None:
    # allow_abbrev=False: `--refresh` must not dispatch the
    # data-refresh run the operator did not type in full.
    ap = _RedactedParser(
        description="GoldenSwing Phase-5 modes",
        allow_abbrev=False)
    ap.add_argument("--refresh-data", action="store_true")
    args = ap.parse_args(argv)

    swing = run_mode(SWING, refresh=args.refresh_data)
    routing = run_swing_routing(refresh=args.refresh_data)
    scalp = run_mode(SCALP, refresh=args.refresh_data)
    fast = run_mode(FAST_SCALP, refresh=args.refresh_data)

    payload = {
        "swing": _run_to_json(swing),
        "scalp": _run_to_json(scalp),
        "fast_scalp": _run_to_json(fast),
        "routing": _routing_payload(routing),
    }
    # Build and serialize EVERYTHING before writing anything: the
    # results JSON used to land first, so a report-build failure
    # left fresh numbers beside a stale MODES.md, reading as a
    # completed run.  No default=str — a junk stat is null via
    # _strict, never a repr dressed as a number.
    report = build_modes_report(swing, scalp, fast, routing)
    results_text = json.dumps(_strict(payload), indent=2,
                              allow_nan=False)
    results = REPO_ROOT / "data" / "modes_results.json"
    _write_atomic(results, results_text)
    out = REPO_ROOT / "MODES.md"
    _write_atomic(out, report)
    print(report)
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main5()
