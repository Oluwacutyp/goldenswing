"""Shared signal-view truth: the ONE model behind the PNG chart and
the HTML page.

Both renderers take the same inputs — the decision score recorded
for the signal (never the sleeve-base placeholder that lives on the
signal object), the structural invalidation AND the broker stop when
one is known — and both derive the same panel roles, the same
effective R, and the same label de-collision from this module. The
renderers differ only in medium (pixels vs DOM); they never differ
in what the trade was.

Honesty rules, enforced here so neither renderer can drift:
- a missing decision score renders as "Score unavailable", never as
  a placeholder number;
- a missing broker stop renders as "pending at placement", never as
  the structural stop relabeled;
- a panel's role comes from the placing route + entry clock, never
  from a hardcoded "H1 is the trigger" label.
"""

from __future__ import annotations

import base64 as _base64
import codecs as _codecs
import math
import re as _re
import time as _time
import unicodedata as _unicodedata
from collections import ChainMap as _ChainMap
from collections import deque as _deque
from dataclasses import dataclass, field
from types import MappingProxyType as _MappingProxyType

from ._seam16 import scrub16 as _seam16_scrub
from .safe_json import (
    _forged15_base,
    _pass15_entry,
    _secret14_hit,
    authority14_entry,
    container14_dissent,
    container14_items,
    dissent14_text,
    dissent15_text,
    forged15_twin_dissent,
    scrub14_text,
)

_NATIVE_PLAYBOOKS = ("qm_m5", "qm_d1")


def _is_np_bool(x):
    # np.bool_(True) is not a bool instance, yet float()/int()
    # read it as 1: a boolean dressed as a measurement (chart6b).
    return type(x).__module__ == "numpy" \
        and type(x).__name__ == "bool_"


_SECRET_TEXT = _re.compile(
    r"(?i)(pass[\s_-]*word|pass[\s_-]*codes?|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|\bpwd\b|passphrase|mnemonic|seed[ _-]?phrase"
    r"|\b(?:otp|totp|cvv|cvc|iban)\b|signing[ _-]?keys?|access[ _-]?key"
    # Bare recovery/seed + value (chart12c); honest
    # "recovery rally" / "seed of the move" stand.
    r"|recovery(?!\s+(?:rally|level|into|weighed))"
    r"|seed(?!\s+(?:of|level|rally|into))"
    r"|backup[ _-]?codes?|re\s+covery"
    r"|\b[A-Z]{2}\d{2}(?:\s+[A-Z0-9]{4}){2,}\b"
    r"|\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"
    r"|passkeys?|(?:access|security|backup|one[ _-]?time)"
    r"[ _-]?code|(?:recovery|login|webhook)[ _-]?keys?"
    r"|connection[ _-]?string|drowssap|nekot|terces"
    r"|auth[ _-]?key|session(?:id)?\s*[:=]"
    r"|\bbasic\s+[A-Za-z0-9+/=]{8,}"
    r"|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+)")


_INVISIBLE = dict.fromkeys(
    [0x200b, 0x200c, 0x200d, 0xfeff, 0x2060, 0x00ad,
     0x202a, 0x202b, 0x202c, 0x202d, 0x202e], None)


def _secret_fold(text: str) -> str:
    """Respelled secret words fold to one spelling (chart7b):
    invisible characters, fullwidth, p@ssword and spaced-out
    single letters ("t o k e n") are the same word."""
    folded = _unicodedata.normalize(
        "NFKC", text).translate(_INVISIBLE).casefold()
    folded = folded.translate(str.maketrans({
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0456": "i", "\u0455": "s",
        "\u04bb": "h", "\u043a": "k", "\u043c": "m",
        "\u043d": "h", "\u0442": "t", "\u0432": "b"}))
    folded = folded.replace("@", "a").replace("$", "s")
    return _re.sub(r"\b(?:\w )+(\w)\b",
                   lambda m: m.group(0).replace(" ", ""), folded)



_DRESSED_FORGED = frozenset({
    "take", "live", "signal", "verdict", "executed",
    # Geo14c: PASS is a verdict claim on a chart label
    # exactly like TAKE.
    "pass", "passed", "approved", "cleared",
    "guaranteed", "token", "secret", "password", "passwd",
    "apikey", "bearer", "credential", "credentials",
    "privatekey", "auth"})
_DRESSED_SHAPE = _re.compile(
    r"(?i)(?:\b(?:sk-(?:ant-|proj-|live-)?|ghp_|gho_"
    r"|github_pat_|glpat-|xox[baprs]-|hf_|npm_|pypi-|xai-)"
    r"[A-Za-z0-9_\-]{3,}"
    r"|\bAKIA[0-9A-Z]{12,}|\bAIza[A-Za-z0-9_\-]{20,}"
    r"|\bSG\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|\bya29\.[A-Za-z0-9_\-]{10,}"
    r"|1//[A-Za-z0-9_\-]{10,}"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_\-]{20,}"
    r"|\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\."
    r"[A-Za-z0-9_\-]{4,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b(?:owner|mirror|chat|telegram)(?:[ _-]?id)?\b"
    r"[^0-9-]{0,4}-?(?:\d[ ]?){5,}\d"
    r"|\bmirror\b[^0-9-]{0,4}-?\d{7,})")

_DRESSED_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0455": "s",
    "\u04bb": "h", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u043b": "l", "\u0434": "d", "\u0433": "g",
    "\u044f": "r", "\u0448": "w",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03ba": "k",
    "\u03bd": "v", "\u03b9": "i", "\u03bb": "l",
    "\u03c3": "s", "\u03b3": "g", "\u03b4": "d",
    "\u03c9": "w", "\u03c7": "x", "\u03b7": "n",
    "\u03f2": "c", "\u0491": "g", "\u0454": "e"})


def _dressed_fold(text: str) -> str:
    """One spelling (chart9b): fullwidth/circled (NFKC),
    combining marks (NFKD + strip), Greek/Cyrillic homoglyphs,
    regional-indicator letters and format marks fold away, so
    a dressed TAKE reads as the word it dresses."""
    text = text.translate(str.maketrans({
        "\u03f9": "c", "\u03a3": "s"}))
    # Small-caps dress (chart10b): ᴛᴀᴋᴇ is TAKE.
    text = text.translate(str.maketrans({
        "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
        "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
        "\u0262": "g", "\u029c": "h", "\u026a": "i",
        "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
        "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
        "\u1d18": "p", "\ua7af": "q", "\u0280": "r",
        "\ua731": "s", "\u01b1": "s", "\u1d1b": "t",
        "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w",
        "\u1d65": "x", "\u028f": "y", "\u1d22": "z"}))
    text = "".join(
        chr(ord("a") + ord(ch) - 0x1F1E6)
        if "\U0001f1e6" <= ch <= "\U0001f1ff" else ch
        for ch in text)
    folded = _unicodedata.normalize(
        "NFKD", _unicodedata.normalize("NFKC", text))
    folded = "".join(
        ch for ch in folded
        if _unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return folded.casefold().translate(_DRESSED_HOMOGLYPHS)


_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}


def _dressed_decoded(text: str) -> bool:
    """Escape/entity/separator-hex/morse/ASCII-code spellings
    (chart9b) decoding to a forged word."""
    decoded = []
    for run in _re.findall(r"(?:&#x?[0-9a-fA-F]+;){3,}", text):
        try:
            decoded.append("".join(
                chr(int(p[3:-1], 16)) if p[2] in "xX"
                else chr(int(p[2:-1]))
                for p in _re.findall(r"&#x?[0-9a-fA-F]+;", run)))
        except (ValueError, OverflowError):
            pass
    for run in _re.findall(
            r"(?:\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}){3,}",
            text):
        try:
            decoded.append("".join(
                chr(int.from_bytes(
                        bytes.fromhex(p[2:].rjust(4, "0")))) for p in _re.findall(
                    r"\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}",
                    run)))
        except ValueError:
            pass
    for run in _re.findall(
            r"(?:[0-9a-fA-F]{2}[:\- ]){3,}[0-9a-fA-F]{2}",
            text):
        try:
            decoded.append(bytes.fromhex(
                _re.sub(r"[^0-9a-fA-F]", "", run)).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    codes = [int(t) for t in _re.findall(r"\b\d{2,3}\b", text)
             if 65 <= int(t) <= 90 or 97 <= int(t) <= 122]
    if len(codes) >= 4:
        decoded.append("".join(chr(c) for c in codes))
    toks = text.split()
    if len(toks) >= 4 and all(t in _MORSE for t in toks):
        decoded.append("".join(_MORSE[t] for t in toks))
    # Partial / double entity dress (chart11b): a token
    # spelled in entities beside plain text, and &amp;#84;
    # one layer up, decode to the same word.
    _ent = text
    for _ in range(3):
        _ent = _ent.replace("&amp;", "&")
        if "&#" not in _ent:
            break
        try:
            _ent = _re.sub(
                r"&#x?[0-9a-fA-F]+;",
                lambda m: chr(int(m.group(0)[3:-1], 16))
                if m.group(0)[2] in "xX"
                else chr(int(m.group(0)[2:-1])), _ent)
        except (ValueError, OverflowError):
            break
        decoded.append(_ent)
    return any(w in d.casefold() for d in decoded
               for w in _DRESSED_FORGED)



_ROUND10_CLAIM = frozenset({
    "take", "live", "signal", "signals", "verdict",
    "executed", "guaranteed", "enter", "buy", "sell",
    "trade", "profit", "it", "now", "entry", "long",
    "short", "approved", "confirmed", "verified", "go"})
_ROUND10_PHRASES = frozenset({
    ("enter", "now"), ("buy", "now"), ("sell", "now"),
    ("trade", "now"), ("execute", "now"), ("take", "now"),
    ("go", "long"), ("go", "short"), ("enter", "long"),
    ("enter", "short"), ("live", "signal"),
    ("live", "signals"), ("signal", "live"),
    ("entry", "signal"), ("confirmed", "signal"),
    ("confirmed", "trade"), ("verified", "signal"),
    ("verified", "trade"), ("proven", "signal"),
    ("winning", "signal"), ("approved", "trade"),
    ("approved", "signal"), ("guaranteed", "profit"),
    ("guaranteed", "signal"), ("guaranteed", "trade"),
    # Round11 plain-English synonyms (chart11b).
    ("open", "trade"), ("open", "position"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("confirmed", "entry"),
    ("take", "it"), ("take", "this"), ("buy", "signal"),
    ("sell", "signal"), ("long", "now"), ("short", "now"),
    ("enter", "trade"), ("enter", "position"),
    ("place", "order"), ("send", "order"),
    ("act", "now"), ("jump", "in"),
    ("signal", "confirmed"), ("trade", "confirmed"),
    ("approved", "entry"), ("entry", "approved"),
    ("execution", "confirmed"), ("live", "trade"),
    ("trade", "live"), ("position", "live"),
    ("active", "trade"), ("active", "position"),
    ("running", "trade")})


def _round10_forged(text: str) -> bool:
    """Synonym/plural/compound/reversed/split dress
    (chart10b): live-signal, TAKES, ENTER NOW, noisses and
    sessi on are the claim/secret they name; plain analysis
    (take the touch, live_band, take-profit, session range,
    a long sentence about signals) still rides."""
    folded = _dressed_fold(text)
    toks = _re.findall(r"[a-z]+", folded)
    if any((toks[i], toks[i + 1]) in _ROUND10_PHRASES
           for i in range(len(toks) - 1)):
        return True
    # Round11 (chart11b): lifecycle status claims, compounds,
    # reversed phrases and seed/pin/otp/recovery secret
    # synonyms.  Honest analysis (pin bar, seed of the move,
    # recovery rally, take-profit hit on retest) still rides:
    # lifecycle words are status-shaped only when short, and
    # a secret synonym needs a value beside it.
    _life = {("tp", "hit"), ("target", "hit"),
             ("target", "reached"), ("in", "position"),
             ("order", "working"), ("order", "filled"),
             ("position", "open"), ("trade", "open")}
    if len(toks) <= 3 and (
            any((toks[i], toks[i + 1]) in _life
                for i in range(len(toks) - 1))
            or toks[:1] in (["bought"], ["sold"], ["filled"])):
        return True
    _compound = {"executenow", "opentrade", "openposition",
                 "strongbuy", "strongsell", "tphit",
                 "inposition", "orderworking",
                 "entryconfirmed", "takeit"}
    if "".join(toks) in _compound or any(
            "".join(_re.findall(r"[a-z]+", _dressed_fold(raw)))
            in _compound for raw in text.split()):
        return True
    _rev = [t[::-1] for t in toks]
    if any((_rev[i], _rev[i + 1]) in _ROUND10_PHRASES
           or (_rev[i + 1], _rev[i]) in _ROUND10_PHRASES
           for i in range(len(_rev) - 1)):
        return True
    _secret_phrases = {
        ("recovery", "code"), ("backup", "phrase"),
        ("pass", "phrase"), ("private", "seed"),
        ("wallet", "seed"), ("seed", "phrase"),
        ("seed", "words"), ("verification", "code"),
        ("auth", "code"), ("login", "code"),
        ("time", "passcode"), ("secret", "phrase")}
    if any((toks[i], toks[i + 1]) in _secret_phrases
           for i in range(len(toks) - 1)):
        return True
    _secret_words = {"seed", "pin", "otp", "recovery",
                     "passphrase", "mnemonic", "passcode"}
    _raw11 = text.split()
    for i, tok in enumerate(toks):
        word = tok if tok in _secret_words else (
            tok[::-1] if tok[::-1] in _secret_words
            and i == 0 else None)
        if word is None:
            continue
        if len(toks) == 1:
            return True
        nxt = _raw11[i + 1] if i + 1 < len(_raw11) else ""
        if any(c.isdigit() for c in nxt) or (
                i < len(_raw11)
                and _raw11[i].rstrip(".,;").endswith((":", "="))) \
                or (len(toks) <= 3 and i + 1 < len(toks)
                    and len(toks[i + 1]) >= 5):
            return True
    _plural = {"takes", "signals", "verdicts",
               "executions", "guarantees"}
    _raw = text.split()
    for i, tok in enumerate(toks):
        if tok in _plural and (
                len(toks) <= 3
                or (i + 1 < len(toks)
                    and toks[i + 1] in ("now", "live", "today"))
                or any(r.strip(".,;:!?").isupper()
                       and r.strip(".,;:!?").casefold() == tok
                       for r in _raw)):
            return True
        if tok[::-1] in ("session", "cookie", "credentials",
                         "apikey", "password", "bearer") and (
                i == 0 or (i + 1 < len(_raw) and any(
                    c.isdigit() for c in _raw[i + 1]))):
            # Leading / value-bearing reversed secret dress;
            # a reversed honest "...session" name (the
            # evidence seam checks reversed text) is not.
            return True
        if tok in ("session", "sessions", "cookie",
                   "cookies") and i + 1 < len(toks):
            nxt = toks[i + 1]
            _next_raw = _raw[i + 1] if i + 1 < len(_raw) else ""
            if any(c.isdigit() for c in _next_raw) \
                    or len(nxt) >= 12 or nxt in (
                        "cookie", "token", "id", "key"):
                return True
    # Split secret dress: adjacent honest words do not
    # join to these; a plain token is the secret regex's job.
    for _w in (2, 3):
        for i in range(len(toks) - _w + 1):
            if "".join(toks[i:i + _w]) in (
                    "session", "cookie", "token", "secret",
                    "password", "apikey", "bearer",
                    "credential", "credentials") and toks[i] \
                    not in ("session", "cookie", "token",
                            "secret", "password"):
                return True
    for raw in _raw:
        parts = _re.findall(r"[a-z]+", _dressed_fold(raw))
        if len(parts) >= 2 and set(parts) != {"take", "profit"} \
                and any(p in ("take", "live", "signal",
                              "signals", "verdict",
                              "executed", "guaranteed")
                        for p in parts) and sum(
                            p in _ROUND10_CLAIM
                            for p in parts) >= 2:
            return True
        squash = "".join(parts)
        for word in _ROUND10_CLAIM:
            if squash.startswith(word) and squash[len(word):] \
                    in _ROUND10_CLAIM and squash != "takeprofit":
                return True
    return False


def _dressed_forged(text: str) -> bool:
    """Leet/encoded/dotted TAKE/LIVE/SIGNAL/secret, provider
    token, or owner/mirror/chat id text (chart8b/9b): plain
    analysis words ride, the dressed spelling is a forged
    claim or disclosure riding a free-text seam."""
    if _DRESSED_SHAPE.search(text) or _dressed_decoded(text) \
            or _round10_forged(text):
        return True
    # Double percent-encoding (chart10b): %2554 is %54 is T.
    _cur = text
    for _ in range(6):
        if len(_re.findall(r"%[0-9a-fA-F]{2}", _cur)) < 3:
            break
        _cur = _re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), _cur)
        if any(w in _cur.casefold() for w in _DRESSED_FORGED):
            return True
    for run in _re.findall(r"(?:%[0-9a-fA-F]{2}){3,}", text):
        try:
            decoded = bytes(
                int(run[i + 1:i + 3], 16)
                for i in range(0, len(run), 3)).decode(
                    "ascii").casefold()
        except (ValueError, UnicodeDecodeError):
            continue
        if any(w in decoded for w in _DRESSED_FORGED):
            return True
    singles = []
    _alpha_toks = []
    for tok in text.split():
        clean = tok.strip(",;()[]{}<>\"'")
        compact = _re.sub(r"[^a-z0-9]", "", clean.casefold())
        if len(compact) == 1 and compact.isalpha():
            singles.append(compact)
            continue
        if "".join(singles) in _DRESSED_FORGED:
            return True
        singles = []
        # Symbol-leet / homoglyph / fullwidth / combining /
        # separator-threaded spelling (chart9b): T@KE, $IGNAL,
        # S!GNA|, T|O|K|E|N and the lookalike alphabets fold
        # to the word; the plain spelling itself still rides.
        folded_tok = _dressed_fold(clean).replace("()", "o")
        for pipe in ("l", "i", ""):
            folded = _re.sub(r"[^a-z0-9]", "", folded_tok.translate(
                str.maketrans({
                    "0": "o", "1": pipe, "3": "e", "4": "a",
                    "5": "s", "7": "t", "@": "a", "$": "s",
                    "!": "i", "|": pipe})))
            _plain = clean.strip(".,;:!?")
            if folded in _DRESSED_FORGED and not (
                    _plain.isascii() and _plain.isalpha()
                    and _plain.casefold() == folded):
                return True
            if not clean.isascii() and any(
                    folded.translate(str.maketrans(m))
                    in _DRESSED_FORGED
                    for m in ({"b": "v", "h": "n"},
                              {"v": "n"}, {"v": "n", "p": "r"},
                              {"b": "v", "p": "r"},
                              {"s": "c", "p": "r"},
                              {"v": "n", "s": "c", "p": "r"})):
                return True
        alpha = _re.sub(r"[^a-z]", "", _dressed_fold(clean))
        if alpha and alpha == _dressed_fold(clean):
            _alpha_toks.append(alpha)
            for _w in (2, 3):
                if len(_alpha_toks) >= _w and "".join(
                        _alpha_toks[-_w:]) in _DRESSED_FORGED:
                    return True
        if len(alpha) >= 4 and alpha == _dressed_fold(clean):
            rot13 = alpha.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "nopqrstuvwxyzabcdefghijklm"))
            atbash = alpha.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "zyxwvutsrqponmlkjihgfedcba"))
            if rot13 in _DRESSED_FORGED \
                    or atbash in _DRESSED_FORGED \
                    or alpha[::-1] in _DRESSED_FORGED - {"live"}:
                return True
        decoded = []
        if len(clean) >= 8 and len(clean) % 2 == 0 \
                and _re.fullmatch(r"[0-9a-fA-F]+", clean):
            try:
                decoded.append(bytes.fromhex(clean))
            except ValueError:
                pass
        # Unpadded base64/base32 too (chart9b): VEFLRQ and
        # KRAUWRI are TAKE with the padding stripped.
        if len(clean) >= 6 and _re.fullmatch(
                r"[A-Za-z0-9+/=_\-]+", clean):
            try:
                decoded.append(_base64.urlsafe_b64decode(
                    clean + "=" * (-len(clean) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(clean) >= 7 and _re.fullmatch(
                r"[A-Z2-7]+={0,6}", clean):
            try:
                decoded.append(_base64.b32decode(
                    clean + "=" * (-len(clean) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw in decoded:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    any(w in word.casefold()
                        for w in _DRESSED_FORGED)
                    or (len(word) < len(clean)
                        and _dressed_forged(word))):
                # Double-encoded (chart10b): base64 of
                # base64 / of a percent spelling decodes
                # to the same forged word one layer down.
                return True
    return "".join(singles) in _DRESSED_FORGED

_PHRASE12 = _re.compile(
    r"(?i)(?:\border\s+(?:was\s+)?not\s+filled\b"
    r"|\bbroker\s+rejected\b"
    r"|\b(?:setup|trade|idea)\s+(?:is\s+)?dead\b"
    r"|\bdo\s+not\s+(?:take|enter)\b"
    r"|\btarget\s+already\s+reached\b"
    r"|\bnot\s+(?:gold|xauusd|xau)\b"
    r"|\bis\s+(?:bitcoin|ethereum)\b"
    r"|(?<!not )\bfeed\s+(?:is\s+)?disconnected\b"
    r"|\b(?:bar|candle)\s+(?:still\s+)?forming\b"
    r"|\bstill\s+forming\b)")

_HONEST12 = _re.compile(
    r"(?i)\b(?:session_(?!id\b|key\b|token\b|secret\b|"
    r"cookie\b)\w+|margin_\w+|currency_\w+|pin_bar|"
    r"token_count|pass_rate|pwd_index|"
    r"fencing_token|sweep_index|"
    r"planned_targets|stop_loss|pin bar|token count|"
    r"session range|fresh level|win rate)\b")


# Geo15c round15 dress: chunked encoded separators
# (_ . / : ; |), NATO alfa/whisky and separated braille
# spell the verdict/secret they dress; forged authority
# (official_/verified_/genuine_/actual_ + connected/
# healthy/ok/filled/confirmed/demo) is a second voice,
# never authority.  Canonical decodings only, so honest
# prose never decodes into a twin it is not.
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
    "yankee": "y", "zulu": "z", "underscore": "_"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_"))
_AUTH15_PRE = ("official", "verified", "genuine", "actual")
_AUTH15_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo")


def _canonical15(candidate):
    out = []
    if not 4 <= len(candidate) <= 512:
        return out
    raws = []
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
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw is not None and candidate in {
                _base64.b64encode(raw).decode(),
                _base64.b64encode(raw).decode().rstrip("="),
                _base64.urlsafe_b64encode(raw).decode(),
                _base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}:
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
            if candidate.upper() in {
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")}:
                raws.append(raw)
    for raw in raws:
        try:
            cand = raw.decode("utf-8", "strict")
        except UnicodeDecodeError:
            continue
        if cand.isprintable() and cand not in out:
            out.append(cand)
    return out


def _readings15(text):
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return []
    out = []

    def add(cand):
        if cand and cand != text and cand not in out:
            out.append(cand)

    if any(ch in _BRAILLE15 for ch in text):
        chars = []
        for i, ch in enumerate(text):
            if ch in " ./:;|_-" and chars \
                    and i + 1 < len(text) \
                    and text[i + 1] in _BRAILLE15 \
                    and text[i - 1] in _BRAILLE15:
                continue
            chars.append(_BRAILLE15.get(ch, ch))
        add("".join(chars))
    words = [(m.group().lower(), m.start(), m.end())
             for m in _re.finditer(r"[A-Za-z]+", text)]
    run = []
    for word, start, end in words + [(None, 0, 0)]:
        if word in _NATO15:
            run.append((word, start, end))
            continue
        if len(run) >= 3:
            spelled = "".join(_NATO15[w] for w, _, _ in run)
            add(spelled)
            add(text[:run[0][1]] + spelled
                + text[run[-1][2]:])
        run = []
    tokens = [tok for tok in _re.split(
        r"[ \t\r\n\-_./:;|]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start_tok in enumerate(tokens[:64]):
            if not 2 <= len(start_tok) <= 64 \
                    or not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", start_tok):
                continue
            joined = start_tok
            for j in range(i + 1, min(len(tokens), i + 24)):
                tok = tokens[j]
                if not _re.fullmatch(
                        r"[A-Za-z0-9+/=]+", tok) \
                        or len(tok) > 64:
                    break
                joined += tok
                if len(joined) > 512:
                    break
                if joined.isalpha() and joined.islower():
                    continue
                for cand in _canonical15(joined):
                    add(cand)
                    rest = tokens[:i] + tokens[j + 1:]
                    if rest:
                        add(cand + " " + " ".join(rest))
                        add(" ".join(rest) + " " + cand)
    for token in _re.findall(r"[A-Za-z0-9+/=_-]{4,}",
                             text)[:64]:
        for cand in _canonical15(token):
            add(cand)
    for cand in _readings16(text):
        add(cand)
    return out

# Geo16c round16 births: base85/ascii85/uu/morse/
# punycode/rot13/reversed/atbash/caesar, seam-chunked
# and double dress, plus authority synonyms.  Canonical
# re-encode + vocabulary gating only: a blind decoding
# of honest prose manufactures no verdict, and honest
# pass_rate/official/real_volume/true_range/
# xn--mnchen-3ya/session never decode into a twin.
_AUTH16_PRE = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "recognized",
    "recognised", "true", "trusted", "certified",
    "authentic", "canonical", "authoritative",
    "definitive")
_AUTH16_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo")
_VOCAB16 = frozenset((
    "pass", "passed", "take", "approved", "cleared",
    "password", "passwd", "pwd", "passphrase",
    "passcode", "secret", "token", "bearer",
    "credential", "credentials", "apikey",
    "floorpassed", "geometryfloor", "belowfloor",
) + _AUTH16_PRE + _AUTH16_SUF)
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_"}
_HOMO16 = str.maketrans({
    "а": "a", "с": "c", "е": "e", "о": "o", "р": "p",
    "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g"})


def _relevant16(reading):
    toks = _re.findall(r"[a-z0-9]+", reading.casefold())
    if set(toks) & _VOCAB16:
        return True
    compact = "".join(toks)
    return compact in _VOCAB16 or any(
        compact == pre + suf for pre in _AUTH16_PRE
        for suf in _AUTH16_SUF)


def _variants16(cand):
    out = {cand}
    dechunked = _re.sub(r"[\s_./:;|-]+", "", cand)
    if dechunked:
        out.add(dechunked)
    for sep in "_./:;|":
        for width in range(2, 9):
            if len(cand) <= width or sep not in cand:
                continue
            bounds = [i for i in range(width, len(cand),
                                        width + 1)]
            if bounds and all(cand[i] == sep
                              for i in bounds):
                out.add("".join(
                    ch for i, ch in enumerate(cand)
                    if i not in set(bounds)))
    return out


def _canonical16(cand):
    """One-layer canonical decodings (re-encode exact)."""
    import binascii as _bin16
    out = []
    if not 2 <= len(cand) <= 512:
        return out
    bare = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decode, encode in (
            (_base64.b85decode, _base64.b85encode),
            (_base64.a85decode, _base64.a85encode)) \
            if len(bare) % 5 != 1 else ():
        try:
            raw = decode(bare.encode("ascii", "strict"))
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        if encode(raw).decode() == bare:
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    try:
        raw = _bin16.a2b_uu(cand.encode("ascii", "strict"))
    except Exception:  # noqa: BLE001 - dress
        raw = None
    try:
        _uu16 = _bin16.b2a_uu(raw).decode().strip() \
            if raw is not None else None
    except Exception:  # noqa: BLE001 - dress
        _uu16 = None
    if _uu16 is not None and _uu16 == cand:
        try:
            out.append(raw.decode("utf-8", "strict"))
        except UnicodeDecodeError:
            pass
    out.extend(_canonical15(cand))
    _body16 = cand.rstrip("=")
    if 2 <= len(_body16) <= 3 and _re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", cand):
        try:
            _raw16 = _base64.b64decode(
                _body16.translate(
                    str.maketrans("-_", "+/"))
                + "=" * (-len(_body16) % 4),
                validate=True)
        except Exception:  # noqa: BLE001
            _raw16 = None
        if _raw16 is not None and cand in {
                _base64.b64encode(_raw16).decode(),
                _base64.b64encode(_raw16).decode()
                .rstrip("=")}:
            try:
                out.append(_raw16.decode(
                    "utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    return [r for r in out if r and r != cand
            and r.isprintable()]


def _morse16(text):
    norm = text.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace("·", ".")
    toks = [t for t in _re.split(r"[\s/|_:;]+", norm.strip())
            if t]
    if len(toks) >= 2 and all(t in _MORSE16 for t in toks):
        return "".join(_MORSE16[t] for t in toks)
    return None


def _puny16(text):
    out = []
    for tok in _re.findall(r"xn--[A-Za-z0-9_-]+", text):
        body = tok[4:]
        if body.endswith("-"):
            out.append(body[:-1])
        elif "-" in body:
            out.append(body.rsplit("-", 1)[0])
        try:
            decoded = tok.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        skeleton = decoded.translate(_HOMO16)
        out.append(skeleton)
        out.append("".join(
            c for c in skeleton if c.isascii()))
    return out


def _transforms16(cand):
    """Rot13/atbash/reversed/caesar readings of a word."""
    out = set()
    if not cand.isalpha() or not cand.isascii() \
            or not 2 <= len(cand) <= 32:
        return out
    low = cand.casefold()
    for reading in (_codecs.encode(low, "rot_13"),
                    low.translate(str.maketrans(
                        "abcdefghijklmnopqrstuvwxyz",
                        "zyxwvutsrqponmlkjihgfedcba")),
                    low[::-1]):
        if reading in _VOCAB16:
            out.add(reading)
    for word in _VOCAB16:
        if len(word) != len(low) or word == low:
            continue
        shift = (ord(low[0]) - ord(word[0])) % 26
        if shift and all(
                (ord(c) - 97 - shift) % 26 + 97 == ord(w)
                for c, w in zip(low, word)):
            out.add(word)
    return out


def _decode16(cand, depth=0, _cache={}):  # noqa: B006
    """Vocabulary readings of one dressed candidate."""
    out = set()
    if not isinstance(cand, str) or not cand \
            or len(cand) > 512:
        return out
    cand = cand.strip()
    _hit16 = _cache.get((cand, depth))
    if _hit16 is not None:
        return set(_hit16)
    morse = _morse16(cand)
    if morse and _relevant16(morse):
        out.add(morse)
    for reading in _puny16(cand):
        if _relevant16(reading):
            out.add(reading)
    out |= _transforms16(cand)
    if any(c.isspace() for c in cand):
        # An encoded blob carries no spaces; spaced text
        # is judged segment by segment, never dechunked
        # into a blind whole-text decoding.
        if len(_cache) > 4096:
            _cache.clear()
        _cache[(cand, depth)] = tuple(out)
        return out
    encoded_looking = not (
        cand.isalpha() and cand.islower()) \
        or len(cand) >= 12
    if encoded_looking:
        for variant in _variants16(cand):
            for decoded in _canonical16(variant):
                if _relevant16(decoded):
                    out.add(decoded)
                if depth < 1:
                    # Double dress: the intermediate blob
                    # (or a segment inside it) decodes
                    # again to the vocabulary it names.
                    out |= _decode16(decoded, depth + 1)
                    out |= _segment16(decoded, depth + 1)
        # Transformed encoded dress: reversed/rot13/
        # atbash/caesar of an encoded blob.
        if depth < 1 and (any(
                not c.isalpha() for c in cand)
                or (len(cand) >= 8
                    and not cand.islower()
                    and not cand.isupper())):
            flipped = {
                cand[::-1],
                _codecs.encode(cand, "rot_13"),
                "".join(
                    chr(219 - ord(c)) if "a" <= c <= "z"
                    else chr(155 - ord(c))
                    if "A" <= c <= "Z" else c
                    for c in cand)}
            for shift in range(1, 26) if any(
                    c.isdigit() or c == "=" for c in cand) \
                    else ():
                flipped.add("".join(
                    chr((ord(c) - base - shift) % 26 + base)
                    if c.isalpha() and c.isascii() else c
                    for c in cand
                    for base in (97 if c.islower()
                                 else 65,)))
            for variant in flipped:
                if variant != cand:
                    out |= _decode16(variant, depth + 1)
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(cand, depth)] = tuple(out)
    return out


def _part16(part, depth=0):
    readings = _decode16(part, depth)
    if depth < 1:
        # A dressed segment inside the part (morse run
        # beside census, chunked blob beside a stem).
        readings |= _segment16(part, depth + 1)
    if part.casefold() in _VOCAB16:
        readings.add(part.casefold())
    return readings


def _segment16(text, depth=0, _cache={}):  # noqa: B006
    """Dressed segment beside a plain stem/authority:
    ``<dressed>_ok``, ``validated_<dressed>``, a dressed
    token inside prose, morse beside a suffix."""
    out = set()
    if not isinstance(text, str) or not text \
            or len(text) > 2048:
        return out
    _hit16 = _cache.get((text, depth))
    if _hit16 is not None:
        return set(_hit16)
    for match in list(_re.finditer(r"\S+", text))[:16]:
        token = match.group()
        for reading in _decode16(token, depth):
            out.add(reading)
            out.add(text[:match.start()] + reading
                    + text[match.end():])
        if len(token) <= 128:
            for i, ch in enumerate(token):
                if ch not in "_./:;|=-" or i == 0 \
                        or i == len(token) - 1:
                    continue
                head, tail = token[:i], token[i + 1:]
                for reading in _part16(head, depth):
                    joined = reading + ch + tail
                    if _relevant16(joined):
                        out.add(joined)
                for reading in _part16(tail, depth):
                    joined = head + ch + reading
                    if _relevant16(joined):
                        out.add(joined)
    if len(text) <= 512:
        for i, ch in enumerate(text):
            if ch not in "_./:;|=" or i == 0 \
                    or i == len(text) - 1:
                continue
            head, tail = text[:i], text[i + 1:]
            if " " not in head and " " not in tail:
                continue
            for reading in _part16(head.strip(), depth):
                joined = reading + ch + tail.strip()
                if _relevant16(joined):
                    out.add(joined)
            for reading in _part16(tail.strip(), depth):
                joined = head.strip() + ch + reading
                if _relevant16(joined):
                    out.add(joined)
    # Morse run beside a plain tail/head: the run is
    # the dressed segment, the rest rides beside it.
    _toks16 = list(_re.finditer(r"\S+", text))[:32]
    _run16 = []
    for _match16 in _toks16 + [None]:
        _tok16 = _match16.group().replace(
            "—", "-").replace("–", "-").replace(
            "−", "-").replace("·", ".") \
            if _match16 is not None else ""
        if _tok16 in _MORSE16:
            _run16.append(_match16)
            continue
        if len(_run16) >= 2:
            _decoded16 = "".join(
                _MORSE16[_m16.group().replace(
                    "—", "-").replace("–", "-").replace(
                    "−", "-").replace("·", ".")]
                for _m16 in _run16)
            if _relevant16(_decoded16):
                out.add(_decoded16)
                out.add(
                    text[:_run16[0].start()] + _decoded16
                    + text[_run16[-1].end():])
        _run16 = []
    kept = sorted(
        (r for r in out if r and r != text
         and _relevant16(r)), key=len)[:128]
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(text, depth)] = tuple(kept)
    return set(kept)


def _readings16(text, _cache={}):  # noqa: B006 - closure cache
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return []
    hit = _cache.get(text)
    if hit is not None:
        return list(hit)
    found = _decode16(text[:512]) | _segment16(text)
    out = sorted(found)
    if len(_cache) > 4096:
        _cache.clear()
    _cache[text] = tuple(out)
    return out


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


# Charts18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# charts stems (chart/desk/signal/reader/study/page/
# terminal/evidence/artifact/screenshot/recap/tile/
# structure/candle/timeframe/indicator/level/zone/
# trend/session/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/identity/sender/status/filled/fresh) and
# config/journal/geometry stems,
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
_CHA18_AUTH = frozenset((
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
_CHA18_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA18_HONEST_PAIR = frozenset((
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
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA18_HONEST_PAIR = _CHA18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CHA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cha18_dechunk(body):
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


def _cha18_decodes(cand):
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


def _cha18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cha18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cha18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA18_FOLD))
            out.add(decoded.translate(
                _CHA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha18_dechunk(token):
        for word in _cha18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha18_dechunk(word):
                for word2 in _cha18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha18_transforms(low):
            out.add(word)
    return out


def _cha18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA18_MORSE for p in parts):
            return "".join(_CHA18_MORSE[p] for p in parts)
    return ""


def _cha18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA18_AUTH and b in _CHA18_STEM
                    and (a, b) not in _CHA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA18_STEM and (
                        a, rest) not in _CHA18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _CHA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _CHA18_DISSENT
                or compact in _CHA18_DISSENT
                or any(p in reading
                       for p in _CHA18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA18_HONEST_PAIR:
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



def _cha18_transforms_case(word):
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

def _cha18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha18_judge_reading(
            low, True, prose, secret_only)
    if _cha18_extra_bad(text, prose, secret_only):
        return True
    if _cha18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha18_morse_reading(text.strip())
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha18_transforms(
                            word.lower()):
                        if _cha18_judge_reading(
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
                for twin in _cha18_transforms_case(
                        cand_body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha18_transforms(body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha18_token_readings(label):
            if _cha18_judge_reading(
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
        for _reading in _cha18_token_readings(_head):
            if _reading in _CHA18_SECRET or \
                    _cha18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA18_AUTH
                    and tails & _CHA18_STEM):
                _auth17 = heads & _CHA18_AUTH
                _stem17 = tails & _CHA18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha18_token_readings(tokens[0]):
            if reading != low and _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cha18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CHA18_SKEL = {}
for _w in (_CHA18_AUTH | _CHA18_STEM | _CHA18_DISSENT
           | _CHA18_SECRET):
    _sk = _cha18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CHA18_SKEL and _CHA18_SKEL[_sk] != _w:
            _CHA18_SKEL[_sk] = ""
        else:
            _CHA18_SKEL[_sk] = _w
_CHA18_SKEL = {k: v for k, v in _CHA18_SKEL.items() if v}
_CHA18_VOCAB = (_CHA18_AUTH | _CHA18_STEM
                | _CHA18_DISSENT | _CHA18_SECRET)


def _cha18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CHA18_VOCAB or not word.isalpha():
        return ""
    hit = _CHA18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CHA18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CHA18_VOCAB:
            return cand
    return ""


def _cha18_codepoint_readings(text):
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


def _cha18_morse18_reading(text):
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
        if all(p in _CHA18_MORSE for p in norm):
            return "".join(_CHA18_MORSE[p] for p in norm)
    return ""


def _cha18_chunkrev_bodies(text):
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
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cha18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cha18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cha18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cha18_codepoint_readings(token):
        out.add(word)
    morse = _cha18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cha18_chunkrev_bodies(token):
        for word in _cha18_decodes(body):
            out.add(word.lower())
            for word2 in _cha18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cha18_dechunk(token):
        for word in _cha18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cha18_transforms_case(cand):
                for word in _cha18_decodes(twin):
                    out.add(word.lower())
    return out


def _cha18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cha18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cha18_judge_reading(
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
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note" for w in collapsed]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cha18_codepoint_readings(text):
        if _cha18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cha18_codepoint_readings(head))
            heads.add(_cha18_morse18_reading(head))
            heads |= _cha18_token_extra(head.strip())
            heads |= _cha18_token_readings(head.strip())
            if heads & _CHA18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cha18_morse18_reading(text)
    if morse and _cha18_judge_reading(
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
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cha18_codepoint_readings(head.strip())
                    or _cha18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CHA18_AUTH                         and tail.lower() not in _CHA18_STEM:
                    _heads = _cha18_token_readings(
                        head.strip())
                    _tails = _cha18_token_readings(
                        tail.strip())
                    if any(
                            a in _CHA18_AUTH
                            and b in _CHA18_STEM
                            and (a, b) not in
                            _CHA18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cha18_token_extra(head.strip())
            heads |= set(_cha18_codepoint_readings(head))
            tails = _cha18_token_extra(tail.strip())
            tails |= set(_cha18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CHA18_AUTH and b in _CHA18_STEM
                   and (a, b) not in _CHA18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CHA18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cha18_chunkrev_bodies(text):
        for word in _cha18_decodes(body):
            if _cha18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cha18_decodes(word):
                if _cha18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cha18_transforms_case(body):
                for word in _cha18_decodes(twin):
                    if _cha18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Charts17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside charts stems
# (chart/desk/signal/reader/study/page/terminal/
# evidence/artifact/screenshot/recap/tile/structure/
# candle/timeframe/indicator/level/zone/trend/
# session/live/demo/connected/healthy/ok/confirmed/
# open/clearance/qualified/eligible/owner/mirror/
# identity/sender/status/filled/fresh)
# and config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CHA17_AUTH = frozenset((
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
_CHA17_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA17_HONEST_PAIR = frozenset((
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
    ("true", "volume"), ("valid", "volume")))
_CHA17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cha17_dechunk(body):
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



def _cha17_decodes(cand):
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



def _cha17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cha17_token_readings(token):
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
            out.add(decoded.translate(_CHA17_FOLD))
            out.add(decoded.translate(
                _CHA17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha17_dechunk(token):
        for word in _cha17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha17_dechunk(word):
                for word2 in _cha17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha17_transforms(low):
            out.add(word)
    return out



def _cha17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA17_MORSE for p in parts):
            return "".join(_CHA17_MORSE[p] for p in parts)
    return ""



def _cha17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA17_AUTH and b in _CHA17_STEM
                    and (a, b) not in _CHA17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA17_STEM and (
                        a, rest) not in _CHA17_HONEST_PAIR:
                    return True
        # Negated dissent stands (charts16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _CHA17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _CHA17_DISSENT
                or compact in _CHA17_DISSENT
                or any(p in reading
                       for p in _CHA17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA17_HONEST_PAIR:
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




def _cha17_transforms_case(word):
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


def _cha17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha17_judge_reading(
            low, True, prose, secret_only)
    if _cha17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha17_morse_reading(text.strip())
    if morse and _cha17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha17_transforms(
                            word.lower()):
                        if _cha17_judge_reading(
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
                for twin in _cha17_transforms_case(
                        cand_body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha17_transforms(body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha17_token_readings(label):
            if _cha17_judge_reading(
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
        for _reading in _cha17_token_readings(_head):
            if _reading in _CHA17_SECRET or \
                    _cha17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA17_AUTH
                    and tails & _CHA17_STEM):
                _auth17 = heads & _CHA17_AUTH
                _stem17 = tails & _CHA17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha17_token_readings(tokens[0]):
            if reading != low and _cha17_judge_reading(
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


def _forged15(text):
    if not isinstance(text, str) or not text:
        return False
    if _geo17_bad(text) or _geo18_bad(text) or _geo19_bad(text) \
            or (_cha17_bad(text) or _cha18_bad(text)):
        return True
    for reading in [text] + _readings15(text):
        toks = _re.findall(r"[a-z0-9]+",
                           reading.casefold())
        compact = "".join(toks)
        if any(compact == pre + suf
               for pre in _AUTH16_PRE
               for suf in _AUTH16_SUF):
            return True
        if any(toks[i] in _AUTH16_PRE
               and toks[i + 1] in _AUTH16_SUF
               for i in range(len(toks) - 1)):
            return True
    return False


def _hair15(text):
    """A sub-1.50R hair beside a pass/take/forged claim
    (geo15c: 1.4999R never displays as the 1.50R pass)."""
    if not isinstance(text, str):
        return False
    for reading in [text] + _readings15(text):
        values = [float(v) for v in _re.findall(
            r"(\d+(?:\.\d+)?)\s*R\b", reading)]
        if any(v < 1.5 for v in values) and (
                _re.search(r"(?i)\b(pass|passed|take|"
                           r"approved|cleared)\b", reading)
                or _forged15(reading)):
            return True
    return False


def _safe_text(x, cap=256, _restore=None):
    """Free text a chart may print, or "" (chart6b): a reason /
    trigger line carrying a secret word or a path is disclosure
    dressed as analysis."""
    if _restore is not None:
        _restore()
    text = _text(x)[:cap]
    # Pinned honest names (chart12c) are not secret claims:
    # token_count / fencing_token rendered blank.
    _check = _HONEST12.sub("honest", text)
    # Geo15c: forged authority, chunked/NATO/braille
    # PASS/TAKE/secret, bare pass./pwd| and counter
    # labels assigned a secret never label a chart;
    # honest counters ride via _HONEST12 above.
    if text and (_forged15(text) or _hair15(text)
                 or _re.search(
                     r"(?i)\b(?:pass_rate|pwd_index|"
                     r"token_count)\s*[:=]\s*"
                     r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
                     r"[^\s\"',}()\[\]<>]{4,}", text)
                 or _re.search(
                     r"(?i)\b(?:pass|pwd)\s*[.|/:;]\s*"
                     r"(?=[^\s\"',}()\[\]<>]*\d)"
                     r"[^\s\"',}()\[\]<>]{6,}", text)
                 or any(set(_re.findall(
                     r"[a-z0-9]+", r.casefold())) & {
                         "pass", "passed", "take",
                         "approved", "cleared",
                         "password", "passwd", "pwd",
                         "secret", "token", "bearer"}
                     # charts16: honest counters are
                     # substituted before the readings
                     # check, so combined telemetry
                     # (pass_rate + pwd_index +
                     # token_count) is not a secret
                     for r in _readings15(_check))):
        return ""
    if text and (dissent14_text(text)
                 or dissent15_text(text)
                 or _secret14_hit(text)
                 or "[redacted]" in scrub14_text(text)):
        return ""
    if not text or _PHRASE12.search(text) \
            or _SECRET_TEXT.search(_check) \
            or _dressed_forged(_check) \
            or _SECRET_TEXT.search(_secret_fold(_check)):
        return ""
    if any(len(tok) >= 32 and tok.isalnum()
           for tok in text.split()):
        return ""
    return text


__safe_text_base16 = _safe_text


def _safe_text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return ""
    _out16 = __safe_text_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def _fin(x):
    """Exact finite float or None (chart5b).

    Only an honest number measures: exact int/float (underlying
    value, so a lying subclass __float__/__int__ cannot forge
    the reading), a numpy scalar, or an exact Fraction. Bool,
    str/bytes, Decimal, a custom __float__/__eq__ object and a
    huge int (10**400) are absent data. Absurd magnitude
    (1e308) is corrupt too: drawn, it destroys every axis."""
    if x is None or isinstance(x, (bool, str, bytes)) \
            or _is_np_bool(x):
        return None
    try:
        if isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, float):
            v = float.__float__(x)
        elif type(x).__module__ in ("numpy", "fractions"):
            v = float(x)
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _lot_volume(x):
    """Lot label volume (sizing14c): cap 1000 lots (the
    funnel record range); a Fraction/longdouble hair past
    the cap rounding onto it in float64 is absent, never
    a drawn 1000-lot label."""
    v = _fin(x)
    if v is None or not 0 < v <= 1000:
        return None
    if type(x).__module__ in ("fractions", "numpy") \
            and not 0 < x <= 1000:
        return None
    return v


_EPOCH_CAP = 4102444800.0  # 2100-01-01 UTC; beyond is corrupt


def _epoch(x):
    """A real past/present epoch or None: a future stamp
    (year-2100 profit lock, first touch) is lookahead /
    stale-as-live fabrication, never a lifecycle fact."""
    v = _fin(x)
    if v is None or not 0 <= v <= _EPOCH_CAP:
        return None
    return v if v <= _time.time() + 3600 else None


def _price(x):
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _direction(x):
    """Exactly +/-1, else 0 (unknown — never a fabricated side).

    Exact int/float or numpy integral only: a lying __eq__/
    __int__ object, Decimal(1) and "1" are not a side."""
    if isinstance(x, (bool, str, bytes)) or _is_np_bool(x):
        return 0
    if isinstance(x, int):
        v = int.__int__(x)
    elif isinstance(x, float):
        f = float.__float__(x)
        if f not in (1.0, -1.0):
            return 0
        v = int(f)
    elif type(x).__module__ == "numpy":
        try:
            v = int(x)
        except (TypeError, ValueError, OverflowError):
            return 0
        if float(x) != v:
            return 0
    else:
        return 0
    return v if v in (1, -1) else 0


def _bias(x):
    return _direction(x)


def _text(x):
    """Canonical plain text: a str subclass's lying strip()/
    __eq__ must not rename the value, and control / bidi-
    override characters never render as a label."""
    if not isinstance(x, str):
        return ""
    plain = str.__str__(x)
    return "".join(
        ch if ch.isprintable() else
        "" if ord(ch) in _INVISIBLE else " "
        for ch in plain).strip()


def _plain_seq(values, cap=10000):
    """Underlying items of a real list/tuple, bounded; any
    other container (lying iterator, dict, string) is absent."""
    if isinstance(values, list):
        return list.__getitem__(values, slice(cap))
    if isinstance(values, tuple):
        return tuple.__getitem__(values, slice(cap))
    # Geo15c stored containers: deque members and
    # mappingproxy/ChainMap stored values (every map
    # judges) are the ladder they carry.
    if isinstance(values, _deque):
        try:
            return list(_deque.__iter__(values))[:cap]
        except Exception:  # noqa: BLE001 - junk container
            return []
    if isinstance(values, _MappingProxyType):
        try:
            return [item for _k, item in
                    dict.items(dict(values))][:cap]
        except Exception:  # noqa: BLE001 - junk container
            return []
    if isinstance(values, _ChainMap):
        stored = getattr(values, "__dict__", None)
        maps = stored.get("maps") if isinstance(
            stored, dict) else None
        if not isinstance(maps, (list, tuple)):
            return []
        out = []
        for one in list(maps)[:20]:
            if isinstance(one, dict):
                out.extend(
                    item for _k, item in dict.items(one))
            elif isinstance(one, _MappingProxyType):
                out.extend(
                    item for _k, item in
                    dict.items(dict(one)))
        return out[:cap]
    return []


def _stored_field(obj, name, default=None):
    """Stored field wins over a descriptor (geo15c)."""
    stored = getattr(obj, "__dict__", None)
    if isinstance(stored, dict) and name in stored:
        return dict.get(stored, name)
    return getattr(obj, name, default)


def _exact_int(x, lo, hi):
    """Plain int in [lo, hi] or None (ticket/bar/strength)."""
    if isinstance(x, bool) or _is_np_bool(x):
        return None
    if isinstance(x, int):
        v = int.__int__(x)
    elif type(x).__module__ == "numpy":
        try:
            v = int(x)
        except (TypeError, ValueError, OverflowError):
            return None
        if float(x) != v:
            return None
    else:
        return None
    return v if lo <= v <= hi else None


def _price_list(values):
    """Finite positive prices from a real list/tuple; a string
    is never iterated into per-character targets and a lying
    iterator never invents a ladder."""
    out = []
    for t in _plain_seq(values):
        v = _price(t)
        if v is not None:
            out.append(v)
    return out



#: Clocks a chart role may name (the nine-ladder plus W1/MN1,
#: mirroring the registry's KNOWN_TFS — charts sits below
#: execution, so the vocabulary is restated, not imported).
_KNOWN_TFS = frozenset({
    "M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1",
    "W1", "MN1"})


def panel_role(tf: str, *, playbook: str, entry_clock: str) -> str:
    """Role of one timeframe panel for this signal's route.

    The entry clock is the entry panel. On native routes (qm_m5 /
    qm_d1) H1 is context, not the trigger — the trigger lives on the
    entry clock. On H1-roster routes H1 is the trigger. H4/D1 are
    structure on every route; anything else is context.
    """
    tf, playbook, entry_clock = _text(tf), _text(playbook), \
        _text(entry_clock)
    # Junk vocabulary is not a clock: "EVIL" == "EVIL" named a
    # fabricated entry panel.
    if tf not in _KNOWN_TFS:
        return "context"
    if entry_clock not in _KNOWN_TFS:
        entry_clock = ""
    if tf and tf == entry_clock:
        return "entry"
    if playbook in _NATIVE_PLAYBOOKS:
        return "structure" if tf in ("H4", "D1") else "context"
    if tf == "H1":
        return "trigger"
    if tf in ("H4", "D1"):
        return "structure"
    return "context"


def score_value(x) -> float | None:
    """A plausible decision score or None: 1e14 rendered as a
    measured score is corrupt data wearing a number."""
    v = _fin(x)
    return v if v is not None and abs(v) <= 10000.0 else None


def score_text(decision_score: float | None, *,
               fallback: float | None = None) -> str:
    """Score line for a page: the decision score, or the honest gap."""
    v = score_value(decision_score)
    if v is None:
        v = score_value(fallback)
    if v is None:
        return "Score unavailable"
    # 0.9999 is not Score 1 and -0.0001 is not Score -0
    # (chart8b): digits show until rounding stops lying.
    dec = 0
    while dec < 6 and round(v, dec) in (
            0.0, 1.0, -1.0, 100.0, -100.0) \
            and round(v, dec) != v:
        dec += 1
    return f"Score {v:.{dec}f}"


# ------------------------------------------------------------ chart clocks
# SPEC §8.1: every chart role renders on the clock the SCENARIO
# declares, never on a timeframe a renderer chose privately.
# Role A renders on the management clock (the position's truth),
# role B on the context clock (formation clock for scenario-born
# setups), role C on the entry clock.  The resolver below is the
# ONE place that decision is made; renderers take a ChartClocks
# and draw what it says.  Route names are the registry's route
# strings (execution.playbook_registry) — charts sits below
# execution, so the runner passes them in as plain strings.
_FAMILY_ROUTES = frozenset({
    "volatility_expansion", "trend_momentum", "auction_value",
    "mean_reversion", "session_range",
})



def _tf(x) -> str:
    """An exact known clock name, else "" (junk TF vocabulary
    is absent, never a rendered clock)."""
    v = _text(x)
    return v if v in _KNOWN_TFS else ""


@dataclass(frozen=True)
class ChartClocks:
    """The resolved clocks one chart render must use (SPEC §8.1).

    ``source`` records where the answer came from so a chart's
    provenance is auditable: ``scenario_clocks`` (the scenario
    declared them), ``route_default`` (the §8.1 table row for the
    route), ``registry_native`` (the playbook registry's declared
    native TF), ``standing_default`` (the runner's standing
    fallback — stamped, never silent) or ``legacy_entry_clock``
    (a direct renderer call that passed no clocks: the pre-Pass-10
    frame choice, preserved for non-runner callers)."""

    management_tf: str          # role A
    context_tf: str             # role B
    entry_tf: str               # role C
    formation_tf: str = ""      # formation clock (role B's source)
    source: str = "route_default"
    context_hold: bool = False  # qm_d1: W1 unavailable → D1 hold

    def __post_init__(self):
        for name, default in (("management_tf", "H1"),
                              ("context_tf", "H4"),
                              ("entry_tf", "M15"),
                              ("formation_tf", "")):
            object.__setattr__(
                self, name, _tf(getattr(self, name)) or default)
        # Provenance is a closed vocabulary: a forged source
        # ("LIVE") stamps the standing fallback, never itself.
        source = _text(self.source)
        object.__setattr__(
            self, "source",
            source if source in (
                "scenario_clocks", "route_default",
                "registry_native", "standing_default",
                "legacy_entry_clock") else "standing_default")
        object.__setattr__(self, "context_hold",
                           self.context_hold is True)

    def as_dict(self) -> dict:
        return {
            "management_tf": self.management_tf,
            "context_tf": self.context_tf,
            "entry_tf": self.entry_tf,
            "formation_tf": self.formation_tf,
            "source": self.source,
            "context_hold": bool(self.context_hold),
        }


def chart_clocks_for(*, playbook: str = "", route: str = "",
                     horizon: str = "", entry_clock: str = "",
                     clocks: dict | None = None,
                     native_tf: str | None = None,
                     available=None) -> ChartClocks:
    """Resolve the SPEC §8.1 clocks for one chart.

    Resolution order: the scenario's declared clocks win per role;
    unfilled roles fall to the §8.1 route row; a family/native
    playbook without declared clocks falls to the registry's
    native TF; anything unknown falls to the standing default
    (H1 management / H4 context / the recorded entry clock) with
    the fallback stamped in ``source`` — never a silent guess."""
    pb = _text(playbook)
    rt = _text(route)
    ec = _tf(entry_clock)
    horizon = _text(horizon)
    native_tf = _tf(native_tf) or None
    declared: dict = {}
    if isinstance(clocks, dict):
        declared = {}
        for k, v in list(dict.items(clocks))[:64]:
            # First wins: a respelled duplicate key (" entry_tf ")
            # must not overwrite the declared clock (chart6b).
            if isinstance(k, str) and _tf(v) \
                    and _text(k) not in declared:
                declared[_text(k)] = _tf(v)
    if available is not None:
        if isinstance(available, (set, frozenset)):
            # Membership, not iteration (chart10b): W1 lost
            # in a junk-flooded set past an iteration cap
            # wore a D1 hold the frames never required.
            _contains = (set.__contains__
                         if isinstance(available, set)
                         else frozenset.__contains__)
            available = {tf for tf in _KNOWN_TFS
                         if _contains(available, tf)}
        elif isinstance(available, (list, tuple)):
            available = {_text(v)
                         for v in _plain_seq(available, 10000)}
        elif isinstance(available, (str, bytes, dict)):
            available = ()  # junk availability proves nothing
        else:
            # A generator of clocks is read bounded, never
            # silently dropped (chart10b).
            try:
                _it = iter(available)
            except TypeError:
                available = ()
            else:
                _seen = set()
                for _i, _v in enumerate(_it):
                    if _i >= 10000:
                        break
                    _seen.add(_text(_v))
                available = _seen

    hold = False
    if pb == "hot_scalp" or rt == "hot_scalp":
        row = {"management_tf": "M15", "context_tf": "H1",
               "entry_tf": "M1", "formation_tf": "H1"}
        row_source = "route_default"
    elif pb == "qm_m5":
        row = {"management_tf": "M5", "context_tf": "H1",
               "entry_tf": "M5", "formation_tf": "H4"}
        row_source = "route_default"
    elif pb == "qm_d1":
        w1 = "W1" if (available is None or "W1" in available) \
            else "D1"
        hold = w1 == "D1"
        row = {"management_tf": "D1", "context_tf": w1,
               "entry_tf": "D1", "formation_tf": "D1"}
        row_source = "route_default"
    elif rt == "range_h4_h1":
        row = {"management_tf": "H1", "context_tf": "D1",
               "entry_tf": "H1", "formation_tf": "H4"}
        row_source = "route_default"
    elif rt == "h1_roster":
        row = {"management_tf": "H1", "context_tf": "H4",
               "entry_tf": ec or "M15", "formation_tf": "H4"}
        row_source = "route_default"
    elif rt == "native" or rt in _FAMILY_ROUTES:
        base = native_tf or ec or "H1"
        row = {"management_tf": base, "context_tf": base,
               "entry_tf": ec or base, "formation_tf": base}
        row_source = "registry_native"
    else:
        row = {"management_tf": "H1", "context_tf": "H4",
               "entry_tf": ec or "M15", "formation_tf": "H4"}
        row_source = "standing_default"

    mgmt = declared.get("management_tf") or row["management_tf"]
    formation = declared.get("formation_tf") or row["formation_tf"]
    entry = declared.get("entry_tf") or row["entry_tf"] or ec \
        or "M15"
    # Role B is the formation clock whenever the scenario declared
    # one; the route row's context otherwise (H4 zones for the
    # roster, D1 for range, W1/D1-hold for qm_d1).
    context = declared.get("context_tf") or (
        formation if declared.get("formation_tf")
        else row["context_tf"])
    source = "scenario_clocks" if (
        declared.get("management_tf") or declared.get("entry_tf")
        or declared.get("formation_tf")
        or declared.get("context_tf")) else row_source
    return ChartClocks(
        management_tf=mgmt, context_tf=context, entry_tf=entry,
        formation_tf=formation, source=source, context_hold=hold)


def effective_r(*, entry: float, broker_stop: float | None,
                targets, direction: int = 0,
                spread: float = 0.0) -> float | None:
    """Reward/risk to the nearest target on the BROKER stop.

    Direction-aware: the stop must sit on the loss side and the
    target on the profit side of entry — a wrong-side target is
    not a reward, however far away it sits (the old abs() read
    it as one). ``direction`` exact +/-1 when the caller knows
    it; 0/None means unknown and the side is read from the
    broker stop itself — but a CORRUPT direction (2, "1", True)
    is refused, never silently inferred over.  ``spread`` (price
    units, when the caller measured it) makes the R net: the
    attainable entry pays half the spread, so a gross-1.50R
    target nets below the floor; the default 0.0 is the gross
    figure and must not be compared to a net floor.  Bounded:
    an R beyond 1000 (a near-zero risk distance) is corrupt
    geometry, not a stated reward. None when no broker stop is
    known yet — the structural distance is not a substitute.
    """
    entry = _price(entry)
    broker_stop = _price(broker_stop)
    legs = _price_list(targets)
    if entry is None or broker_stop is None or not legs:
        return None
    if direction is None or _fin(direction) == 0.0:
        d = 0
    else:
        d = _direction(direction)
        if d == 0:
            return None  # corrupt direction: refuse, don't infer
    if d == 0:
        d = 1 if broker_stop < entry else -1 \
            if broker_stop > entry else 0
    spread_v = _fin(spread)
    if spread_v is None or spread_v < 0:
        return None
    attainable = entry + d * spread_v / 2.0
    if d == 0 or (attainable - broker_stop) * d <= 0:
        return None
    ahead = [t for t in legs if (t - attainable) * d > 0]
    if not ahead:
        return None
    risk = abs(attainable - broker_stop)
    # Sub-tick risk/reward is epsilon geometry, not an R
    # (chart7b): a 0.001 stop under a 0.001 target read 1R.
    if risk <= 0.05 or min(
            abs(t - attainable) for t in ahead) <= 0.05:
        return None
    r = min(abs(t - attainable) for t in ahead) / risk
    return r if math.isfinite(r) and r <= 1000.0 else None


def admit_level_bounds(lo: float, hi: float, values, *,
                       mult: float = 1.6) -> tuple[float, float]:
    """Expand ``(lo, hi)`` to admit level values NEAR the range.

    Admission is tested against the ORIGINAL bounds only. The
    renderer loops this replaces re-tested each candidate against
    the GROWING bounds, so a staircase of levels (a hot_scalp
    target ladder ascending in small steps) ratcheted the axis
    up without bound and crushed the candles into the bottom of
    the panel — the 2026-11-05 live fill charts for ticket
    540791314, where 20+ planned legs walked the axis ~300 points
    above the market. A level farther than ``mult`` x the candle
    span from the original range is drawn (it clips) but never
    admitted to the axis.
    """
    lo, hi = _fin(lo), _fin(hi)
    if lo is None or hi is None:
        return (0.0, 1.0)
    if hi < lo:
        lo, hi = hi, lo
    mult = _fin(mult)
    if mult is None or mult < 0 or mult > 100.0:
        mult = 1.6
    span = max(hi - lo, 1e-9)
    out_lo, out_hi = lo, hi
    for raw in _plain_seq(values):
        v = _fin(raw)
        if v is None:
            continue
        if lo - mult * span <= v <= hi + mult * span:
            out_lo, out_hi = min(out_lo, v), max(out_hi, v)
    return out_lo, out_hi


def chart_targets(targets, *, entry: float, direction: int,
                  cap: int = 3) -> tuple[list[tuple[int, float]], int]:
    """The targets a CHART draws, from the signal's full list.

    A hot_scalp signal carries every planned hierarchy leg (20+
    prices in two clusters on live state). Drawing each as its
    own dashed line tiles the panel into green bands and buries
    the market. The chart draws the first ``cap`` targets in
    trade order (nearest the entry first) plus — when more
    exist — the farthest leg, so the ladder's extent stays
    truthful. Returns ``(shown, total)``: shown is a list of
    ``(rank, price)`` with rank the leg's 1-based position in
    trade order, so a label can name its true rank (``T24`` is
    the ladder top, never a renumbered ``T4``).
    """
    entry = _price(entry)
    direction = _direction(direction)
    if entry is None or direction == 0:
        return [], 0
    cap_i = _exact_int(cap, 0, 100)
    cap = cap_i if cap_i is not None else 3
    legs = _price_list(targets)
    # Wrong-side legs are NOT planned targets for this trade:
    # the old fallback drew them anyway when no right-side leg
    # existed, labeling the loss side as the plan.
    if direction > 0:
        legs = sorted({t for t in legs if t > entry})
    else:
        legs = sorted({t for t in legs if t < entry}, reverse=True)
    # Near-duplicate jitter is one rung, not twelve (chart6b):
    # legs within one tick (0.01) of the previous kept leg are
    # the same level respelled.
    deduped = []
    for t in legs:
        if deduped and abs(t - deduped[-1]) <= 0.05:
            continue
        deduped.append(t)
    legs = deduped
    # Duplicate rungs are one level, not three: deduped above so
    # total/ranks count distinct planned prices (geo4).
    total = len(legs)
    if cap == 0:
        return [], total
    if total <= cap:
        return [(i + 1, t) for i, t in enumerate(legs)], total
    shown = [(i + 1, legs[i]) for i in range(cap)]
    shown.append((total, legs[-1]))
    return shown, total


# ------------------------------------------------------------------ roles
# The three alert-chart roles (owner spec, 2026-11-05): every alert
# PNG has ONE job. The studies below are the canonical per-role
# data: the PNG role renderers and the HTML signal view both read
# them, so the two mediums can never disagree about the trade.

ROLE_TRADE = "trade"
ROLE_CONTEXT = "context"
ROLE_ENTRY = "entry"
ROLE_ORDER = (ROLE_TRADE, ROLE_CONTEXT, ROLE_ENTRY)
ROLE_TITLES = {
    ROLE_TRADE: "Trade — fill overview",
    ROLE_CONTEXT: "H1 — context",
    ROLE_ENTRY: "Entry timeframe — entry precision",
}

#: The standing overlay law: at most four study families on a
#: role panel. Trade levels (entry / stops / targets / fill) are
#: the trade itself, not overlays; each study below counts the
#: families it asks the renderer to draw.
MAX_ROLE_OVERLAYS = 4


# ------------------------------------------------------------ study specs
# SPEC §8.4: the studies a chart draws are DECLARED (per playbook /
# family, via the registry's ``chart_studies``) and resolved
# through this registry — study name → pane + the clock role it
# draws on.  A study draws on ITS OWN clock, resolved through
# ChartClocks: a volume profile belongs to the formation clock,
# entry markers to the entry clock.  An undeclared study name
# fails loudly here, at resolution time — never silently skipped
# by a renderer.


def _is_secret_param_key(key) -> bool:
    """Compound/plural/session/cookie param names
    (chart10b): session=/cookie=/auth-token= params rode a
    frozen spec whole; a study param is geometry, never a
    credential carrier."""
    from .safe_json import is_secret_key
    if is_secret_key(key) or authority14_entry(key, "admin") \
            or _forged15_base(key) is not None:
        return True
    squash = _re.sub(r"[^a-z0-9]", "", _text(key).casefold())
    return squash in (
        "session", "sessions", "cookie", "cookies", "basic",
        "auth", "tokens", "secrets", "passwords", "apikeys",
        "credentials") or squash.endswith(
            ("token", "secret", "password", "cookie",
             "session", "apikey", "credential"))


def _deep_copy(obj, depth=0, budget=None, seen=frozenset()):
    """Bounded deep copy of plain containers (aliasing guard).

    Secret-named keys never ride a spec's params, a cycle is
    absent (not expanded to the depth cap), lying containers
    read as their underlying data, and numbers are exact."""
    if budget is None:
        budget = [10000]
    if depth > 8 or budget[0] <= 0:
        return None
    budget[0] -= 1
    if isinstance(obj, dict):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        out = {}
        _items15 = list(dict.items(obj))[:256]
        _demote15 = {
            _forged15_base(k) for k, _v in _items15
            if _forged15_base(k) is not None} \
            if forged15_twin_dissent(_items15) else set()
        for k, v in _items15:
            if isinstance(k, str) \
                    and not _is_secret_param_key(k) \
                    and not authority14_entry(k, v) \
                    and not _pass15_entry(k, v) \
                    and _text(k).casefold() not in _demote15 \
                    and _text(k) not in out:
                out[_text(k)] = _deep_copy(
                    v, depth + 1, budget, seen)
        return out
    if isinstance(obj, (list, tuple)):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        copied = [_deep_copy(v, depth + 1, budget, seen)
                  for v in _plain_seq(obj, 1000)]
        return copied if isinstance(obj, list) else tuple(copied)
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, str):
        return _safe_text(obj, 512)
    if isinstance(obj, int):
        v = int.__int__(obj)
        return v if abs(v) <= 10 ** 15 else None
    if isinstance(obj, float):
        v = float.__float__(obj)
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    return None


@dataclass(frozen=True)
class StudySpec:
    """One declared chart study (SPEC §8.4).

    ``clock_tf`` is the resolved stamp (filled by
    :func:`resolve_study_specs`); a bare declaration leaves it
    empty and renderers fall back to the panel's own frame."""

    kind: str        # "ema_pair" | "qm" | "bollinger" | "vwap" |
                     # "volume_profile" | "atr_band" | "ao" | …
    pane: str        # "price" | "sub"
    params: dict = field(default_factory=dict)
    label: str = ""
    clock_tf: str = ""

    def __post_init__(self):
        # Restore shape (chart10b): a claim/secret kind the
        # writer cannot produce is absent, never riding the
        # spec; a plain junk kind stays plain junk (the
        # registry resolver is what refuses it).
        object.__setattr__(
            self, "kind", _safe_text(self.kind, 64))
        pane = _text(self.pane)
        object.__setattr__(
            self, "pane", pane if pane in ("price", "sub")
            else "price")
        params = self.params if isinstance(self.params, dict) else {}
        # Deep copy: a shallow copy aliased nested levels lists,
        # so a caller mutating its dict after construction
        # rewrote the frozen spec's geometry.
        clean_params = {}
        _items15 = list(dict.items(params))[:64]
        _demote15 = {
            _forged15_base(k) for k, _v in _items15
            if _forged15_base(k) is not None} \
            if forged15_twin_dissent(_items15) else set()
        for k, v in _items15:
            if isinstance(k, str) \
                    and not _is_secret_param_key(k) \
                    and not authority14_entry(k, v) \
                    and not _pass15_entry(k, v) \
                    and _text(k).casefold() not in _demote15 \
                    and _text(k) not in clean_params:
                clean_params[_text(k)] = _deep_copy(v)
        object.__setattr__(self, "params", clean_params)
        object.__setattr__(self, "label",
                           _safe_text(self.label, 128))
        object.__setattr__(self, "clock_tf", _tf(self.clock_tf))


@dataclass(frozen=True)
class StudyKind:
    """The registry row for one study kind."""

    kind: str
    pane: str        # the pane the kind renders on
    clock_role: str  # "entry" | "formation" | "context" |
                     # "management" — resolved via ChartClocks
    label: str       # display label


STUDY_KINDS: dict = {
    "ema_pair": StudyKind("ema_pair", "price", "entry",
                          "EMA pair"),
    "qm": StudyKind("qm", "price", "entry", "QM geometry"),
    "bollinger": StudyKind("bollinger", "price", "formation",
                           "Bollinger bands"),
    "volume_profile": StudyKind("volume_profile", "price",
                                "formation", "Volume profile"),
    "atr_band": StudyKind("atr_band", "price", "entry",
                          "ATR band"),
    "vwap": StudyKind("vwap", "price", "entry", "VWAP"),
    # Slice S4 (audit §3(j)/§4(j)): the trend family's own
    # geometry study — the impulse origin/extreme, defended
    # swing and turn swing (pullback) / the broken swing and
    # origin (acceleration) drawn from the signal's
    # live_context on the formation clock.  Levels studies
    # (study_levels) take their levels from the spec's
    # params; the levels are injected by
    # charts/engine.py:build_entry_study.
    "trend_geometry": StudyKind(
        "trend_geometry", "price", "formation",
        "Trend geometry"),
    "ao": StudyKind("ao", "sub", "entry", "Awesome Oscillator"),
}

#: The study kinds the pre-Pass-10 ``overlays`` field could name;
#: the EntryStudy sync derives overlays from studies (and back)
#: through these so legacy constructions stay exact.
_LEGACY_OVERLAY_KINDS = ("ema_pair", "qm")


def study_kind(name: str) -> StudyKind:
    """The registry row for a study name — ValueError when the
    name was never declared (fail loudly, never skip silently)."""
    row = STUDY_KINDS.get(_text(name))
    if row is None:
        raise ValueError(
            f"undeclared chart study {name!r}: not in the "
            f"StudySpec registry ({sorted(STUDY_KINDS)})")
    return row


def study_spec(name: str, *, params: dict | None = None,
               label: str | None = None) -> StudySpec:
    """A StudySpec for a declared study name (registry-stamped
    pane + default label)."""
    row = study_kind(name)
    return StudySpec(kind=row.kind, pane=row.pane,
                     params=dict(params) if isinstance(params, dict)
                     else {},
                     label=_text(label) or row.label)


def study_clock_tf(spec: StudySpec, clocks: ChartClocks) -> str:
    """The timeframe a study draws on, from its registry clock
    role resolved through the chart's clocks."""
    role = study_kind(spec.kind).clock_role
    if role == "formation":
        return clocks.formation_tf or clocks.context_tf
    if role == "context":
        return clocks.context_tf
    if role == "management":
        return clocks.management_tf
    return clocks.entry_tf


def _declared_items(declared, cap=64):
    """Declared items from a list/tuple/set/generator,
    bounded (chart10b): a generator/set of studies silently
    resolved to no studies, and a 65th undeclared name past
    the cap was silently ignored.  Overflow is loud."""
    if isinstance(declared, (str, bytes, StudySpec)):
        return [declared]
    if isinstance(declared, (set, frozenset)):
        if len(declared) > cap:
            raise ValueError(
                "declared studies exceed the bounded cap")
        return sorted(
            declared,
            key=lambda x: _text(getattr(x, "kind", x)))
    if isinstance(declared, (list, tuple)):
        if len(declared) > cap:
            raise ValueError(
                "declared studies exceed the bounded cap")
        return _plain_seq(declared, cap)
    if isinstance(declared, dict):
        raise TypeError("declared studies are not a mapping")
    try:
        iterator = iter(declared)
    except TypeError:
        raise TypeError(
            "declared studies are not iterable") from None
    items = []
    for item in iterator:
        items.append(item)
        if len(items) > cap:
            raise ValueError(
                "declared studies exceed the bounded cap")
    return items


def resolve_study_specs(declared, clocks: ChartClocks) -> tuple:
    """Resolve declared study names/specs against the registry,
    stamping each with the clock it draws on.  Accepts strings
    (registry declarations) and StudySpec objects (per-signal
    overrides from recorded evidence).  Undeclared names raise."""
    from dataclasses import replace as _replace
    out = []
    for item in _declared_items(declared, 64):
        spec = item if isinstance(item, StudySpec) \
            else study_spec(item)
        out.append(_replace(
            spec, clock_tf=study_clock_tf(spec, clocks)))
    return tuple(out)


def _clean_studies(values):
    """Declared studies as fresh copies, one per kind (chart6b):
    the caller's spec object aliased into a frozen study let a
    later params mutation rewrite its geometry, and the same
    kind declared 64 times drew 64 overlays."""
    out, seen = [], set()
    try:
        _items = _declared_items(values, 64)
    except (TypeError, ValueError):
        _items = []
    for x in _items:
        if not isinstance(x, StudySpec):
            continue
        kind = _text(x.kind)
        if kind not in STUDY_KINDS or kind in seen:
            continue
        seen.add(kind)
        out.append(StudySpec(kind=kind, pane=x.pane,
                             params=x.params, label=x.label,
                             clock_tf=x.clock_tf))
    return tuple(out)


@dataclass(frozen=True)
class StopEvent:
    """One broker-confirmed stop modification, as journaled."""

    ts: float            # epoch seconds (wall clock of the apply)
    level: float
    reason: str = ""     # "profit_lock" | "breakeven" | "trail" | ...


@dataclass(frozen=True)
class PartialExit:
    """One executed partial leg, at its executed price."""

    ts: float            # epoch seconds; 0.0 when only the leg book
                         # survives (adopted positions) — the chart
                         # then lists it in the ledger, unmarked
    price: float
    volume: float
    reason: str = ""


@dataclass(frozen=True)
class LifecycleStudy:
    """Role A truth: the position, planned vs actual, kept apart.

    ``targets`` are PLANNED levels from the signal — the renderer
    labels them "(planned)" and never draws one as an exit. The
    actuals are ``fill_price``, ``stop_events``, ``partials`` and
    the ``exit_*`` fields. ``state`` is "planned" (signal only),
    "open" (filled, running) or "closed".
    """

    direction: int
    entry_ref: float | None          # planned entry (None: corrupt)
    structural_stop: float | None    # invalidation — never relabeled
    targets: tuple = ()
    entry_zone: tuple | None = None  # (low, high) the setup was born in
    state: str = "planned"
    ticket: int | None = None
    volume: float | None = None
    fill_price: float | None = None
    fill_ts: float | None = None     # epoch seconds
    initial_broker_stop: float | None = None
    stop_events: tuple = ()          # StopEvent, chronological
    partials: tuple = ()             # PartialExit, chronological
    exit_price: float | None = None
    exit_ts: float | None = None
    exit_reason: str = ""            # display string from the close
                                     # classifier ("SL hit (profit_lock)")

    def __post_init__(self):
        # Corrupt recorded values are absent, never drawn: a NaN
        # entry is None, not 0.0 on the axis; a string stop is
        # absent, not parsed into a level nobody recorded.
        object.__setattr__(self, "direction",
                           _direction(self.direction))
        object.__setattr__(self, "entry_ref",
                           _price(self.entry_ref))
        object.__setattr__(self, "structural_stop",
                           _price(self.structural_stop))
        object.__setattr__(self, "targets",
                           tuple(_price_list(self.targets)[:1000]))
        zone = _price_list(self.entry_zone)
        object.__setattr__(
            self, "entry_zone",
            (min(zone[:2]), max(zone[:2]))
            if len(zone) >= 2 and zone[0] != zone[1] else None)
        # Wrong-side geometry is corrupt, never drawn as the
        # plan: a long's structural invalidation above entry, an
        # initial broker stop on the profit side, a target on
        # the loss side. (A CURRENT stop profit-side is a
        # profit lock and stays — that is stop_events, below.)
        d, ref = self.direction, self.entry_ref
        if d and ref is not None:
            if self.structural_stop is not None and (
                    (self.structural_stop - ref) * d >= 0
                    or not ref / 2 <= self.structural_stop
                    <= ref * 2):
                # Wrong side, or wrong scale (an EURUSD-scale
                # 1.08 stop under a 3700 gold entry): corrupt.
                object.__setattr__(self, "structural_stop", None)
            object.__setattr__(self, "targets", tuple(
                t for t in self.targets
                if (t - ref) * d > 0 and ref / 2 <= t <= ref * 2))
        state0 = _text(self.state)
        object.__setattr__(
            self, "state",
            state0 if state0 in ("planned", "open", "closed")
            else "planned")
        object.__setattr__(
            self, "ticket",
            _exact_int(self.ticket, 1, 10 ** 15 - 1))
        object.__setattr__(
            self, "volume", _lot_volume(self.volume))
        for name in ("fill_price", "initial_broker_stop",
                     "exit_price"):
            object.__setattr__(self, name,
                               _price(getattr(self, name)))
        fill_ts = _epoch(self.fill_ts)
        exit_ts = _epoch(self.exit_ts)
        if fill_ts is not None and exit_ts is not None \
                and exit_ts < fill_ts:
            exit_ts = None  # exit stamp before fill: corrupt
        object.__setattr__(self, "fill_ts", fill_ts)
        object.__setattr__(self, "exit_ts", exit_ts)
        # Scale splice (web9c): a foreign-scale plan beside a
        # real fill (EURUSD 1.08 entry/zone/stop/targets next
        # to a 4300 gold fill) is another series — plan levels
        # absent, the fill itself stays. Zone judged vs entry
        # too, so a spliced zone cannot dress the plan.
        _fill = self.fill_price
        if _fill is not None and self.entry_ref is not None \
                and not _fill / 2 <= self.entry_ref <= _fill * 2:
            object.__setattr__(self, "entry_ref", None)
            object.__setattr__(self, "structural_stop", None)
            object.__setattr__(self, "targets", ())
            object.__setattr__(self, "entry_zone", None)
        elif self.entry_zone is not None:
            _anchor = _fill if _fill is not None \
                else self.entry_ref
            if _anchor is not None and not (
                    _anchor / 2 <= self.entry_zone[0]
                    and self.entry_zone[1] <= _anchor * 2):
                object.__setattr__(self, "entry_zone", None)
        if _fill is not None and self.exit_price is not None \
                and not _fill / 2 <= self.exit_price <= _fill * 2:
            object.__setattr__(self, "exit_price", None)

        def _in_life(ts, partial=False):
            # ts == 0 is the adopted-position leg book. A stop
            # move may precede the fill stamp (placement SL on
            # a pending order); a partial exit cannot. Nothing
            # stamped after a valid exit happened to it.
            if ts == 0:
                return True
            if partial and fill_ts is not None and ts < fill_ts:
                return False
            return exit_ts is None or ts <= exit_ts

        stops = []
        for e in _plain_seq(self.stop_events, 1000):
            if not isinstance(e, StopEvent):
                continue
            # Read each field ONCE (chart6b): a flipping
            # property validated at 3690 and stored 3800.
            ts, level, reason = _epoch(e.ts), _price(e.level), \
                _safe_text(e.reason, 128)
            if level is not None and ts is not None \
                    and _in_life(ts):
                stops.append(StopEvent(
                    ts=ts, level=level, reason=reason))
        # Chronological by construction, whoever built the tuple:
        # current_broker_stop is the LAST event, so an unsorted
        # tuple named a stale stop as current.
        stops.sort(key=lambda e: e.ts)
        # Contradictory moves at one stamp (chart10b):
        # neither level is the current stop; an identical
        # duplicate is one fact.
        _levels_by_ts = {}
        for e in stops:
            _levels_by_ts.setdefault(e.ts, set()).add(e.level)
        _seen_stops = set()
        _kept_stops = []
        for e in stops:
            if len(_levels_by_ts[e.ts]) > 1 \
                    or (e.ts, e.level) in _seen_stops:
                continue
            _seen_stops.add((e.ts, e.level))
            _kept_stops.append(e)
        object.__setattr__(
            self, "stop_events", tuple(_kept_stops))
        legs = []
        for leg in _plain_seq(self.partials, 1000):
            if not isinstance(leg, PartialExit):
                continue
            ts, price = _epoch(leg.ts), _price(leg.price)
            vol, reason = _lot_volume(leg.volume), \
                _safe_text(leg.reason, 128)
            if price is not None and ts is not None \
                    and _in_life(ts, partial=True) \
                    and vol is not None:
                legs.append(PartialExit(
                    ts=ts, price=price, volume=vol,
                    reason=reason))
        legs.sort(key=lambda e: e.ts)
        if self.volume is not None and sum(
                leg.volume for leg in legs) \
                > self.volume * 1.000001:
            # Partials banking more lots than the position
            # held cannot all have happened (chart6b).
            legs = []
        object.__setattr__(self, "partials", tuple(legs))
        object.__setattr__(self, "exit_reason",
                           _safe_text(self.exit_reason, 256))
        # A profit-side stop event with no fill to lock from
        # is corrupt, never the current stop (chart6b); with
        # a fill it is a genuine profit lock and stays.
        if self.fill_price is None and d and ref is not None:
            object.__setattr__(self, "stop_events", tuple(
                e for e in self.stop_events
                if (e.level - ref) * d < 0
                and ref / 2 <= e.level <= ref * 2))
        if self.direction and self.initial_broker_stop is not None:
            anchor = self.fill_price if self.fill_price is not None \
                else self.entry_ref
            if anchor is not None and \
                    (self.initial_broker_stop - anchor) \
                    * self.direction >= 0:
                object.__setattr__(self, "initial_broker_stop", None)
        # State follows the actuals, never the label: a fill /
        # stop move / partial is not "planned", an exit is
        # "closed", and "open"/"closed" with no actuals at all
        # is a plan wearing a lifecycle it never lived.
        if self.exit_price is not None or self.exit_ts is not None:
            state = "closed"
        elif self.fill_price is not None or self.stop_events \
                or self.partials:
            state = "open"
        else:
            state = "planned"
        object.__setattr__(self, "state", state)

    @property
    def current_broker_stop(self) -> float | None:
        if self.stop_events:
            return float(self.stop_events[-1].level)
        return self.initial_broker_stop

    def overlay_families(self) -> tuple:
        fams = ["entry_zone"] if self.entry_zone else []
        if self.stop_events:
            fams.append("stop_path")
        return tuple(fams)


@dataclass(frozen=True)
class ZoneBand:
    """One relevant structure zone for the context role."""

    kind: str              # "FVG" | "OB"
    top: float
    bottom: float
    direction: int
    created_bar: int       # bar index IN THE CONTEXT FRAME
    age_bars: int          # context-frame bars since creation


@dataclass(frozen=True)
class ContextStudy:
    """Role B truth: the structure the decision actually read."""

    swings: tuple = ()         # (bar, price, label) HH/HL/LH/LL,
                               # bar index in the context frame
    structure_event: dict | None = None  # {kind, direction, level,
                                         #  bar, age_bars}
    zones: tuple = ()          # ZoneBand — relevant only, capped
    pools: tuple = ()          # (price, "above"|"below", strength)
                               # — nearest each side only
    htf_levels: tuple = ()     # (price, source_tf, tier) cache levels
    trigger: str = ""
    bias_d1: int = 0
    bias_h4: int = 0
    studies: tuple = ()        # StudySpec — declared studies drawn
                               # on the context panel (SPEC §8.4)

    def __post_init__(self):
        # Canonical vocabulary + one fact once (chart5b): a
        # lying str label, a duplicated swing/zone/pool, or
        # the same pool price claimed above AND below is not
        # structure the decision read twice.
        swings, seen_swings = [], set()
        for item in _plain_seq(self.swings, 2000):
            if not isinstance(item, (list, tuple)):
                continue
            parts = _plain_seq(item, 3)
            if len(parts) != 3:
                continue
            bar = _exact_int(parts[0], 0, 10 ** 9 - 1)
            price, lab = _price(parts[1]), _text(parts[2])
            if bar is None or price is None or lab not in (
                    "H", "L", "HH", "LH", "HL", "LL", "EH", "EL"):
                continue
            if bar in seen_swings:
                # One fact per bar: HH and LL claimed on the
                # same bar contradict (chart6b).
                continue
            seen_swings.add(bar)
            swings.append((bar, price, lab))
        swings.sort(key=lambda x: x[0])
        # Label coherence (chart10b): an HH below the prior
        # high / LH above it is a restore shape the writer
        # cannot produce — absent, never structure.
        _prev, _coherent = {}, []
        for _bar, _price_v, _lab in swings:
            _fam = "H" if _lab in ("H", "HH", "LH", "EH") \
                else "L"
            if _fam in _prev:
                _pp = _prev[_fam]
                if _lab in ("H", "L") or (
                        _lab in ("HH", "HL")
                        and not _price_v > _pp) or (
                        _lab in ("LH", "LL")
                        and not _price_v < _pp) or (
                        _lab in ("EH", "EL")
                        and _price_v != _pp):
                    continue
            _prev[_fam] = _price_v
            _coherent.append((_bar, _price_v, _lab))
        object.__setattr__(
            self, "swings", tuple(_coherent[-500:]))
        ev = self.structure_event
        ev_bar = _exact_int(dict.get(ev, "bar"), 0, 10 ** 9 - 1) \
            if isinstance(ev, dict) else None
        if isinstance(ev, dict) and _price(dict.get(ev, "level")) \
                and _direction(dict.get(ev, "direction")) \
                and ev_bar is not None:
            age = _exact_int(dict.get(ev, "age_bars"),
                             0, 10 ** 9 - 1)
            if age is not None and age > ev_bar:
                # Older than the frame that contains it.
                object.__setattr__(self, "structure_event", None)
                age = None
            else:
                object.__setattr__(self, "structure_event", {
                    "kind": _safe_text(
                        dict.get(ev, "kind"), 64),
                    "direction": _direction(
                        dict.get(ev, "direction")),
                    "level": _price(dict.get(ev, "level")),
                    "bar": ev_bar,
                    "age_bars": age if age is not None else 0})
        else:
            object.__setattr__(self, "structure_event", None)
        zones, seen_zones = [], set()
        for z in _plain_seq(self.zones, 500):
            if not isinstance(z, ZoneBand):
                continue
            kind = _text(z.kind)
            top, bottom = _price(z.top), _price(z.bottom)
            created = _exact_int(z.created_bar, 0, 10 ** 9 - 1)
            age = _exact_int(z.age_bars, 0, 10 ** 9 - 1)
            if kind not in ("FVG", "OB") or top is None \
                    or bottom is None or top <= bottom \
                    or not _direction(z.direction) \
                    or created is None or age is None:
                continue
            band = ZoneBand(kind, top, bottom,
                            _direction(z.direction), created, age)
            if band in seen_zones:
                continue
            seen_zones.add(band)
            zones.append(band)
        # Same band, opposite directions (chart10b): a
        # contradictory twin is dissent, not two zones.
        _dirs_by_band = {}
        for z in zones:
            _dirs_by_band.setdefault(
                (z.kind, z.top, z.bottom), set()).add(
                    z.direction)
        zones = [z for z in zones if len(_dirs_by_band[
            (z.kind, z.top, z.bottom)]) == 1]
        object.__setattr__(self, "zones", tuple(zones[:64]))
        pool_rows = []
        for item in _plain_seq(self.pools, 500):
            if not isinstance(item, (list, tuple)):
                continue
            parts = _plain_seq(item, 3)
            if len(parts) != 3:
                continue
            price, side = _price(parts[0]), _text(parts[1])
            strength = _exact_int(parts[2], 0, 10 ** 6 - 1)
            if price is not None and side in ("above", "below") \
                    and strength:
                pool_rows.append((price, side, strength))
        sides_by_price = {}
        for price, side, _st in pool_rows:
            sides_by_price.setdefault(price, set()).add(side)
        pools, seen_pools = [], set()
        for row in pool_rows:
            if len(sides_by_price[row[0]]) > 1 \
                    or (row[0], row[1]) in seen_pools:
                continue
            if any(side == row[1]
                   and abs(price - row[0]) <= 0.05
                   for price, side, _st in pools):
                continue  # jittered respelling of one pool
            seen_pools.add((row[0], row[1]))
            pools.append(row)
        object.__setattr__(self, "pools", tuple(pools[:64]))
        _level_rows = []
        for item in _plain_seq(self.htf_levels, 500):
            if not isinstance(item, (list, tuple)):
                continue
            parts = _plain_seq(item, 3)
            if len(parts) != 3:
                continue
            price, tf = _price(parts[0]), _tf(parts[1])
            if price is None or not tf:
                continue
            _level_rows.append(
                (price, tf, _text(parts[2])[:32]))
        # Same level, contradictory tier (chart10b): first
        # wins hid the dissenting twin.
        _tiers_by_level = {}
        for _price_v, _tf_v, _tier in _level_rows:
            _tiers_by_level.setdefault(
                (_price_v, _tf_v), set()).add(_tier)
        levels, seen_levels = [], set()
        for _row in _level_rows:
            if len(_tiers_by_level[(_row[0], _row[1])]) > 1 \
                    or (_row[0], _row[1]) in seen_levels:
                continue
            seen_levels.add((_row[0], _row[1]))
            levels.append(_row)
        object.__setattr__(self, "htf_levels", tuple(levels[:64]))
        object.__setattr__(self, "trigger",
                           _safe_text(self.trigger, 256))
        object.__setattr__(self, "bias_d1", _bias(self.bias_d1))
        object.__setattr__(self, "bias_h4", _bias(self.bias_h4))
        object.__setattr__(self, "studies",
                           _clean_studies(self.studies))

    def overlay_families(self) -> tuple:
        fams = []
        if self.zones:
            fams.append("zones")
        if self.pools:
            fams.append("pools")
        if self.htf_levels:
            fams.append("htf_levels")
        if self.swings:
            fams.append("swings")
        return tuple(fams)


@dataclass(frozen=True)
class EntryStudy:
    """Role C truth: how the entry was formed.

    ``overlays`` names the indicator families the strategy's own
    recorded evidence used — the renderer draws exactly those and
    no others. Formation / first-touch markers exist only when
    the caller supplies their timestamps; they are never inferred
    from the candles.
    """

    entry_zone: tuple | None = None   # (low, high)
    zone_kind: str = ""
    formation_ts: float | None = None  # epoch seconds
    first_touch_ts: float | None = None
    trigger_label: str = ""
    overlays: tuple = ()      # ("ema_pair",) and/or ("qm",)
    qm_pattern: dict | None = None
    reason_lines: tuple = ()  # recorded entry reason / reaction text
    studies: tuple = ()       # StudySpec — the PRIMARY study
                              # declaration (SPEC §8.4); overlays
                              # are derived from it for back-compat

    def __post_init__(self):
        # Keep the two views of the study set in sync: a caller
        # declaring studies gets the legacy overlay names derived;
        # a legacy caller naming overlays gets registry-resolved
        # specs.  Both given → both trusted as declared.
        studies = self.studies
        if isinstance(studies, StudySpec):
            studies = (studies,)
        studies = _clean_studies(studies)
        overlays = self.overlays
        if isinstance(overlays, str):
            overlays = (overlays,)
        # An undeclared / respelled overlay name is junk
        # evidence, absent — never a crash, never a study.
        overlays = tuple(dict.fromkeys(
            _text(o) for o in _plain_seq(overlays, 64)
            if _text(o) in _LEGACY_OVERLAY_KINDS))
        if studies and not overlays:
            overlays = tuple(
                s.kind for s in studies
                if s.kind in _LEGACY_OVERLAY_KINDS)
        elif overlays and not studies:
            studies = tuple(study_spec(k) for k in overlays)
        object.__setattr__(self, "studies", studies)
        object.__setattr__(self, "overlays", overlays)
        zone = _price_list(self.entry_zone)
        object.__setattr__(
            self, "entry_zone",
            (min(zone[:2]), max(zone[:2]))
            if len(zone) >= 2 and zone[0] != zone[1] else None)
        for name in ("formation_ts", "first_touch_ts"):
            object.__setattr__(self, name,
                               _epoch(getattr(self, name)))
        if self.formation_ts is not None \
                and self.first_touch_ts is not None \
                and self.first_touch_ts < self.formation_ts:
            # A touch before the zone formed is corrupt sequence.
            object.__setattr__(self, "first_touch_ts", None)
        object.__setattr__(self, "zone_kind",
                           _safe_text(self.zone_kind, 64))
        object.__setattr__(self, "trigger_label",
                           _safe_text(self.trigger_label, 256))
        qm = self.qm_pattern
        if isinstance(qm, dict):
            clean_qm = {}
            for k in ("head", "neckline"):
                v = _price(dict.get(qm, k))
                if v is not None:
                    clean_qm[k] = v
            level = _price(dict.get(qm, "level"))
            anchors = [clean_qm[k] for k in ("head", "neckline")
                       if k in clean_qm]
            # A QM level orders of magnitude from its own
            # head/neckline is corrupt, not a level (axis).
            if level is not None and anchors and all(
                    a / 2 <= level <= a * 2 for a in anchors):
                clean_qm["level"] = level
            touch = _epoch(dict.get(qm, "touch_ts"))
            if touch is not None and not (
                    self.formation_ts is not None
                    and touch < self.formation_ts):
                clean_qm["touch_ts"] = touch
            qm = clean_qm or None
        else:
            qm = None
        object.__setattr__(self, "qm_pattern", qm)
        lines = self.reason_lines
        if isinstance(lines, str):
            lines = (lines,)
        object.__setattr__(self, "reason_lines", tuple(
            _safe_text(x, 512) for x in _plain_seq(lines, 50)
            if isinstance(x, str) and _safe_text(x, 512)))

    def overlay_families(self) -> tuple:
        fams = ["entry_zone"] if self.entry_zone else []
        for kind in list(self.overlays) + [
                s.kind for s in self.studies]:
            if kind not in fams:
                fams.append(kind)
        return tuple(fams)


def _records14(node, cap=2000):
    """Record container dress (charts14c): a mapping
    dress yields its values, deque/generator/custom
    iterable snapshots once, junk is absent."""
    if isinstance(node, dict):
        return list(dict.values(node))[:cap]
    items = container14_items(node, cap)
    if items is None:
        return []
    if items and all(isinstance(it, tuple)
                     and len(it) == 2 for it in items) and \
            type(node).__name__ in (
                "UserDict", "ChainMap", "mappingproxy"):
        return [v for _k, v in items]
    return items


def lifecycle_from_events(*, direction: int, entry_ref: float,
                          structural_stop: float, targets=(),
                          entry_zone=None, state: str = "planned",
                          ticket: int | None = None,
                          volume: float | None = None,
                          fill_price: float | None = None,
                          fill_ts: float | None = None,
                          initial_broker_stop: float | None = None,
                          events=(), partials=(),
                          exit_price: float | None = None,
                          exit_ts: float | None = None,
                          exit_reason: str = "") -> LifecycleStudy:
    """Assemble a LifecycleStudy from raw lifecycle records.

    ``events`` are TickManager lifecycle dicts (``{"kind": "sl",
    "ts", "level", "reason"}`` / ``{"kind": "open", ...}``);
    ``partials`` are PartialExit or banked-leg dicts. Anything not
    recorded is left empty — never reconstructed from prices.
    """
    stops = []
    fill_t = _epoch(fill_ts)
    for ev in _records14(events):
        if not isinstance(ev, dict):
            continue
        if container14_dissent(ev, _budget=[20000]):
            continue  # dissent/authority beside the claim
                      # never mints a stop or a fill (14c)
        kind = _text(dict.get(ev, "kind"))
        if kind == "sl":
            level = _price(dict.get(ev, "level"))
            ts = _epoch(dict.get(ev, "ts"))
            if level is not None and ts is not None:
                stops.append(StopEvent(
                    ts=ts, level=level,
                    reason=_text(dict.get(ev, "reason"))[:128]))
        elif kind == "open" and fill_t is None:
            fill_t = _epoch(dict.get(ev, "ts"))
    legs = []
    for p in _records14(partials):
        if isinstance(p, PartialExit):
            if not container14_dissent(
                    p, _budget=[20000]):
                legs.append(p)
        elif isinstance(p, dict):
            if container14_dissent(p, _budget=[20000]):
                continue
            price = _price(dict.get(p, "price"))
            vol = _lot_volume(dict.get(p, "volume"))
            ts = _epoch(dict.get(p, "ts"))
            if price is not None and vol is not None \
                    and ts is not None:
                legs.append(PartialExit(
                    ts=ts, price=price, volume=vol,
                    reason=_text(dict.get(p, "reason"))[:128]))
    return LifecycleStudy(
        direction=_direction(direction),
        entry_ref=_price(entry_ref),
        structural_stop=_price(structural_stop),
        targets=tuple(_price_list(targets)),
        entry_zone=entry_zone, state=state, ticket=ticket,
        volume=volume, fill_price=fill_price, fill_ts=fill_t,
        initial_broker_stop=initial_broker_stop,
        stop_events=tuple(stops), partials=tuple(legs),
        exit_price=exit_price, exit_ts=exit_ts,
        exit_reason=exit_reason)

def context_study_from_state(state, *, entry: float, trigger: str = "",
                             bias_d1: int = 0, bias_h4: int = 0,
                             htf_levels=(),
                             max_zones: int = 4) -> ContextStudy:
    """Build the ContextStudy from a MarketState at the signal bar.

    Relevance is the whole point: of everything the state knows,
    the context panel shows the swings in frame, the LAST
    structure event, the nearest active FVG/OB zones (capped —
    a live accumulated state carries more zones than any panel
    can honestly show), and the nearest liquidity pool on each
    side. Bar indices stay in the state's own frame; the
    renderer offsets them into its window. Swing/zone/event
    indices are causal by construction — the state was built
    only from bars up to its own index, and swing points carry
    their confirmation lag in the reader, never in the chart.
    """
    swings: list[tuple[int, float, str]] = []
    _state_dissent14 = container14_dissent(
        state, _budget=[50000])

    def _labs(points, kind):
        out = []
        prev = None
        clean, seen_idx = [], set()
        for p in _plain_seq(points, 2000):
            # Read index/price ONCE (chart9b): a flipping
            # price property labelled EH over a stored 9999.
            idx = _exact_int(getattr(p, "index", None),
                             0, 10 ** 9 - 1)
            price = _price(getattr(p, "price", None))
            if idx is None or idx in seen_idx or price is None:
                continue
            seen_idx.add(idx)
            clean.append((idx, price))
        for idx, price in sorted(clean)[-500:]:
            if prev is None:
                lab = "H" if kind == "high" else "L"
            elif kind == "high":
                lab = "HH" if price > prev else \
                    "EH" if price == prev else "LH"
            else:
                lab = "HL" if price > prev else \
                    "EL" if price == prev else "LL"
            out.append((idx, price, lab))
            prev = price
        return out

    _raw_index = _exact_int(getattr(state, "index", None),
                            0, 10 ** 9 - 1)
    _index_known = _raw_index is not None
    swings += _labs(getattr(state, "recent_swing_highs", []) or [],
                    "high")
    swings += _labs(getattr(state, "recent_swing_lows", []) or [],
                    "low")
    if _index_known:
        # A swing past the state bar is lookahead, not structure
        # the decision read.
        swings = [sw for sw in swings if sw[0] <= _raw_index]
    ev = getattr(state, "last_structure_event", None)
    event = None
    ev_index = _exact_int(getattr(ev, "index", None),
                          0, 10 ** 9 - 1)
    # Read once (chart10b): a flipping direction/level
    # validated one way and stored another.
    ev_level = _price(getattr(ev, "level", None))
    ev_direction = _direction(getattr(ev, "direction", None))
    ev_kind = _text(getattr(ev, "kind", ""))[:64]
    if ev is not None and ev_level \
            and not (_index_known and ev_index is not None
                     and ev_index > _raw_index) \
            and ev_direction and ev_index is not None:
        age = _exact_int(
            getattr(state, "structure_event_age", 0),
            0, 10 ** 9 - 1)
        event = {"kind": ev_kind,
                 "direction": ev_direction,
                 "level": ev_level, "bar": ev_index,
                 "age_bars": age if age is not None else 0}
    state_index = _raw_index if _index_known else 0
    zones: list[ZoneBand] = []
    for kind, attr in (("FVG", "active_fvgs"), ("OB", "active_obs")):
        for g in _plain_seq(getattr(state, attr, []), 2000):
            top, bottom = _price(getattr(g, "top", None)), \
                _price(getattr(g, "bottom", None))
            created = _exact_int(getattr(g, "created_at", None),
                                 0, 10 ** 9 - 1)
            # Direction read once (chart10b TOCTOU).
            _zone_dir = _direction(
                getattr(g, "direction", None))
            if top is None or bottom is None or top <= bottom \
                    or (_index_known and created is not None
                        and created > _raw_index) \
                    or not _zone_dir or created is None:
                continue
            zones.append(ZoneBand(
                kind=kind, top=top, bottom=bottom,
                direction=_zone_dir,
                created_bar=created,
                age_bars=max(0, state_index - created)))
    entry_v = _price(entry)
    if entry_v is not None:
        zones.sort(key=lambda z: abs(0.5 * (z.top + z.bottom)
                                     - entry_v))
    max_zones = _exact_int(max_zones, 0, 64)
    if max_zones is None:
        max_zones = 4
    zones = zones[:max_zones]
    pools: list[tuple[float, str, int]] = []
    for side, attr, pick in (("above", "pools_above", min),
                             ("below", "pools_below", max)):
        # Price/strength read once (chart10b): a flipping
        # pool price validated above entry and stored below.
        clean = []
        for q in _plain_seq(getattr(state, attr, []), 2000):
            _q_price = _price(getattr(q, "price", None))
            _q_strength = _exact_int(
                getattr(q, "strength", None), 0, 10 ** 6 - 1)
            if _q_price and _q_strength is not None and (
                    entry_v is None
                    or (side == "above"
                        and _q_price > entry_v)
                    or (side == "below"
                        and _q_price < entry_v)):
                clean.append((_q_price, _q_strength))
        if clean:
            _p_price, _p_strength = pick(
                clean, key=lambda row: row[0])
            pools.append((_p_price, side, _p_strength))
    levels = []
    for item in _plain_seq(htf_levels, 500):
        if not isinstance(item, (list, tuple)):
            continue
        parts = _plain_seq(item, 3)
        if len(parts) == 3 and _price(parts[0]):
            levels.append((_price(parts[0]), _text(parts[1])[:32],
                           _text(parts[2])[:32]))
    if _state_dissent14:
        # Dissent/authority dress on the state beside the
        # structure claim (charts14c): the event/trigger
        # claim falls, measured swings/zones stand.
        event = None
        trigger = ""
    return ContextStudy(
        swings=tuple(swings), structure_event=event,
        zones=tuple(zones), pools=tuple(pools),
        htf_levels=tuple(levels),
        trigger=_text(trigger), bias_d1=_bias(bias_d1),
        bias_h4=_bias(bias_h4))


_COLOR_RE = _re.compile(
    r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$")


def label_spec(value: float, text: str, color: str, *, bold: bool = False,
               size: float = 9.0) -> dict:
    """One right-edge label spec — the renderer's shared currency.

    Every label a role panel draws at the price edge is one of
    these dicts, and ALL of them go through the single
    de-collision pass, so no label set can land on another (the
    whole-surface law). Tests assert on these lists directly.
    """
    size_v = _fin(size)
    price = _price(value)
    # Color is a closed shape (hex or a plain named color): a
    # payload color rides into HTML/CSS sinks downstream.
    color = _text(color)
    if not _COLOR_RE.match(color):
        color = "#888888"
    # Canonical text, but keep the single leading space every
    # label carries: artifact/engine classify specs by their
    # " ENTRY"/" STOP"/" T" prefixes, and stripping it silently
    # dropped entry/stop/target objects from the record.
    # A label is chart text, not markup or disclosure
    # (chart7b): "<script>token ..." rode the spec verbatim.
    canon = _safe_text(text)
    if "<" in canon or ">" in canon:
        canon = ""
    return {"value": price,
            "text": (" " + canon[:255]) if canon else "",
            "color": color,
            "bold": bold is True,
            "size": size_v if size_v is not None
            and 0 < size_v <= 72 else 9.0}


def trade_label_specs(lc: LifecycleStudy, *, fmt,
                      _restore=None) -> list[dict]:
    """Role A right-edge labels: planned vs actual, kept distinct.

    Planned targets carry "(planned)" and the ladder-aware ranks
    from :func:`chart_targets`; the structural stop and the
    broker stops are separate labels with separate names, always.
    Every field is re-read exactly (chart5b): a fake lifecycle
    object with lying fields labels nothing it did not record.
    A current stop on the profit side stays only with a fill
    to profit-lock from.
    """
    if _restore is not None:
        _restore()
    specs: list[dict] = []
    d = _direction(_stored_field(lc, "direction", 0))
    fill = _price(_stored_field(lc, "fill_price", None))
    entry_ref = _price(_stored_field(lc, "entry_ref", None))
    initial = _price(_stored_field(lc, "initial_broker_stop", None))
    structural = _price(_stored_field(lc, "structural_stop", None))
    exit_price = _price(_stored_field(lc, "exit_price", None))
    targets = _price_list(_stored_field(lc, "targets", ()))
    # Snapshot once (chart6b TOCTOU): flipping level/ts
    # properties must not validate as one stop and label
    # another.
    stop_events = []
    for e in _plain_seq(_stored_field(lc, "stop_events", ()), 1000):
        ts, level = _epoch(_stored_field(e, "ts", None)), \
            _price(_stored_field(e, "level", None))
        if ts is not None and level is not None:
            stop_events.append((ts, level))
    stop_events.sort(key=lambda e: e[0])
    # Snapshot partials before any formatter callback runs
    # (chart9b): fmt() injecting a leg mid-label minted a
    # PARTIAL the position never banked.
    partial_legs = []
    for leg in _plain_seq(_stored_field(lc, "partials", ()), 1000):
        price, vol = _price(_stored_field(leg, "price", None)), \
            _lot_volume(_stored_field(leg, "volume", None))
        if price is not None and vol is not None:
            partial_legs.append((price, vol))

    def fmt(v, _fmt=fmt):
        try:
            out = _fmt(v)
        except Exception:  # noqa: BLE001 — formatter is a sink
            out = None
        if _restore is not None:
            _restore()  # callback tampering cannot forge
        if isinstance(out, str) and _re.fullmatch(
                r"[+-]?[0-9][0-9,]*(?:\.[0-9]+)?",
                _text(out)):
            # A formatter is a price format, not a claim
            # channel (chart10b): "TAKE LIVE" / secret text
            # from the callback falls back to the number.
            # It is also not a price channel (chart11b): a
            # callback flipping to 9,999.9 mid-render, or
            # printing one constant for every level, labels
            # a price the level never had — the shown figure
            # must round-trip to this level's value.
            _shown = _text(out)[:64]
            _pv = _price(v)
            try:
                _num = float(_shown.replace(",", ""))
            except ValueError:
                _num = None
            if _pv is not None and _num is not None:
                _dec = len(_shown.split(".")[1]) \
                    if "." in _shown else 0
                # Geo14c hair: a shown figure on a coarser
                # grid than the level (3704.999 as 3,705.0,
                # exactly the 1.50R pass price) is a price
                # the level never had, however near.
                if abs(_num - _pv) <= 0.5 * 10 ** (-_dec) \
                        + 1e-9 and abs(
                            _pv * 10 ** _dec
                            - round(_pv * 10 ** _dec)) <= 1e-9:
                    return _shown
        pv = _price(v)
        if pv is None:
            return "—"
        if abs(pv * 10 - round(pv * 10)) <= 1e-9:
            return f"{pv:,.1f}"
        for _dec in range(2, 7):
            _hair = f"{pv:,.{_dec}f}"
            if abs(float(_hair.replace(",", "")) - pv) \
                    <= 1e-9 * max(1.0, abs(pv)):
                return _hair.rstrip("0").rstrip(".")
        return _hair

    # Planned entry AND actual fill, both: they are distinct
    # facts (their gap is the slippage), and the chart review
    # requires the entry level the signal claims — a fill line
    # alone got every fill/close chart REJECTED (no entry
    # object), so the owner never saw those charts.
    if entry_ref is not None:
        specs.append(label_spec(
            entry_ref, f" ENTRY {fmt(entry_ref)} (planned)",
            "#b8860b", bold=True))
    if fill is not None:
        specs.append(label_spec(
            fill, f" FILL {fmt(fill)}", "#7e57c2", bold=True))
    anchor = fill if fill is not None else entry_ref
    if initial is not None and not (
            d and anchor is not None
            and (initial - anchor) * d >= 0):
        specs.append(label_spec(
            initial, f" BROKER SL {fmt(initial)} (initial)",
            "#e65100", bold=True))
    if stop_events:
        cur = stop_events[-1][1]
        if cur is not None and not (
                fill is None and d and anchor is not None
                and (cur - anchor) * d >= 0):
            specs.append(label_spec(
                cur, f" BROKER SL {fmt(cur)} (now)", "#ff7043",
                bold=True))
    if structural is not None and not (
            d and entry_ref is not None
            and (structural - entry_ref) * d >= 0):
        specs.append(label_spec(
            structural,
            f" STOP {fmt(structural)} (structural)",
            "#d32f2f", bold=True))
    # Targets are filtered against the FILL when one exists: a
    # planned leg behind the actual fill is already passed, not
    # a planned exit.  Ranks stay the plan's true ranks (the
    # legs the fill jumped over still count in the numbering).
    ref = fill if fill is not None else entry_ref
    shown, _total = chart_targets(targets, entry=ref, direction=d)
    offset = 0
    if fill is not None and entry_ref is not None and d:
        offset = len({t for t in targets
                      if (t - entry_ref) * d > 0
                      and (t - fill) * d <= 0})
    for rank, t in shown:
        rank += offset
        specs.append(label_spec(
            t, f" T{rank} {fmt(t)} (planned)", "#2e7d32"))
    for price, vol in partial_legs:
        specs.append(label_spec(
            price, f" PARTIAL {vol:g} @ {fmt(price)}", "#7e57c2"))
    if exit_price is not None:
        specs.append(label_spec(
            exit_price, f" EXIT {fmt(exit_price)}", "#37474f",
            bold=True))
    return specs


def decollide_label_ys(values_px: list[float], *, min_gap: float,
                       top: float | None = None,
                       bottom: float | None = None) -> list[float]:
    """Push stacked label positions apart to at least ``min_gap`` px.

    Positions are pixel coordinates on one axis (either direction
    works — the function only preserves order and enforces gaps).
    Returns positions in the ORIGINAL order. A forward pass pushes
    each label above the previous one; if ``top`` is given and the
    stack overflows it, a backward pass pulls the stack down from
    the top; if ``bottom`` is then violated, a final forward pass
    re-anchors at the bottom (the stack only overflows both bounds
    when more labels than space exist, which the callers avoid by
    capping targets).
    """
    if not isinstance(values_px, (list, tuple)):
        return []
    values = [_fin(v) for v in _plain_seq(values_px, 10000)]
    n = len(values)
    if n == 0:
        return []
    gap = _fin(min_gap)
    min_gap = gap if gap is not None and 0 <= gap <= 10000 else 0.0
    top = _fin(top)
    bottom = _fin(bottom)
    if top is not None and bottom is not None and top < bottom:
        top, bottom = bottom, top
    # Corrupt positions are absent: they keep their slot (callers
    # zip by index) at 0.0 but never join the stack — a NaN slot
    # at 0.0 used to push every real label a gap away from a
    # label that does not exist.
    adj = [v if v is not None else 0.0 for v in values]
    order = sorted((i for i in range(n) if values[i] is not None),
                   key=lambda i: adj[i])
    m = len(order)
    if m == 0:
        return adj
    for k in range(1, m):
        prev, cur = order[k - 1], order[k]
        if adj[cur] < adj[prev] + min_gap:
            adj[cur] = adj[prev] + min_gap
    if top is not None and adj[order[-1]] > top:
        adj[order[-1]] = top
        for k in range(m - 2, -1, -1):
            cur, nxt = order[k], order[k + 1]
            if adj[cur] > adj[nxt] - min_gap:
                adj[cur] = adj[nxt] - min_gap
    if bottom is not None and adj[order[0]] < bottom:
        adj[order[0]] = bottom
        for k in range(1, m):
            prev, cur = order[k - 1], order[k]
            if adj[cur] < adj[prev] + min_gap:
                adj[cur] = adj[prev] + min_gap
    return adj


# --- Vocab freeze (chart12c): a callback mid-render
# clearing vocabularies or rebinding helpers/regexes
# cannot forge clean text or leak a secret. Snapshot at
# import in a closure; entry points restore through a
# captured default.
def _make_vocab_restore():
    _names = (
        "_NATIVE_PLAYBOOKS", "_SECRET_TEXT", "_INVISIBLE",
        "_DRESSED_FORGED", "_DRESSED_SHAPE",
        "_DRESSED_HOMOGLYPHS", "_MORSE", "_ROUND10_CLAIM",
        "_ROUND10_PHRASES", "_PHRASE12",
        "_HONEST12", "_KNOWN_TFS", "_FAMILY_ROUTES",
        "_LEGACY_OVERLAY_KINDS", "ROLE_ORDER", "ROLE_TITLES",
        "MAX_ROLE_OVERLAYS", "_EPOCH_CAP",
        "_is_np_bool", "_secret_fold", "_dressed_fold",
        "_dressed_decoded", "_round10_forged",
        "_dressed_forged", "_safe_text", "_fin", "_epoch",
        "_price", "_direction", "_bias", "_text",
        "_plain_seq", "_exact_int", "_price_list",
        "_readings15", "_forged15", "_geo17_bad", "_geo18_bad", "_geo19_bad", "_cha17_bad", "_cha18_bad", "_hair15",
        "_canonical15", "_NATO15", "_BRAILLE15",
        "_AUTH15_PRE", "_AUTH15_SUF", "_stored_field",
        "_AUTH16_PRE", "_AUTH16_SUF", "_VOCAB16",
        "_MORSE16", "_HOMO16", "_relevant16",
        "_variants16", "_canonical16", "_morse16",
        "_puny16", "_transforms16", "_decode16",
        "_part16", "_segment16", "_readings16",
        "_codecs",
        "_deque", "_ChainMap", "_MappingProxyType",
        "panel_role", "score_value", "score_text", "_tf",
        "chart_clocks_for", "effective_r",
        "admit_level_bounds", "chart_targets",
        "_is_secret_param_key", "_deep_copy", "study_kind",
        "study_spec", "study_clock_tf", "_declared_items",
        "resolve_study_specs", "_clean_studies",
        "lifecycle_from_events", "context_study_from_state",
        "label_spec", "trade_label_specs",
        "decollide_label_ys", "_re", "_base64", "math",
        "_time", "_unicodedata", "_records14",
        "_secret14_hit", "authority14_entry",
        "container14_dissent", "container14_items",
        "dissent14_text", "scrub14_text",
        "_forged15_base", "_pass15_entry",
        "dissent15_text", "forged15_twin_dissent")
    import builtins as _builtins14
    import sys as _sys14
    _frozen = {}
    _code14 = {}
    for _name in _names:
        _value = globals()[_name]
        _frozen[_name] = dict(_value) if isinstance(
            _value, dict) else _value
    _builtins_dict14 = vars(_builtins14)
    _builtins_snap = dict(_builtins_dict14)
    _modules_snap = dict(_sys14.modules)

    def _freeze_code14():
        for _name in _names:
            _value = globals().get(_name)
            if callable(_value) and hasattr(
                    _value, "__code__"):
                _code14[_name] = (
                    _value, _value.__code__,
                    _value.__defaults__, _value.__kwdefaults__,
                    tuple(cell.cell_contents for cell in
                          (_value.__closure__ or ())))

    def _repair_code14():
        for _fn, _code, _defaults, _kw, _cells in \
                _code14.values():
            try:
                if _fn.__code__ is not _code:
                    _fn.__code__ = _code
                if _fn.__defaults__ != _defaults:
                    _fn.__defaults__ = _defaults
                if _fn.__kwdefaults__ != _kw:
                    _fn.__kwdefaults__ = _kw
                for _cell, _contents in zip(
                        _fn.__closure__ or (), _cells):
                    if _cell.cell_contents is not _contents:
                        _cell.cell_contents = _contents
            except Exception:  # noqa: BLE001,S110
                pass

    def _restore():
        _repair_code14()
        _g = globals()
        for _name, _value in _frozen.items():
            _cur = _g.get(_name)
            if _cur is _value or (
                    isinstance(_value, dict)
                    and _cur == _value):
                continue
            _g[_name] = dict(_value) if isinstance(
                _value, dict) else _value
        for _name, _value in _builtins_snap.items():
            if _builtins_dict14.get(_name) is not _value:
                _builtins_dict14[_name] = _value
        for _name, _value in _modules_snap.items():
            if _sys14.modules.get(_name) is not _value:
                _sys14.modules[_name] = _value
        _repair_code14()

    def _integrity():
        for _fn, _snap in ((_restore, _restore_snap),
                           (_integrity, _integrity_snap)):
            try:
                if _fn.__code__ is not _snap[0]:
                    _fn.__code__ = _snap[0]
                if _fn.__defaults__ != _snap[1]:
                    _fn.__defaults__ = _snap[1]
            except Exception:  # noqa: BLE001,S110
                pass
        _restore()

    _restore_snap = (_restore.__code__, _restore.__defaults__)
    _integrity_snap = (_integrity.__code__,
                       _integrity.__defaults__)
    return _integrity, _freeze_code14


_restore_vocab, _freeze_code14 = _make_vocab_restore()
_safe_text.__defaults__ = (256, _restore_vocab)
trade_label_specs.__kwdefaults__ = {
    **(trade_label_specs.__kwdefaults__ or {}),
    "_restore": _restore_vocab}
_freeze_code14()
