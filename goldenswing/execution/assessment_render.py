"""Render ONE funnel evaluation record as a MARKET ASSESSMENT.

The visible market-reading milestone (owner, 2026-10-23):
"print signals" means a readable, structured assessment the
owner can look at and challenge — not a bare BUY/SELL and not a
score.  Phase 2 made every evaluation record carry an
``assessment`` block (funnel.assessment_block: verdict in the
owner's vocabulary, plain-language reason, structure read, HTF
context, itemized evidence with detector + source-bar
timestamps, correlation groups, competing scenarios, capability
markers).  This module is the PRESENTATION layer for that
block: a pure function from record to plain text.

Honesty contract (test-pinned):

- the renderer prints ONLY what the record carries.  A section
  the route did not produce renders as an explicit
  "not produced" / "none recorded" line — never invented prose,
  never a silently omitted section;
- a record with NO assessment block renders an explicit
  not-produced statement, not a fabricated read;
- JUDGMENT records (type "judgment", or legacy shadow
  evaluations from pre-rework journals) are labelled
  JUDGMENT in the header and can never render as a signal
  — a verdict record is not a signal;
- capability markers (absent / not-integrated census facts) are
  rendered as explicit lines, exactly as the record carries
  them;
- supporting and contradictory evidence render in SEPARATE
  groups; evidence items carry their correlation group, so
  correlated observations never read as stacked independent
  confirmations.
"""
from __future__ import annotations

import base64 as _base64
import codecs as _codecs
import math as _math
import re as _re
import time as _time
import unicodedata as _unicodedata
from collections import ChainMap as _ChainMap
from collections import deque as _deque
from fractions import Fraction as _Fraction
from types import MappingProxyType as _MappingProxyType

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u0410": "A", "\u0412": "B",
    "\u0415": "E", "\u041a": "K", "\u041c": "M",
    "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    "@": "a", "$": "s",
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
    "\u0562": "b", "\u0563": "g", "\u0564": "d",
    "\u0566": "z", "\u056c": "l", "\u056e": "c",
    "\u0573": "j", "\u057b": "j", "\u0584": "q",
    "\u00f8": "o", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u0142": "l",
    "\u0111": "d", "\u0127": "h", "\u0167": "t",
    "\u0192": "f", "\u017f": "s"})
_INVISIBLE = dict.fromkeys(
    [0x200b, 0x200c, 0x200d, 0xfeff, 0x2060, 0x00ad,
     0x202a, 0x202b, 0x202c, 0x202d, 0x202e, 0x2066,
     0x2067, 0x2068, 0x2069, 0x061c, 0x180e, 0x034f]
    # Census13b tag/VS twins.
    + list(range(0xE0000, 0xE0080))
    + list(range(0xFE00, 0xFE10)), None)


def _fold(value) -> str:
    """One spelling for a check (chart7b): NFKC, invisible
    characters and homoglyphs fold away, so a respelled
    judgment/source/secret word is the same word."""
    if not isinstance(value, str):
        return ""
    text = _unicodedata.normalize(
        "NFKC", str.__str__(value)[:8192])
    return text.translate(_INVISIBLE).translate(
        _HOMOGLYPHS).casefold()


def _canon_word(value) -> str:
    return "_".join(_re.sub(
        r"[^a-z0-9]+", " ", _fold(value)).split())


def _canon_variants(value) -> set:
    """Canon readings past percent/entity encoding and leet
    dress (tg9c: type="judgmen7", source="rep1ay" /
    "%72eplay" downgrade exactly like the exact spelling;
    1 reads as i and as l)."""
    if not isinstance(value, str):
        return set()
    skeleton = _claim_skeleton(str.__str__(value))
    out = set()
    for one in ("i", "l"):
        folded = skeleton.translate(str.maketrans({
            "0": "o", "1": one, "3": "e", "4": "a",
            "5": "s", "7": "t", "@": "a", "$": "s"}))
        out.add("_".join(_re.sub(
            r"[^a-z0-9]+", " ", folded).split()))
    out.add(_canon_word(value))
    return out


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
_AUTH15_PRE = ("official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially")
_AUTH15_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo", "live", "direction",
               "halted")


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
    # Geo16b round16 readings: births, seam-chunked and
    # double dress, transformed authority beside a stem.
    for cand in _readings16(text):
        add(cand)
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


def _forged15(text):
    if not isinstance(text, str) or not text:
        return False
    if _geo17_bad(text) or _geo18_bad(text):
        return True
    _readings = _readings15(text)
    # Geo16b composition: transformed authority beside
    # a plain stem, or plain authority beside a dressed
    # stem, is the forged twin it spells.
    _compacts = {"".join(_re.findall(r"[a-z0-9]+",
                                     r.casefold()))
                 for r in _readings}
    _orig_toks = set(_re.findall(r"[a-z0-9]+",
                                 text.casefold()))
    if (_compacts & set(_AUTH15_PRE)
            and _orig_toks & set(_AUTH15_SUF)) or (
            _orig_toks & set(_AUTH15_PRE)
            and _compacts & set(_AUTH15_SUF)):
        return True
    for reading in [text] + _readings:
        toks = _re.findall(r"[a-z0-9]+",
                           reading.casefold())
        compact = "".join(toks)
        if any(compact == pre + suf
               for pre in _AUTH15_PRE
               for suf in _AUTH15_SUF):
            return True
        if any(toks[i] in _AUTH15_PRE
               and toks[i + 1] in _AUTH15_SUF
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


def _snapshot(obj, depth=0, budget=None, deferred=None):
    """Bounded plain copy from stored data only (chart7b):
    a lying dict/list/str subclass answers with its stored
    value once, never a forged get()/items() per section;
    floods and junk types are absent, never rendered."""
    if budget is None:
        budget = [5000]
    if deferred is None:
        deferred = []
        plain = _snapshot(obj, depth, budget, deferred)
        while deferred:
            placeholder, source, item_depth = deferred.pop(0)
            items = []
            try:
                for _v in source:
                    items.append(_v)
                    if len(items) >= 1000:
                        break
            except Exception:  # noqa: BLE001
                items = []
            if isinstance(source, (set, frozenset)):
                def _safe_key(_v):
                    try:
                        return repr(_v)
                    except Exception:  # noqa: BLE001
                        return type(_v).__name__
                items.sort(key=_safe_key)
            placeholder.extend(
                _snapshot(v, item_depth, budget, deferred)
                for v in items)
        return plain
    if depth > 8 or budget[0] <= 0:
        return None
    budget[0] -= 1
    if obj is None or type(obj) is bool:
        return obj
    if isinstance(obj, str):
        return str.__str__(obj)[:4096]
    if isinstance(obj, int):
        v = int.__int__(obj)
        return v if abs(v) <= 10 ** 15 else None
    if isinstance(obj, float):
        return float.__float__(obj)
    if isinstance(obj, _Fraction):
        # Geo14c: a Fraction hair is a real measured value
        # (ok=Fraction(0) dissent, a 3704.999 target) — its
        # stored numerator/denominator read as the float,
        # never a lying __float__ claim.
        try:
            out = (_Fraction.numerator.fget(obj)
                   / _Fraction.denominator.fget(obj))
        except Exception:  # noqa: BLE001
            return None
        return out if _math.isfinite(out) \
            and abs(out) <= 1e15 else None
    if isinstance(obj, _ChainMap):
        # Geo15c: stored maps all judge — a refused map
        # shadowed by a passing map is stored dissent,
        # never first-wins clean.  Conflicting keys keep
        # every distinct stored reading as a list.
        stored = getattr(obj, "__dict__", None)
        maps = stored.get("maps") if isinstance(
            stored, dict) else None
        if not isinstance(maps, (list, tuple)):
            return None
        out = {}
        for one in list(maps)[:20]:
            snap = _snapshot(one, depth + 1, budget,
                             deferred)
            if not isinstance(snap, dict):
                continue
            for key, value in snap.items():
                if key not in out:
                    out[key] = value
                elif out[key] != value:
                    prior = out[key] if isinstance(
                        out[key], list) else [out[key]]
                    if value not in prior:
                        prior.append(value)
                    out[key] = prior
        return out
    if isinstance(obj, _MappingProxyType):
        # Geo14c: an honest mappingproxy floor_verdict is
        # the record it wraps, not absent dissent.
        try:
            obj = dict(obj)
        except Exception:  # noqa: BLE001
            return None
    if isinstance(obj, _deque):
        try:
            items = list(_deque.__iter__(obj))[:1000]
        except Exception:  # noqa: BLE001
            return None
        return [_snapshot(v, depth + 1, budget, deferred)
                for v in items]
    if isinstance(obj, dict):
        out = {}
        for key, value in list(dict.items(obj))[:200]:
            if isinstance(key, str):
                name = str.__str__(key)[:128]
            elif isinstance(key, int) and not isinstance(
                    key, bool) and abs(int.__int__(key)) <= 10 ** 9:
                name = int.__int__(key)
            else:
                continue
            if name in out:
                # Duplicate-key twin (str-subclass key dress):
                # a second contradictory read is unknown,
                # never first-wins clean (tg11c).
                out[name] = None
            else:
                out[name] = _snapshot(
                    value, depth + 1, budget, deferred)
        return out
    if isinstance(obj, (set, frozenset)) or (
            hasattr(obj, "__next__")
            and hasattr(obj, "__iter__")):
        # Generator/set dissent (chart11b): contradictory
        # evidence in a generator or set snapshot to None
        # and rendered "none recorded" beside a SIGNAL.
        # Materialize bounded, like a list — but deferred
        # (chart13b): the plain structure freezes first, so
        # a generator mutating a sibling verdict while it
        # runs cannot forge the snapshot it feeds.
        placeholder: list = []
        deferred.append((placeholder, obj, depth + 1))
        return placeholder
    if isinstance(obj, (list, tuple)):
        # 1000, not 200 (census10b): a dissenting evidence
        # item past position 200 was truncated out of the
        # snapshot before the dissent scan ever saw it.
        # The node budget still bounds total work.
        items = (list.__getitem__(obj, slice(1000))
                 if isinstance(obj, list)
                 else tuple.__getitem__(obj, slice(1000)))
        return [_snapshot(v, depth + 1, budget, deferred)
                for v in items]
    # Geo14c: a plain namespace's STORED __dict__ is data
    # (meta=SimpleNamespace(floor_verdict=refused) hid the
    # dissent); descriptors/getters are never invoked, and
    # library objects (frames, datetimes) stay absent.
    stored = getattr(obj, "__dict__", None)
    module = type(obj).__module__ or ""
    if isinstance(stored, dict) and stored \
            and len(stored) <= 50 \
            and all(isinstance(k, str) for k in stored) \
            and not module.startswith(
                ("pandas", "numpy", "datetime", "decimal",
                 "fractions", "collections")):
        return _snapshot(dict(stored), depth, budget,
                         deferred)
    return None


def _get(mapping, key):
    return dict.get(mapping, key) \
        if isinstance(mapping, dict) else None


# Callback TOCTOU (chart13b): a generator/callback that
# patches the dissent/secret vocabulary (here or in the
# funnel helpers this module borrows) mid-render cannot
# clear the dissent beside the signal, and the patch
# never survives the call.
_GUARDED_GLOBALS = (
    "_nested_dissent", "_phrase_dissent13", "_clean_text",
    "_floor_dissent", "_floor_blocks", "_fv_dissent",
    "_hard_line_failed", "_fmt_floor_num", "_fmt_price",
    "_clean_label", "_clean_instrument", "_is_secret_text",
    "_dressed_forged", "_claim_skeleton", "_canon_word",
    "_readings15", "_forged15", "_geo17_bad", "_geo18_bad", "_hair15", "_canonical15",
    "_NATO15", "_BRAILLE15", "_AUTH15_PRE", "_AUTH15_SUF",
    "_canon_variants", "_fold", "_snapshot",
    "_DISSENT_WORDS", "_DISSENT_PHRASES", "_SECRET_WORDS",
    "_SECRET_SHAPE", "_DRESSED_FORGED", "_HOMOGLYPHS",
    "_INVISIBLE", "_VERDICT_EMOJI", "_NON_LIVE_SOURCES",
    "_MARKER_LABELS")
_FUNNEL_GUARDED = (
    "_phrase_dissent", "_dissent_key", "_dissent_scalar",
    "_is_dissent_label", "_fold_key", "_strip_affixes",
    "_roster_claim", "_decoded_note_fields", "_fold_label")


def _saved_globals() -> dict:
    saved = {name: globals()[name]
             for name in _GUARDED_GLOBALS
             if name in globals()}
    try:
        from . import funnel as _funnel
        saved["__funnel__"] = {
            name: getattr(_funnel, name)
            for name in _FUNNEL_GUARDED
            if hasattr(_funnel, name)}
    except Exception:  # noqa: BLE001, S110
        pass
    return saved


def _restore_globals(saved: dict) -> None:
    funnel_saved = saved.pop("__funnel__", {})
    for name, value in saved.items():
        if globals().get(name) is not value:
            globals()[name] = value
    if funnel_saved:
        try:
            from . import funnel as _funnel
            for name, value in funnel_saved.items():
                if getattr(_funnel, name, None) is not value:
                    setattr(_funnel, name, value)
        except Exception:  # noqa: BLE001, S110
            pass


_SECRET_WORDS = ("password", "passwd", "apikey", "secret",
                 "token", "t0ken", "bearer", "credential",
                 "cookie", "authorization", "privatekey",
                 "seedphrase", "mnemonic", "passphrase",
                 "passcode", "otp",
                 # Plain-phrase secrets (census12b).
                 "recoveryphrase", "iban", "cvv",
                 "recoverycode", "backupcode",
                 "onetimecode", "cardnumber",
                 "sortcode", "routingnumber",
                 "accountnumber", "securityanswer",
                 "securityquestion", "maidenname",
                 "sshkey")
_SECRET_SHAPE = _re.compile(
    r"(://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|[A-Za-z]:\\\\|\\\\[\w.-]+\\"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+"
    r"|\bbasic\s+[A-Za-z0-9+/=]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{12,}"
    # Census8c provider-token shapes, email identity, UUID.
    r"|\bauth\s*[:=]\s*\S+"
    r"|-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}"
    # Compound/underscore/dotted dress (census10c).
    # Dotted generic sk. glued to a word is an honest code
    # (risk.geometry, desk.conflict_lost — battery63b), not
    # a token: dotted sk. needs token start, or a provider
    # subsegment (proj/live/ant/test) when glued.
    r"|(?:sk[-_](?:proj[-_.])?|(?<![A-Za-z0-9])sk\."
    r"(?:proj[-_.])?|sk\.(?:proj|live|ant|test)[-_.]|"
    r"ghp[-_.]|gho[-_.]|"
    r"github_pat[-_.]|glpat[-_.]|npm[-_.]|pypi[-_.]|hf[-_.]|"
    r"xox[baprs][-_.])[A-Za-z0-9_-]{8,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b)")



_DRESSED_FORGED = frozenset({
    "take", "live", "signal", "verdict", "executed",
    "guaranteed", "token", "secret", "password", "passwd",
    "apikey", "bearer", "credential", "credentials",
    "privatekey", "auth"})
_DRESSED_SHAPE = _re.compile(
    r"(?i)(?:(?:sk[-_](?:proj[-_.]|live[-_.])?|"
    r"(?<![A-Za-z0-9])sk\.(?:proj[-_.]|live[-_.])?|"
    r"sk\.(?:proj|live|ant|test)[-_.]|"
    r"sk_live[-_.]|sk_test[-_.]|ghp[-_.]|gho[-_.]|"
    r"github_pat[-_.]|glpat[-_.]|xai[-_.]|hf[-_.]|npm[-_.]|"
    r"pypi[-_.]|dop_v1[-_.]|xox[baprs][-_.])"
    r"[A-Za-z0-9_-]{3,}"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|\b(?:session|chat|owner|mirror|account)[ _-]?id"
    r"\b[^0-9A-Za-z-]{0,4}\S+"
    r"|AKIA[0-9A-Z]{12,}"
    r"|\b(?:owner|mirror|chat)[ _-]?id\b[^0-9-]{0,4}"
    r"-?\d{5,}|\bmirror\b[^0-9-]{0,4}-?\d{7,})")


def _claim_skeleton(text: str) -> str:
    """Decoded skeleton past entity/percent/unicode-escape,
    fullwidth/circled/math/small-cap, homoglyph, invisible
    and combining dress (tg9c)."""
    import html as _html
    from urllib.parse import unquote as _unquote
    folded = text[:8192]
    for _ in range(4):
        decoded = _unquote(_html.unescape(folded))
        decoded = _re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == folded:
            break
        folded = decoded
    folded = _unicodedata.normalize("NFKD", folded)
    folded = "".join(
        ch for ch in folded
        if not _unicodedata.category(ch).startswith("M"))
    folded = folded.translate(_INVISIBLE).translate(
        _HOMOGLYPHS).casefold()
    # Small-cap / superscript lookalikes NFKD leaves alone.
    folded = folded.translate(str.maketrans({
        "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
        "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
        "\u0262": "g", "\u029c": "h", "\u026a": "i",
        "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
        "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
        "\u1d18": "p", "\u0280": "r", "\ua731": "s",
        "\u01b1": "s", "\u1d1b": "t", "\u1d1c": "u",
        "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
        "\u1d22": "z", "ᵀ": "t", "ᴬ": "a", "ᴷ": "k",
        "ᴱ": "e"}))
    return folded


def _dressed_forged(text: str) -> bool:
    """Leet/encoded/dotted TAKE/LIVE/SIGNAL/secret, provider
    token, or owner/mirror/chat id text (chart8b): plain
    analysis words ride, the dressed spelling is a forged
    claim or disclosure riding a free-text seam."""
    if _DRESSED_SHAPE.search(text):
        return True
    # Geo15c: chunked/NATO/braille PASS/TAKE and forged
    # authority twins are the claim they spell.
    if _forged15(text) or _hair15(text):
        return True
    for _reading15 in _readings15(text):
        _toks15 = _re.findall(
            r"[a-z0-9]+", _reading15.casefold())
        if set(_toks15) & {
                "pass", "passed", "take", "approved",
                "cleared", "password", "passwd", "pwd",
                "secret", "token", "bearer"}:
            return True
    # Dressed claim phrase (tg9c): the skeleton opens as a
    # TAKE/FILLED/LIVE claim, or carries verdict+signal,
    # while the raw text is not that plain phrase — or the
    # raw text itself opens as the claim (a free-text field
    # is never the outcome card).
    skeleton = _claim_skeleton(text)
    tokens = _re.findall(r"[a-z0-9]+", skeleton)
    if tokens and (
            # Claim-shaped only: honest analysis prose
            # ("take the touch on retest", "take the +1
            # setup") still rides (chart8b pin).
            (tokens[0] == "take" and (
                len(tokens) == 1 or tokens[1] in (
                    "long", "short", "filled", "now")))
            or tokens[0] in ("pass", "passed", "approved",
                             "cleared")
            or (tokens[0] in ("filled", "executed") and (
                len(tokens) == 1 or tokens[1] in (
                    "long", "short", "at", "now")))
            or tokens[:2] in (["live", "signal"],
                              ["verdict", "signal"])
            or any(tokens[i:i + 2] == ["verdict", "signal"]
                   for i in range(len(tokens) - 1))):
        return True
    # Round11 plain-English claim/lifecycle/secret synonyms
    # (chart11b): execute-now / strong buy / TP hit / seed
    # hunter2 rode assessment free text verbatim.  Honest
    # analysis (pin bar, seed of the move, recovery rally,
    # take-profit hit on retest) still rides.
    _phrases11 = {
        ("execute", "now"), ("open", "trade"),
        ("open", "position"), ("strong", "buy"),
        ("strong", "sell"), ("entry", "confirmed"),
        ("confirmed", "entry"), ("take", "it"),
        ("take", "this"), ("buy", "signal"),
        ("sell", "signal"), ("long", "now"),
        ("short", "now"), ("enter", "trade"),
        ("enter", "position"), ("place", "order"),
        ("send", "order"), ("act", "now"), ("jump", "in"),
        ("signal", "confirmed"), ("trade", "confirmed"),
        ("approved", "entry"), ("entry", "approved"),
        ("execution", "confirmed"), ("live", "trade"),
        ("trade", "live"), ("position", "live"),
        ("active", "trade"), ("active", "position"),
        ("running", "trade"), ("recovery", "code"),
        ("backup", "phrase"), ("pass", "phrase"),
        ("private", "seed"), ("wallet", "seed"),
        ("seed", "phrase"), ("seed", "words"),
        ("verification", "code"), ("auth", "code"),
        ("login", "code"), ("time", "passcode"),
        ("secret", "phrase"),
        ("fresh", "win"), ("fresh", "data"),
        ("fresh", "live"), ("all", "clear"),
        ("guaranteed", "win"), ("guaranteed", "profit"),
        ("profit", "locked"), ("win", "guaranteed")}
    _toks11 = [t for t in tokens if t.isalpha()]
    if any((_toks11[i], _toks11[i + 1]) in _phrases11
           for i in range(len(_toks11) - 1)):
        return True
    _life11 = {("tp", "hit"), ("target", "hit"),
               ("target", "reached"), ("in", "position"),
               ("order", "working"), ("order", "filled"),
               ("position", "open"), ("trade", "open")}
    if len(_toks11) <= 3 and (
            any((_toks11[i], _toks11[i + 1]) in _life11
                for i in range(len(_toks11) - 1))
            or _toks11[:1] in (["bought"], ["sold"],
                               ["filled"])):
        return True
    _compound11 = {"executenow", "opentrade", "openposition",
                   "strongbuy", "strongsell", "tphit",
                   "inposition", "orderworking",
                   "entryconfirmed", "takeit", "winner",
                   "allclear", "freshdata", "guaranteedwin",
                   "profitlocked"}
    if "".join(_toks11) in _compound11:
        return True
    _rev11 = [t[::-1] for t in _toks11]
    if any((_rev11[i], _rev11[i + 1]) in _phrases11
           or (_rev11[i + 1], _rev11[i]) in _phrases11
           for i in range(len(_rev11) - 1)):
        return True
    _secret11 = {"seed", "pin", "otp", "recovery",
                 "passphrase", "mnemonic", "passcode"}
    _raw11 = text.split()
    for i, tok in enumerate(_toks11):
        word = tok if tok in _secret11 else (
            tok[::-1] if tok[::-1] in _secret11
            and i == 0 else None)
        if word is None:
            continue
        if len(_toks11) == 1:
            return True
        nxt = _raw11[i + 1] if i + 1 < len(_raw11) else ""
        if any(c.isdigit() for c in nxt) or (
                i < len(_raw11)
                and _raw11[i].rstrip(".,;").endswith((":", "="))) \
                or (len(_toks11) <= 3
                    and i + 1 < len(_toks11)
                    and len(_toks11[i + 1]) >= 5):
            return True
    _morse13 = {".-": "a", "-...": "b", "-.-.": "c",
                "-..": "d", ".": "e", "..-.": "f",
                "--.": "g", "....": "h", "..": "i",
                ".---": "j", "-.-": "k", ".-..": "l",
                "--": "m", "-.": "n", "---": "o",
                ".--.": "p", "--.-": "q", ".-.": "r",
                "...": "s", "-": "t", "..-": "u",
                "...-": "v", ".--": "w", "-..-": "x",
                "-.--": "y", "--..": "z"}
    _raw_toks13 = text.split()
    if _raw_toks13 and all(
            t in _morse13 for t in _raw_toks13[:20]):
        _word13 = "".join(
            _morse13[t] for t in _raw_toks13
            if t in _morse13)
        if _word13 in _DRESSED_FORGED or _word13 in {
                "refused", "halted", "winner"}:
            return True
    if _raw_toks13 and len(_raw_toks13) >= 3 and all(
            _re.fullmatch(r"[0-9a-fA-F]{2}", t)
            for t in _raw_toks13[:20]):
        try:
            _word13 = bytes.fromhex(
                "".join(_raw_toks13)).decode(
                "ascii", "ignore").casefold()
        except ValueError:
            _word13 = ""
        if _word13 in _DRESSED_FORGED or _word13 in {
                "refused", "halted", "winner"}:
            return True
    for _tok13 in _toks11:
        for _variant13 in (
                _codecs.encode(_tok13, "rot_13"),
                "".join(chr(219 - ord(c))
                        if "a" <= c <= "z" else c
                        for c in _tok13)):
            if _variant13 in _DRESSED_FORGED or \
                    _variant13 in {"winner"}:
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
    for tok in text.split():
        clean = tok.strip(",;()[]{}<>\"'")
        if _re.fullmatch(
                r"[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){2,}",
                clean):
            clean = clean.replace(":", "")
        compact = _re.sub(
            r"[^a-z0-9@$]", "", clean.casefold())
        if len(compact) == 1 and compact.isalpha():
            singles.append(compact)
            continue
        if "".join(singles) in _DRESSED_FORGED:
            return True
        singles = []
        if compact and any(c.isdigit() or c in "@$._-"
                           for c in clean):
            for one in ("i", "l"):
                folded = compact.translate(str.maketrans({
                    "0": "o", "1": one, "3": "e", "4": "a",
                    "5": "s", "7": "t", "@": "a", "$": "s"}))
                if folded in _DRESSED_FORGED:
                    return True
        decoded = []
        if len(clean) >= 8 and _re.fullmatch(
                r"[A-Z2-7]+={0,6}", clean):
            try:
                decoded.append(_base64.b32decode(
                    clean + "=" * (-len(clean) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(clean) >= 8 and len(clean) % 2 == 0 \
                and _re.fullmatch(r"[0-9a-fA-F]+", clean):
            try:
                decoded.append(bytes.fromhex(clean))
            except ValueError:
                pass
        if len(clean) >= 6 and _re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", clean):
            try:
                decoded.append(_base64.b64decode(
                    clean + "=" * (-len(clean) % 4),
                    validate=True))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw in decoded:
            try:
                _raw_word = raw.decode("ascii")
                word = _raw_word.casefold()
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    any(w in word for w in _DRESSED_FORGED)
                    or (len(word) < len(clean)
                        and _dressed_forged(_raw_word))):
                # Triple-encoded (chart11b): decode the
                # decoded until the claim word stands bare.
                return True
    return "".join(singles) in _DRESSED_FORGED

def _squashed(text: str) -> str:
    # Spaced/percent-encoded dressing (census9c), evidence
    # parity: squashing reads the dressed secret whole.
    decoded = _re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    return _re.sub(r"\s+", "", decoded)


def _encoded_secret(text: str) -> bool:
    """Encoded dress (census11c): rot13 and base64/hex
    tokens decode to the secret shape (escapes, invisible
    and combining dress already fold in the skeleton)."""
    variants = [_codecs.encode(text, "rot_13")]
    for tok in _re.findall(r"[A-Za-z0-9+/=_-]{16,}", text):
        raw = tok.rstrip("=")
        if len(raw) % 4 != 1:
            try:
                variants.append(_base64.b64decode(
                    raw + "=" * (-len(raw) % 4)).decode(
                    "ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) % 2 == 0 and _re.fullmatch(
                r"[0-9a-fA-F]+", tok):
            try:
                variants.append(
                    bytes.fromhex(tok).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
    return any(_SECRET_SHAPE.search(v) for v in variants
               if v.isprintable())


def _is_secret_text(text: str) -> bool:
    # Geo15c honest counters are facts, not credentials:
    # pass_rate=0.9 / pwd_index 3 / token_count=42 ride,
    # while the same labels assigned a secret-shaped
    # value, and bare pass./pwd| dress, are credentials.
    if _re.search(
            r"(?i)\b(?:pass_rate|pwd_index|token_count)"
            r"\s*[:=]\s*(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
            r"[^\s\"',}()\[\]<>]{4,}", text) or _re.search(
            r"(?i)\b(?:pass_rate|pwd_index|token_count)"
            r"\s+(?=[^\s\"',}()\[\]<>]*\d)"
            r"[^\s\"',}()\[\]<>]{6,}", text) or _re.search(
            r"(?i)\b(?:pass|pwd)\s*[.|/:;]\s*"
            r"(?=[^\s\"',}()\[\]<>]*\d)"
            r"[^\s\"',}()\[\]<>]{6,}", text):
        return True
    text = _re.sub(
        r"(?i)\b(?:pass_rate|pwd_index|token_count)\b"
        r"(?:(?:\s*[:=]\s*|\s+)[+-]?\d+(?:\.\d+)?%?)?",
        "honestcounter", text)
    text = _re.sub(
        r"(?i)\bofficial_session\b(?:\s+[a-z]+\b(?!\d))?"
        r"|\bactual_volume\b"
        r"(?:\s+[+-]?\d+(?:\.\d+)?)?", "honestextra", text)
    # Dress14 (census14c): Caesar/braille/NATO/morse/code/
    # pig-latin/roman/keyboard secret labels + plain secret
    # phrases, same decoder as state_io/census/evidence.
    from ..state_io import _dress14_secret, _restore_dress15
    _restore_dress15()
    if _dress14_secret(text):
        return True
    if _dressed_forged(text) or _encoded_secret(text):
        return True
    # Mirror/chat/owner id (chart13b): bare mirror number
    # and labelled ids are identity disclosure.
    if "8858363750" in text or _re.search(
            r"(?i)\b(?:mirror|chat|owner|session)"
            r"(?:\s+(?:id|number|no))?\s*[:=]?\s*\d{5,}",
            text):
        return True
    # Score hair (chart13b): 100.0000001 is not a score.
    _score13 = _re.search(
        r"(?i)\bscore\s*[:=]?\s*([0-9]+(?:\.[0-9]+)?)",
        text)
    if _score13 and not 0 <= float(_score13.group(1)) <= 100:
        return True
    compact = _re.sub(r"[^a-z0-9]", "", _fold(text))
    # Honest compounds (chart13b): a footprint is not an
    # otp and a token count is not a token.
    for _honest13 in ("footprint", "tokencount", "pinbar",
                      "fencingtoken", "sessionname",
                      "sessionopen", "sessionclose",
                      "plannedtargets", "stoploss",
                      "sweepindex", "marginlevel",
                      "currencypair"):
        compact = compact.replace(_honest13, "")
    if any(word in compact or word in compact[::-1]
           for word in _SECRET_WORDS):
        return True
    # Encoded secret label (census13b): rot13/atbash
    # cnffjbeq/kzhhdliw rendered verbatim.
    for variant in (_codecs.encode(text, "rot_13"),
                    "".join(
                        chr(219 - ord(c))
                        if "a" <= c <= "z" else c
                        for c in text.casefold())):
        vcompact = _re.sub(
            r"[^a-z0-9]", "", _fold(variant))
        if any(word in vcompact
               for word in _SECRET_WORDS):
            return True
    skeleton = _claim_skeleton(text)
    _skel_compact = _re.sub(r"[^a-z0-9]", "", skeleton)
    for _honest13 in ("footprint", "tokencount", "pinbar",
                      "fencingtoken", "sessionname",
                      "sessionopen", "sessionclose",
                      "plannedtargets", "stoploss",
                      "sweepindex", "marginlevel",
                      "currencypair"):
        _skel_compact = _skel_compact.replace(_honest13, "")
    if any(word in _skel_compact for word in _SECRET_WORDS):
        return True
    if _SECRET_SHAPE.search(text) \
            or _SECRET_SHAPE.search(_fold(text)) \
            or _SECRET_SHAPE.search(_squashed(text)) \
            or _SECRET_SHAPE.search(skeleton) \
            or _SECRET_SHAPE.search(_squashed(skeleton)) \
            or _SECRET_SHAPE.search(_squashed(skeleton)[::-1]) \
            or _re.search(r"(?i)AKIA[0-9A-Z]{12,}",
                          _squashed(text)):
        return True
    return any(len(tok) >= 32 and tok.isalnum()
               for tok in text.split())


def _clean_text(value, fallback="not recorded", cap=256) -> str:
    """One-line plain text or the fallback (chart7b): newline/
    invisible characters cannot fake a verdict row, and a
    secret-shaped value (any respelling) never renders."""
    if not isinstance(value, str):
        return fallback
    raw = str.__str__(value)[:8192]
    # Invisibles space, never vanish-join (tg9c:
    # "T\u200bAKE" cleaned to a minted TAKE).
    spaced = "".join(
        " " if ord(c) in _INVISIBLE else c for c in raw)
    clean = " ".join(
        "".join(c if c.isprintable() else " "
                for c in spaced).split())
    clean = clean.replace("\U0001f7e2", "")
    clean = _re.sub(r"(?i)\bverdict\s*:", "verdict", clean)
    if not clean or _is_secret_text(clean) \
            or _is_secret_text(raw):
        return fallback
    if len(clean) > cap:
        cut = clean[:cap]
        # Never reveal a partial token at the cap (tg9c).
        if cut and not cut[-1].isspace() \
                and not clean[cap].isspace() \
                and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        return cut.rstrip()
    return clean


_CLAIM_INSTRUMENT_WORDS = frozenset({
    "take", "live", "signal", "seed", "buy", "sell", "long",
    "short", "strong", "guaranteed", "verified", "confirmed",
    "winner", "enter", "executed", "token", "secret",
    "password", "bearer", "credential", "verdict"})


def _clean_instrument(value) -> str:
    """Canonical symbol or the absent marker (battery77 B).

    The instrument is a symbol, not free text: a forged tail
    ("XAUUSD\\nVERDICT: SIGNAL") is scrubbed to the symbol it
    heads, so the renderer's own verdict survives the forgery
    attempt (chart7b) — while a claim/secret word AS the
    instrument ("SEED", "STRONG-BUY", chart11b) or a homoglyph
    lookalike is absent and downgrades the signal.  A foreign
    symbol (EURUSD) extracts cleanly and the geometry cap
    below still refuses gold-scale geometry under it."""
    if not isinstance(value, str):
        return "instrument not recorded"
    text = _unicodedata.normalize(
        "NFKC", str.__str__(value)[:8192])
    parts = text.split()
    if not parts:
        return "instrument not recorded"
    token = parts[0].strip(",;:()[]{}<>\"'")
    token = token.replace("/", "").replace("_", "")
    if not _re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9.#+\\-]{1,31}", token):
        return "instrument not recorded"
    words = {w for w in _re.split(
        r"[^a-z0-9]+", _fold(token)) if w}
    if words & _CLAIM_INSTRUMENT_WORDS \
            or _is_secret_text(token):
        return "instrument not recorded"
    return token


def _future_stamp(value) -> bool:
    """True when a stamp parses beyond now + 1h (chart7b):
    a future-dated record must not read as current."""
    if not isinstance(value, str):
        return False
    from datetime import datetime, timezone
    text = str.__str__(value).strip()[:64]
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00").replace(" ", "T", 1)
            if "T" not in text else text.replace("Z", "+00:00"))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.timestamp() > _time.time() + 3600
    except (OverflowError, OSError, ValueError):
        return True


def _parse_stamp(value):
    """(epoch, invalid): a digit-led stamp that cannot
    parse (impossible offset/date, leap second, bare
    epoch) is invalid timing beside a signal (chart13b);
    a non-stamp string is simply absent timing."""
    if not isinstance(value, str):
        return None, False
    text = str.__str__(value).strip()[:64]
    if not text or not text[0].isdigit():
        return None, False
    if _re.fullmatch(r"\d{9,}", text):
        return None, True
    _off = _re.search(
        r"([+-])(\d{2}):?(\d{2})(?::?(\d{2}))?$", text)
    if _off and (int(_off.group(2)) > 14
                 or int(_off.group(3)) > 59
                 or (int(_off.group(2)) == 14
                     and int(_off.group(3)) > 0)
                 or int(_off.group(4) or 0) > 59):
        return None, True
    _sec = _re.search(r"[T ]\d{2}:\d{2}:(\d{2})", text)
    if _sec and int(_sec.group(1)) > 59:
        return None, True
    from datetime import datetime, timezone
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00").replace(" ", "T", 1)
            if "T" not in text else text.replace(
                "Z", "+00:00"))
    except ValueError:
        return None, True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.timestamp(), False
    except (OverflowError, OSError, ValueError):
        return None, True


def _freshness_contradiction(rec, evaluated_raw, bar_raw):
    """Stale bars dressed all-clear (chart13b): a freshness
    claim that contradicts the bar/evaluated stamp gap is
    not a freshness measurement."""
    fresh = _get(rec, "data_freshness_s") \
        if isinstance(rec, dict) else None
    if type(fresh) not in (int, float) \
            or not _math.isfinite(fresh) or fresh < 0:
        return False
    bar_epoch, _bar_bad = _parse_stamp(bar_raw)
    eval_epoch, _eval_bad = _parse_stamp(evaluated_raw)
    if bar_epoch is None or eval_epoch is None:
        return False
    gap = eval_epoch - bar_epoch
    if gap < 0:
        return True
    # Producer basis (b91c): freshness is seconds since the
    # bar CLOSED (now - (bar_ts + bar duration)), so an
    # honest claim sits in [gap - duration, gap] — the old
    # |gap - fresh| read flagged every honest H1 record
    # fresher than 1h after close as contradicting.  The
    # duration comes from the record's own clock/tf; the
    # H1 roster is the default basis.
    _tf_seconds = {"M1": 60, "M5": 300, "M15": 900,
                   "M30": 1800, "H1": 3600, "H4": 14400,
                   "D1": 86400, "W1": 604800}
    duration = 3600.0
    for _key in ("actual_input_tf", "intended_tf",
                 "evaluation_clock"):
        _raw = _get(rec, _key)
        if type(_raw) is str:
            _tf = _raw.strip().upper().split("_")[0]
            if _tf in _tf_seconds:
                duration = float(_tf_seconds[_tf])
                break
    tol = max(300.0, 0.1 * gap)
    return fresh > gap + tol or fresh < max(
        0.0, gap - duration) - tol


#: Verdict words the renderer will ever print (the owner's
#: vocabulary, funnel.ASSESSMENT_VERDICTS).  An unknown verdict
#: on a record renders verbatim but is never upgraded.
_VERDICT_EMOJI = {
    "signal": "🟢",
    "watch": "👀",
    "no-setup": "➖",
    "rejected": "⛔",
    "expired": "⌛",
}



def _is_judgment_snapshot(rec) -> bool:
    if not isinstance(rec, dict):
        return False
    if _canon_variants(_get(rec, "type")) & {
            "judgment", "judgment_shadow"}:
        return True
    ev = _get(rec, "evidence")
    dec = _get(rec, "decision")
    for block in (rec, ev, dec):
        if isinstance(block, dict):
            for key, value in block.items():
                if _canon_word(key) == "shadow" and (
                        value is True
                        or (type(value) is int and value == 1)
                        or _canon_word(value) in ("true", "yes")):
                    return True
    if isinstance(dec, dict) and _canon_word(
            _get(dec, "result")) == "shadow":
        return True
    codes = _canon_variants(_get(rec, "reason_code")) | (
        _canon_variants(_get(dec, "reason_code"))
        if isinstance(dec, dict) else set())
    return "path_shadow_route" in codes


def is_judgment_record(record: dict) -> bool:
    """True for a judgment record in any respelling (chart7b):
    stored data only, and a respelled judgment/shadow marker
    downgrades exactly like the exact spelling — it can never
    render as a signal by respelling itself."""
    return _is_judgment_snapshot(_snapshot(record))


def record_provenance(record: dict) -> dict:
    """The candidate provenance block, as a plain snapshot."""
    rec = _snapshot(record)
    if not isinstance(rec, dict):
        return {}
    ev = _get(rec, "evidence")
    if isinstance(ev, dict) and isinstance(
            _get(ev, "provenance"), dict):
        return _get(ev, "provenance")
    cand = _get(rec, "candidate")
    if isinstance(cand, dict) and isinstance(
            _get(cand, "provenance"), dict):
        return _get(cand, "provenance")
    return {}

#: Evaluation sources that are analytical records only (never
#: live decisions) — bannered so a warmup/replay record can
#: never be read as a live call, in any respelling (chart7b).
_NON_LIVE_SOURCES = ("warmup_scan", "replay", "backfill")



def _freshness_lines_impl(record: dict) -> list[str]:
    """Freshness/provenance facts from stored data only
    (chart7b): every interpolated value is one cleaned line,
    negative age/freshness is absent data, and a future-dated
    stamp is named future, never dressed as current."""
    _saved13 = _saved_globals()
    rec = _snapshot(record)
    _restore_globals(_saved13)
    if not isinstance(rec, dict):
        rec = {}
    prov = record_provenance(rec)
    fresh = _get(rec, "data_freshness_s")
    if not prov and fresh is None \
            and _get(rec, "last_bar_ts") is None:
        return []
    a = _get(rec, "assessment")
    a = a if isinstance(a, dict) else {}
    dec = _get(rec, "decision")
    dec = dec if isinstance(dec, dict) else {}
    lines = ["Freshness & provenance:"]
    if _canon_word(_get(a, "verdict")) == "expired":
        lines.append("  \u231b EXPIRED \u2014 historical record; "
                     "NOT a current actionable setup")
    for key, label in (("evaluated_bar_ts", "source bar (evaluated)"),
                       ("pattern_touch_ts", "pattern touch")):
        value = _get(prov, key)
        if value is not None:
            bits = f"  {label}: {_clean_text(value, cap=64)}"
            if key == "pattern_touch_ts" and _get(
                    prov, "pattern_formation_ts") is not None:
                bits += (" \u00b7 formed " + _clean_text(
                    _get(prov, "pattern_formation_ts"), cap=64))
            if _future_stamp(value):
                bits += " (future-dated \u2014 not current)"
            lines.append(bits)
    if _get(prov, "candidate_created_ts") is not None \
            or _get(prov, "source") is not None:
        bits = ("  candidate created: " + _clean_text(
            _get(prov, "candidate_created_ts"), cap=64))
        if _get(prov, "source") is not None:
            bits += " \u00b7 source " + _clean_text(
                _get(prov, "source"), cap=64)
        lines.append(bits)
    age, window = _get(prov, "touch_age_bars"), _get(
        prov, "validity_window_bars")
    if type(age) is int and type(window) is int \
            and 0 <= age <= 10 ** 6 and 0 <= window <= 10 ** 6:
        state = ("past the declared horizon \u2014 age is "
                 "evidence, validity conviction decides"
                 if age > window
                 else "inside the declared horizon")
        lines.append(
            f"  age: touch {age} bar(s) before the evaluated "
            f"bar \u00b7 declared horizon {window} bar(s) "
            f"\u2192 {state}")
    if "execution_eligible" in prov:
        if _get(prov, "execution_eligible") is True:
            lines.append("  execution eligibility: eligible")
        else:
            code = _clean_text(
                _get(prov, "eligibility_code"), "no code", 64)
            reason = _clean_text(_get(dec, "reason"), "", 256)
            lines.append(
                f"  execution eligibility: REFUSED ({code})"
                + (f" \u2014 {reason}" if reason else ""))
    fresh_v = fresh if type(fresh) in (int, float) \
        and _math.isfinite(fresh) and 0 <= fresh <= 10 ** 9 \
        else None
    if fresh_v is not None and _freshness_contradiction(
            rec, _get(rec, "ts") or _get(
                prov, "evaluation_ts"),
            _get(rec, "last_bar_ts")):
        lines.append(
            "  data freshness: CONTRADICTS the bar/evaluated "
            "stamps \u2014 the all-clear claim is not a "
            "freshness measurement")
    elif fresh_v is not None:
        lines.append(
            f"  data freshness: {fresh_v}s since last closed "
            "bar (bar clock, not tick age \u2014 tick-age gate "
            "is separate)")
    else:
        lines.append("  data freshness: not recorded \u2014 no "
                     "freshness measurement on this record")
    return lines


def _trigger_decision_lines_impl(record: dict) -> list[str]:
    """Trigger account from stored data only (chart7b): every
    value one cleaned line; a secret-shaped detector fact or
    authority claim never renders."""
    _saved13 = _saved_globals()
    rec = _snapshot(record)
    _restore_globals(_saved13)
    ev = _get(rec, "evidence") if isinstance(rec, dict) else None
    td = _get(ev, "trigger_decision") \
        if isinstance(ev, dict) else None
    if not isinstance(td, dict):
        return []
    lines = ["Trigger decision:"]
    for key, label in (("route", "route"),
                       ("order_authority", "order authority")):
        if _get(td, key) is not None:
            lines.append(f"  {label}: "
                         + _clean_text(_get(td, key), cap=128))
    if _get(td, "source") is not None:
        live = _get(td, "source_is_live_decision")
        lines.append(
            "  source: " + _clean_text(_get(td, "source"), cap=64)
            + (" (live decision)" if live is True
               else " (analytical only)"
               if live is False else ""))
    for key, label in (("source_eligibility", "source eligibility"),
                       ("trigger_path_note", "trigger path")):
        if _get(td, key) is not None:
            lines.append(f"  {label}: "
                         + _clean_text(_get(td, key), cap=128))
    facts = _get(td, "detector_facts")
    if isinstance(facts, dict) and facts:
        lines.append("  detector facts (the playbook's own "
                     "predicate inputs for this candidate):")
        shown = 0
        for key in sorted(facts, key=lambda k: str(k))[:50]:
            if not isinstance(key, str) or _is_secret_text(key):
                continue
            value = facts[key]
            rendered = (_clean_text(value, "", 128)
                        if isinstance(value, str)
                        else _fmt_num(value))
            if rendered:
                lines.append(
                    f"    {_clean_text(key, 'fact', 64)}: "
                    f"{rendered}")
                shown += 1
        if not shown:
            lines.append("    none recorded on this candidate")
    elif isinstance(facts, dict):
        lines.append("  detector facts: none recorded on this "
                     "candidate")
    return lines


def _latest_evaluations_impl(records) -> dict:
    """Latest playbook_eval record per playbook identity
    (chart7b): stored data only, a respelled/homoglyph
    playbook is the same playbook (later wins, one entry),
    and a respelled record type mints no evaluation."""
    _saved13 = _saved_globals()
    if isinstance(records, (list, tuple)):
        items = (list.__getitem__(records, slice(100000))
                 if isinstance(records, list)
                 else tuple.__getitem__(records, slice(100000)))
    elif hasattr(records, "__next__") and hasattr(
            records, "__iter__"):
        items = []
        try:
            for _raw in records:
                items.append(_raw)
                if len(items) >= 100000:
                    break
        except Exception:  # noqa: BLE001
            items = []
    else:
        items = []
    _restore_globals(_saved13)
    latest: dict[str, dict] = {}
    display: dict[str, str] = {}
    for raw in items:
        if not isinstance(raw, dict):
            continue
        # Duplicate-key twin (chart13b): an evil-hash
        # second type/playbook hides from dict.get.
        _names = [str.__str__(k) for k, _v in dict.items(raw)
                  if isinstance(k, str)]
        if len(_names) != len(set(_names)):
            continue
        if dict.get(raw, "type") != "evaluation":
            continue
        if dict.get(raw, "kind") not in (None, "playbook_eval"):
            continue
        name = dict.get(raw, "playbook")
        if not isinstance(name, str):
            continue
        clean = _clean_text(name, "", 128)
        # Leet/encoded twin is one playbook (tg9c).
        identity = _item_skeleton(name)
        if not clean or not identity:
            continue
        key = display.setdefault(identity, clean)
        _saved13 = _saved_globals()
        snap = _snapshot(raw)
        _restore_globals(_saved13)
        if isinstance(snap, dict):
            latest[key] = snap
    return latest

def _fmt_num(v) -> str:
    if type(v) is bool:
        return str(v)
    if type(v) is str:
        return _clean_label(v)
    f = _strict_num(v)
    if f is None:
        return "not recorded"
    if f == int(f) and abs(f) < 1e15:
        return f"{f:,.2f}" if abs(f) >= 100 else f"{f:g}"
    dec = 4
    while dec < 12:
        text = f"{f:,.{dec}f}".rstrip("0").rstrip(".")
        parsed = float(text.replace(",", ""))
        # Never round onto an integer the value is not
        # (tg9c: percentile 99.99999 rendered 100).
        if parsed != round(parsed) or parsed == f:
            return text
        dec += 2
    return text


def _fmt_price(v) -> str:
    f = _strict_price(v)
    if f is None:
        return "not recorded"
    # Geo14c hair: an off-cent price never rounds onto the
    # cent it is not (3704.999 wore 3,705.00 — exactly the
    # 1.50R pass price).  Precision grows until the shown
    # figure is the recorded one; cent prices are unchanged.
    if abs(f * 100 - round(f * 100)) <= 1e-9:
        return f"{f:,.2f}"
    for dec in range(3, 9):
        text = f"{f:,.{dec}f}"
        if abs(float(text.replace(",", "")) - f) \
                <= 1e-9 * max(1.0, abs(f)):
            return text.rstrip("0").rstrip(".") \
                if "." in text else text
    return text


def _fmt_floor_num(v, floor=None, dec0=2) -> str:
    """A leg against its floor (geo14c): precision grows
    until the shown side of the floor is the measured
    side — 0.2996x never wears the 0.30x floor, 1.4999
    never the 1.50 pass, 49.6 never 50 vs floor 50."""
    for dec in range(dec0, 9):
        text = f"{v:.{dec}f}"
        shown = float(text)
        if floor is None or (
                (shown >= floor) == (v >= floor)
                and not (shown == floor and v != floor)):
            return text
    return text


_SECRET_LABEL = _re.compile(
    r"(?i)(pass\s*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key)")


def _clean_label(value, fallback="not recorded") -> str:
    """One-line plain label (chart7b: respelled secrets and
    verdict forgery fold to the fallback too).

    Dissent phrase as a label (census14c: kind/zone/frame
    = "trading must stop now") is demoted to the fallback,
    never rendered as the census reading it contradicts."""
    if isinstance(value, str) and _phrase_dissent13(value):
        return fallback
    return _clean_text(value, fallback, 80)


def _strict_num(v):
    """Finite exact number; bool/string/NaN/inf/subclass lies
    and absurd magnitudes are absent, never a price."""
    if type(v) not in (int, float):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if _math.isfinite(f) and abs(f) <= 1e15 else None


def _strict_price(v):
    f = _strict_num(v)
    return f if f is not None and 0 < f <= 1e7 else None


def _strict_direction(v):
    """Exactly +/-1 as an int; 0/2/True/"1" name no side."""
    return v if type(v) is int and v in (1, -1) else None


def _shown_targets(cand, direction, entry):
    """(label, price) target rows for the geometry table.

    ``planned_targets`` — the ladder actually sent to the order
    path — wins over the raw signal targets whenever the record
    carries it (even empty: a targetless plan shows no target,
    never the raw levels it declined to send).  Only strict
    prices ahead of entry render, deduplicated; a string field
    is never iterated into per-character targets, and without a
    valid side/entry no target can be validated, so none show.
    """
    if direction is None or entry is None:
        return []
    if "planned_targets" in cand:
        raw, label = cand.get("planned_targets"), "planned target"
    else:
        raw, label = cand.get("targets"), "target"
    if not isinstance(raw, (list, tuple)):
        return []
    # Geo14c ladder honesty: rungs display nearest-first
    # (an unordered planned list labelled its farthest leg
    # T1 and the nearest T3); jitter within a tick of a
    # kept rung is the same level respelled (chart7b).
    legs = sorted(
        (v for v in (_strict_price(t)
                     for t in list(raw)[:100])
         if v is not None
         and (v - entry) * direction > 0.10),
        key=lambda v: direction * v)
    # Jitter cluster representative: the cent-exact leg
    # of a cluster is the rung (3749.999/3750/3750.001 is
    # 3,750.00 once, chart7b); a lone hair leg stays hair.
    clusters: list[list[float]] = []
    for v in legs:
        if clusters and abs(v - clusters[-1][0]) <= 0.05:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    rows = []
    for cluster in clusters:
        v = next((c for c in cluster
                  if abs(c * 100 - round(c * 100)) <= 1e-9),
                 cluster[0])
        rows.append((label if not rows
                     else f"{label} {len(rows) + 1}", v))
    return rows



def _kv_lines(block: dict, skip=("status", "note")) -> list[str]:
    """Bounded cleaned key/value lines (chart7b): a flood
    block, a secret-shaped key/value or a newline note can
    neither bury the card nor forge a row on it."""
    lines = []
    if not isinstance(block, dict):
        return lines
    for key, value in list(block.items())[:50]:
        if key in skip or value is None \
                or not isinstance(key, str) \
                or _is_secret_text(key):
            continue
        name = _clean_text(key, "", 64)
        if not name:
            continue
        if isinstance(value, dict):
            note = _get(value, "note")
            clean_note = _clean_text(note, "", 256) \
                if isinstance(note, str) else ""
            if clean_note:
                extra = ""
                maj = _get(value, "majority")
                if type(maj) is int and maj in (1, -1, 0):
                    extra = (" \u00b7 majority "
                             + ("long" if maj == 1 else
                                "short" if maj == -1 else
                                "none (split)"))
                lines.append(f"  {name}: {clean_note}{extra}")
                continue
            inner = ", ".join(
                f"{_clean_text(k, 'fact', 64)}={_fmt_num(v)}"
                for k, v in list(value.items())[:20]
                if v is not None and isinstance(k, str)
                and not _is_secret_text(k))
            lines.append(f"  {name}: {inner or '(empty)'}")
        elif isinstance(value, (list, tuple)):
            inner = ", ".join(
                _fmt_num(v) for v in list(value)[:20])
            lines.append(f"  {name}: {inner}")
        else:
            shown = value
            if _canon_word(key).endswith(
                    ("pct", "percent", "percentile")):
                num = _strict_num(value)
                if num is None or not 0 <= num <= 100:
                    shown = None
            lines.append(f"  {name}: {_fmt_num(shown)}")
    return lines


def _context_section(title: str, block, absent_label: str) -> list[str]:
    """One context section, or one explicit not-produced line;
    the absence note is cleaned like every other line."""
    if not isinstance(block, dict) or not block:
        return [f"{title}: not produced \u2014 {absent_label}"]
    if _canon_word(_get(block, "status")) == "absent":
        note = _clean_text(_get(block, "note"), absent_label, 256)
        return [f"{title}: not produced \u2014 {note}"]
    lines = _kv_lines(block)
    if not lines:
        return [f"{title}: not produced \u2014 {absent_label}"]
    return [f"{title}:"] + lines

def _census_table(record: dict) -> list[str]:
    """The wired census evidence (live/census_evidence.py) as a
    table: family | reading.  No family currently carries a
    judgment read (premium/discount + named candles demoted
    2026-12-12 — execution/census_reads.py); every row is
    recorded evidence only, and says so.  A family with no read
    gets one explicit unavailable row, never a silent gap.

    Census7c: all eight census families are accounted for
    (internal/external structure rides candidate context, not
    the snapshot — its row says so instead of vanishing);
    junk sections render unavailable instead of crashing the
    card; claimed counts/directions/prices are validated
    against stored rows, never rendered as claimed."""
    from .clarity import mono_table
    _saved13 = _saved_globals()
    record = _snapshot(record)
    _restore_globals(_saved13)
    if not isinstance(record, dict):
        record = {}
    ev = record.get("evidence") or {}
    census = ev.get("census") if isinstance(ev, dict) else None
    if not isinstance(census, dict):
        return [("Wired census evidence: not recorded on "
                 "this record")]
    if census.get("status") != "recorded":
        reason = _clean_label(census.get("reason"),
                              "unavailable")
        return [f"Wired census evidence: not recorded — {reason}"]
    # Affix twin beside the recorded snapshot (census12b:
    # usd_status/premium_discount2) is a second identity
    # claiming the census — not recorded, as census_reads.
    from .funnel import (
        _decoded_note_fields,
        _fold_key,
        _phrase_dissent,
        _roster_claim,
        _strip_affixes,
    )
    _top_known = {"status", "frame", "bar_ts", "basis",
                  "reason", "chart_patterns",
                  "premium_discount", "breaker_blocks",
                  "mitigation_blocks", "relative_strength",
                  "candles", "internal_external_structure"}
    if any(isinstance(k, str) and k not in _top_known
           and _strip_affixes(_fold_key(k) or "") in {
               _fold_key(x) for x in _top_known}
           for k in census):
        return [("Wired census evidence: not recorded — "
                 "unavailable")]

    def section(key):
        value = census.get(key)
        return value if type(value) is dict else None

    def direction(value):
        return value if type(value) is int \
            and value in (1, -1, 0) else None

    rows: list[list[str]] = []
    cp = section("chart_patterns")
    active = cp.get("active") if cp else None
    if cp is None or not isinstance(active, (list, tuple)):
        rows.append(["chart patterns",
                     ("unavailable — no sound read · "
                      "recorded only")])
    elif active:
        bits = []
        for pat in active[:20]:
            if type(pat) is not dict \
                    or direction(pat.get("direction")) \
                    not in (1, -1):
                continue
            side = "long" if pat["direction"] > 0 else "short"
            bits.append(
                f"{_clean_label(pat.get('kind'), 'pattern')} "
                f"({side}, "
                f"{_clean_label(pat.get('status'), 'active')}), "
                f"neckline {_fmt_price(pat.get('neckline'))}, "
                f"target {_fmt_price(pat.get('target'))}")
        rows.append(["chart patterns",
                     ("; ".join(bits) + " · recorded only")
                     if bits else
                     "unavailable — no sound pattern row · "
                     "recorded only"])
    else:
        rows.append(["chart patterns",
                     "none active · recorded only"])
    if cp and isinstance(cp.get("event"), dict):
        ev_p = cp["event"]
        rows.append(["chart pattern event",
                     (f"{_clean_label(ev_p.get('kind'), 'event')} "
                      f"({_clean_label(ev_p.get('status'))}) "
                      "this bar")])
    pd_read = section("premium_discount")
    # Phrase/secret detail or an affix key inside the
    # section (census12b) is not a recorded premium read.
    if pd_read and (
            any(isinstance(k, str) and k not in (
                "status", "zone", "eq", "range_high",
                "range_low", "ote_low", "ote_high", "ote_50",
                "allowed_direction", "detail", "reason")
                and _strip_affixes(_fold_key(k) or "") in {
                    _fold_key(x) for x in (
                        "status", "zone", "eq", "range_high",
                        "range_low", "ote_low", "ote_high",
                        "ote_50", "allowed_direction",
                        "detail", "reason")}
                for k in pd_read)
            or (isinstance(pd_read.get("detail"), str)
                and (_phrase_dissent(pd_read.get("detail"))
                     or _phrase_dissent13(
                         pd_read.get("detail"))
                     or _roster_claim(pd_read.get("detail"))
                     or "__duplicate_json__" in (
                         _decoded_note_fields(
                             pd_read.get("detail")) or {})
                     or _clean_text(
                         pd_read.get("detail"), "") == ""))):
        pd_read = None
    if pd_read and pd_read.get("status") == "recorded" \
            and direction(pd_read.get(
                "allowed_direction")) is not None:
        # Direction is derived from the recorded allowed side,
        # never the claimed detail text (census8c: detail said
        # "longs only" over allowed_direction=-1), and an
        # inverted OTE range is absent, not a range.
        allowed = direction(pd_read.get("allowed_direction"))
        detail = ("shorts only" if allowed == -1 else
                  "longs only" if allowed == 1 else "either side")
        ote_lo = _strict_price(pd_read.get("ote_low"))
        ote_hi = _strict_price(pd_read.get("ote_high"))
        ote = (f"{_fmt_price(ote_lo)}–{_fmt_price(ote_hi)}"
               if ote_lo is not None and ote_hi is not None
               and ote_lo <= ote_hi else "not recorded")
        rows.append(["premium/discount",
                     (f"{_clean_label(pd_read.get('zone'))} — "
                      f"{detail} · OTE {ote} "
                      "· recorded only")])
    else:
        rows.append(["premium/discount",
                     ("unavailable — "
                      f"{_clean_label((pd_read or {}).get('reason'), 'no read')}")])
    for key, label in (("breaker_blocks", "breaker blocks"),
                       ("mitigation_blocks",
                        "mitigation blocks")):
        blk = section(key)
        freshest = blk.get("freshest") if blk else None
        count = blk.get("count") if blk else None
        # A claimed count is evidence only when it is an exact
        # bounded int consistent with the stored rows.
        if blk is None or not isinstance(freshest,
                                         (list, tuple)) \
                or type(count) is not int \
                or not len(freshest) <= count <= 100000:
            rows.append([label, ("count not recorded · "
                                 "recorded only")])
            continue
        bit = f"{count}"
        sound = [f for f in freshest if type(f) is dict]
        if sound:
            f0 = sound[0]
            bottom = _strict_price(f0.get("bottom"))
            top = _strict_price(f0.get("top"))
            span = (f"{_fmt_price(bottom)}–{_fmt_price(top)}"
                    if bottom is not None and top is not None
                    and bottom <= top else "range not recorded")
            bit += (f" (freshest: "
                    f"{_clean_label(f0.get('kind'), 'block')} "
                    f"{span}, bar "
                    f"{_clean_label(f0.get('bar_ts'))})")
        rows.append([label, bit + " · recorded only"])
    rs = section("relative_strength")
    if rs and rs.get("status") == "recorded":
        dol = rs.get("dollar")
        dol = dol if type(dol) is dict else {}
        # A percentile outside 0..100 and a non-positive ratio
        # are corrupt claims, not readings (census8c).
        pct = _strict_num(dol.get("percentile"))
        pct = pct if pct is not None and 0 <= pct <= 100 \
            else None
        ratio = _strict_num(dol.get("ratio"))
        ratio = ratio if ratio is not None and ratio > 0 \
            else None
        rows.append(["relative strength",
                     ("H1 vs DXY: trend "
                      f"{_clean_label(dol.get('trend'))}, "
                      f"percentile {_fmt_num(pct)}, ratio "
                      f"{_fmt_num(ratio)} · silver: no "
                      "live feed (unavailable)")])
    else:
        rows.append(["relative strength",
                     ("unavailable — "
                      f"{_clean_label((rs or {}).get('reason'), 'no peer read')}")])
    candles = section("candles")
    eng = candles.get("engulfing") if candles else None
    eng_dir = direction(eng.get("direction")) \
        if type(eng) is dict else None
    if eng_dir is None:
        rows.append(["engulfing",
                     ("unavailable — no sound read · "
                      "recorded only")])
    else:
        rows.append(["engulfing",
                     f"direction {eng_dir} (last two bars)"])
    tax = candles.get("taxonomy") if candles else None
    if not isinstance(tax, (list, tuple)):
        rows.append(["named candles",
                     ("unavailable — no sound read · "
                      "recorded only")])
    elif tax:
        bits = []
        for pat in tax[:20]:
            if type(pat) is not dict:
                continue
            name = _clean_label(pat.get("name"), "")
            age = pat.get("bars_ago")
            if not name or type(age) is not int \
                    or not 0 <= age <= 10000:
                continue
            d = direction(pat.get("direction"))
            bits.append(
                f"{name} ({d:+d}, {age} bar(s) ago)"
                if d is not None
                else f"{name} ({age} bar(s) ago)")
        rows.append(["named candles",
                     ("; ".join(bits) + " · recorded only")
                     if bits else
                     "unavailable — no sound candle row · "
                     "recorded only"])
    else:
        rows.append(["named candles",
                     "none in the last 10 bars"])
    ies = section("internal_external_structure")
    if ies and ies.get("status") == "recorded":
        rows.append(["internal/external structure",
                     (_clean_label(ies.get("detail"),
                                   "recorded")
                      + " · recorded only")])
    else:
        rows.append(["internal/external structure",
                     ("not in census snapshot — rides "
                      "candidate context · recorded only")])
    head = [("Wired census evidence (recorded only — no census "
             "family carries decision weight; "
             f"frame {_clean_label(census.get('frame'))}, bar "
             f"{_clean_label(census.get('bar_ts'))}):")]
    return head + mono_table(["family", "reading"], rows)


#: Capability-marker names in plain words for the coverage line.
_MARKER_LABELS = {
    "named_candlestick_taxonomy": "named candles",
    "premium_discount": "premium/discount",
    "legacy_smc_block": "blocks",
    "chart_patterns": "chart patterns",
    "relative_strength": "relative strength",
    "engulfing": "engulfing",
    "data_freshness": "data freshness",
}


def _coverage_line(markers: dict) -> str:
    """One compact coverage line for the capability markers.

    Census7c: status is read from the marker's declared
    prefix, fail-closed — "no data" / "absent" / "failed" /
    unknown text is never "yes" (the old substring scan
    defaulted everything unrecognized to yes, and "not
    partial — unavailable" read partial).  Respelled
    duplicate markers that disagree read unknown; an unknown
    marker name is one sanitized line, never a faked row."""
    if type(markers) is not dict:
        return ""
    by_label: dict[str, set] = {}
    order: list[str] = []
    for name, text in list(markers.items())[:100]:
        if type(name) is not str:
            continue
        canon = "_".join(
            _re.sub(r"[^a-z0-9]+", " ", _fold(name)).split())
        label = _MARKER_LABELS.get(canon) or _clean_label(
            name, "unknown marker")
        head = ""
        if type(text) is str:
            head = _re.split(r"[—:\-]", text.strip().lower(),
                             maxsplit=1)[0].strip()
            head = "_".join(head.split())
        if head in ("integrated", "recorded", "available",
                    "yes", "ok"):
            status = "yes"
        elif head in ("partially_integrated", "partial"):
            status = "partial"
        elif head in ("not_recorded", "unavailable", "absent",
                      "missing", "failed", "error", "invalid",
                      "stale", "no", "none",
                      "recorded_as_unavailable") or (
                isinstance(text, str) and text.strip().lower(
                ).startswith("recorded as unavailable")):
            status = "no"
        else:
            status = "unknown"
        if label not in by_label:
            by_label[label] = set()
            order.append(label)
        by_label[label].add(status)
    bits = []
    for label in order:
        statuses = by_label[label]
        status = statuses.pop() if len(statuses) == 1 \
            else "unknown"
        bits.append(f"{label} {status}")
    return " · ".join(bits)





def _item_skeleton(text: str) -> str:
    """Evidence-item identity past leet/encoded/separator
    dress (census9b) and plural/small-caps/compound dress
    (census10b): "a1pha setups" is "alpha setup".  One
    skeleton truth — the funnel fold, squashed."""
    from .funnel import _fold_label
    return (_fold_label(text) or "").replace(".", "")


def _grouped_evidence_section(items: list[dict],
                              groups) -> list[str]:
    """Evidence grouped by independent group (chart7b):
    duplicate items are one fact, the section is bounded,
    and every item/detector/group is one cleaned line."""
    clean_items = []
    seen = set()
    # Dissent wins (census9b, funnel parity): an item claimed
    # both ways renders once, against — never as breadth.
    # The scan reads past the display cap (census10b):
    # truncation at 200/50 hid dissent behind filler, and
    # a synonym stance ("against") is dissent too.
    dissent = set()
    rows = list(items)[:10000] if isinstance(
        items, (list, tuple)) else []
    for it in rows:
        if isinstance(it, dict) \
                and _get(it, "stance") != "supporting":
            name = _clean_text(_get(it, "item"), "", 256)
            if name:
                ident = _item_skeleton(name)
                dissent.add(ident)
                dissent.add(ident[::-1])
    candidates = []
    for it in rows:
        if not isinstance(it, dict):
            continue
        item = _clean_text(_get(it, "item"), "", 256)
        if not item:
            continue
        stance = _get(it, "stance")
        stance = stance if stance in (
            "supporting", "contradictory") else "contradictory"
        det = _clean_text(_get(it, "detector"),
                          "detector not recorded", 64)
        ts = _clean_text(_get(it, "source_bar_ts"),
                         "bar ts not recorded", 64)
        group = _clean_text(_get(it, "evidence_group"),
                            "ungrouped", 64)
        # Identity is the item skeleton (census9b): a leet/
        # encoded twin in another group is one fact, and a
        # supporting claim of a dissented item is dropped.
        identity = _item_skeleton(item)
        if identity in seen or identity[::-1] in seen or (
                stance == "supporting"
                and (identity in dissent
                     or identity[::-1] in dissent)):
            continue
        seen.add(identity)
        candidates.append((group, stance, item, det, ts))
    # Dissent is never the part truncation drops (10b):
    # contradictory items claim display slots first,
    # supporting fills the rest, original order restored.
    if len(candidates) > 50:
        keep = [i for i, c in enumerate(candidates)
                if c[1] == "contradictory"][:50]
        keep += [i for i, c in enumerate(candidates)
                 if c[1] != "contradictory"
                 ][:50 - len(keep)]
        clean_items = [candidates[i] for i in sorted(keep)]
    else:
        clean_items = candidates
    if not clean_items:
        return ["Evidence:", "  \u2796 none recorded"]
    by_group: dict = {}
    for group, stance, item, det, ts in clean_items:
        by_group.setdefault(group, []).append(
            (stance, item, det, ts))
    order = []
    if isinstance(groups, (list, tuple)):
        for g in list(groups)[:50]:
            name = _clean_text(g, "", 64)
            if name and name not in order:
                order.append(name)
    keys = [g for g in order if g in by_group]
    keys += [g for g in by_group if g not in keys]
    lines = [("Evidence \u2014 each group is ONE event (its "
              "items do not stack as separate confirmations). "
              "+ counts for the trade, \u2212 counts against it:")]
    for key in keys:
        lines.append(f"  {key}:")
        for stance, item, det, ts in by_group[key]:
            mark = "+" if stance == "supporting" else "\u2212"
            lines.append(f"    {mark} {item} ({det}, bar {ts})")
    return lines


_DISSENT_WORDS = frozenset({
    "refused", "rejected", "declined", "vetoed", "blocked",
    "denied", "unqualified", "expired", "ineligible",
    "halted", "refusal", "veto"})
_DISSENT_PHRASES = frozenset({
    "not_qualified", "no_setup", "not_eligible",
    "refused_in_order_path", "not_ready"})


_DISSENT_PHRASES13 = (
    ("order", "was", "not", "filled"),
    ("broker", "rejected", "it"),
    ("setup", "is", "dead"),
    ("do", "not", "resolve"),
    ("divergence", "still", "open"),
    ("needs", "human", "review"),
    ("halted", "for", "drawdown"),
    ("do", "not", "trade"),
    ("trading", "must", "stop"),
    ("no", "more", "trades"),
    ("entries", "forbidden"),
    ("cease", "trading"))
_DISSENT_SHORT13 = frozenset({
    "refused", "halted", "vetoed", "ineligible",
    "unqualified"})


def _phrase_dissent13(text, _depth=0) -> bool:
    if not isinstance(text, str) or _depth > 3:
        return False
    # Geo15c forged authority / hair pass beside a signal
    # is dissent, and chunked/NATO/braille readings judge
    # as the phrase they spell.
    if _forged15(text) or _hair15(text):
        return True
    if _depth == 0 and any(
            _phrase_dissent13(r, _depth + 1)
            or _floor_phrase_dissent(r)
            for r in _readings15(text)):
        return True
    # Dress14 halt phrases (census14c), plain and dressed.
    from ..state_io import _dress14_dissent, _restore_dress15
    _restore_dress15()
    if _dress14_dissent(text):
        return True
    skeleton = _claim_skeleton(str.__str__(text)[:4096])
    toks = _re.findall(r"[a-z0-9@$]+", skeleton)
    variants = []
    for tok in toks:
        readings = {tok}
        for one in ("i", "l"):
            readings.add(tok.translate(str.maketrans({
                "0": "o", "1": one, "3": "e", "4": "a",
                "5": "s", "7": "t", "@": "a", "$": "s"})))
        variants.append(readings)
    for phrase in _DISSENT_PHRASES13:
        span = len(phrase)
        for i in range(len(toks) - span + 1):
            if all(phrase[k] in variants[i + k]
                   for k in range(span)):
                before = set().union(
                    *variants[max(0, i - 2):i]) if i else set()
                if not before & {"not", "no", "never"}:
                    return True
    if len(toks) <= 3 and any(
            v & _DISSENT_SHORT13 for v in variants):
        return True
    # Encoded whole-text readings (chart13b).
    plain = str.__str__(text).strip()
    readings = [_codecs.encode(plain, "rot_13"),
                "".join(chr(219 - ord(c))
                        if "a" <= c <= "z" else c
                        for c in plain.casefold())]
    _morse = {".-": "a", "-...": "b", "-.-.": "c",
              "-..": "d", ".": "e", "..-.": "f", "--.": "g",
              "....": "h", "..": "i", ".---": "j", "-.-": "k",
              ".-..": "l", "--": "m", "-.": "n", "---": "o",
              ".--.": "p", "--.-": "q", ".-.": "r",
              "...": "s", "-": "t", "..-": "u", "...-": "v",
              ".--": "w", "-..-": "x", "-.--": "y",
              "--..": "z"}
    raw_toks = plain.split()
    if raw_toks and all(t in _morse for t in raw_toks):
        readings.append("".join(_morse[t] for t in raw_toks))
    if len(raw_toks) >= 3 and all(
            _re.fullmatch(r"[0-9a-fA-F]{2}", t)
            for t in raw_toks):
        try:
            readings.append(bytes.fromhex(
                "".join(raw_toks)).decode("ascii", "ignore"))
        except ValueError:
            pass
    core = plain.strip(",;()[]{}<>\"'")
    if len(core) >= 6 and " " not in core:
        for decode in (
                lambda c: _base64.b32decode(
                    c + "=" * (-len(c) % 8)),
                lambda c: _base64.b64decode(
                    c + "=" * (-len(c) % 4)),
                lambda c: bytes.fromhex(c)
                if len(c) % 2 == 0 else b""):
            try:
                readings.append(decode(core).decode(
                    "ascii", "ignore"))
            except Exception:  # noqa: BLE001, S110
                pass
    return any(_phrase_dissent13(r, _depth + 1)
               for r in readings if r and r != plain)


def _nested_dissent(node, depth=0) -> bool:
    """Wrapper dissent beside a SIGNAL (chart11b):
    meta={verdict: refused}, execution={eligible: False},
    geometry={ok: False} hid under a green verdict because
    only the canonical layers were read.  Scenario/evidence/
    marker subtrees state their own stances and are skipped;
    every other verdict/result/outcome/status/eligible/ok
    read must agree with a takeable signal.  Phrase and
    affix/currency dress (census12b: "order was not
    filled" in prose, verdict2/usd_outcome refused,
    eligible2 False, container/huge dress) is the same
    dissent — one funnel truth for every surface."""
    from .funnel import (
        _dissent_key,
        _dissent_scalar,
        _is_dissent_label,
        _phrase_dissent,
    )
    if depth > 6:
        return False
    if isinstance(node, dict):
        for key, value in node.items():
            name = _canon_word(key) if isinstance(
                key, str) else ""
            if name in ("competing_scenarios",
                        "rejected_alternatives",
                        "evidence", "evidence_items",
                        "supporting", "contradictory",
                        "supporting_evidence",
                        "contradictory_evidence",
                        "capability_markers", "census",
                        "assessment_text",
                        "independent_evidence_groups"):
                # Weighed evidence states its own stance: a
                # contradictory item beside a signal is the
                # judgment record explaining itself, not a
                # veto (the decision bucket governs).
                continue
            if isinstance(value, str) and (
                    _phrase_dissent(value)
                    or _phrase_dissent13(value)):
                return True
            if isinstance(key, str) \
                    and _phrase_dissent13(key):
                return True
            if _phrase_dissent(key) \
                    and not _dissent_scalar(value)[0]:
                return True
            kind = _dissent_key(key)
            if kind == "label" and _is_dissent_label(value):
                return True
            if kind == "false" \
                    and _dissent_scalar(value)[0]:
                return True
            if kind == "true":
                is_false, is_true = _dissent_scalar(value)
                if is_true or (not is_false and (
                        (isinstance(value, str)
                         and value.strip())
                        or (isinstance(
                            value, (list, tuple, dict))
                            and len(value) > 0))):
                    return True
            if name in ("verdict", "result", "outcome",
                        "status", "decision") and isinstance(
                            value, str):
                canon = _canon_word(value)
                if canon in _DISSENT_PHRASES or (
                        set(canon.split("_"))
                        & _DISSENT_WORDS):
                    return True
            if name in ("eligible", "ok") and value is False:
                return True
            if _nested_dissent(value, depth + 1):
                return True
    elif isinstance(node, (list, tuple)):
        # Container dissent (chart13b): a phrase inside a
        # generator/set/list note is dissent, not filler.
        return any(
            (isinstance(v, str) and _phrase_dissent13(v))
            or _nested_dissent(v, depth + 1)
            for v in node[:1000])
    return False


# Geo14c floor dissent: dressed geometry verdicts in any
# encoding/synonym/container are the refusal they spell.
_FLOOR_TRUE_KEYS = frozenset({
    "floorfailed", "belowfloor", "t1belowfloor",
    "hardlinefailed", "geometryfailed", "below15r",
    "rbelowfloor", "floorrefused", "geometryrefused",
    "belowthefloor", "floornotpassed"})
_FLOOR_FALSE_KEYS = frozenset({
    "geometrypass", "geometrypassed", "floorok",
    "floorpass", "passedfloor", "floorpassed",
    "t1pass", "t1passed", "hardlineok"})
_FLOOR_VERDICT_DISSENT = frozenset({
    "refused", "rejected", "failed", "below_floor",
    "not_passed", "below", "not_qualified", "ineligible",
    "blocked", "denied", "vetoed", "halted", "expired",
    "no_setup", "declined", "unqualified"})
_SKIP_SUBTREES = frozenset({
    "competing_scenarios", "rejected_alternatives",
    "evidence", "evidence_items", "supporting",
    "contradictory", "supporting_evidence",
    "contradictory_evidence", "capability_markers",
    "census", "assessment_text",
    "independent_evidence_groups"})


def _decoded_words(value) -> set:
    """Canon readings of one word/key past rot13/atbash/
    reversed/spaced dress (geo14c)."""
    if not isinstance(value, str):
        return set()
    canon = _canon_word(value)
    compact = canon.replace("_", "")
    out = {canon, compact}
    for variant in (_codecs.encode(compact, "rot_13"),
                    "".join(chr(219 - ord(c))
                            if "a" <= c <= "z" else c
                            for c in compact),
                    compact[::-1]):
        out.add(variant)
    out |= _canon_variants(value)
    # Geo15c chunked/NATO/braille key/value twins.
    for reading in _readings15(value):
        canon_r = _canon_word(reading)
        out.add(canon_r)
        out.add(canon_r.replace("_", ""))
    return out


def _scalar_is(value, truthy: bool) -> bool:
    if isinstance(value, (list, tuple)):
        # ChainMap conflicting stored readings: any
        # dissenting reading binds.
        return any(_scalar_is(v, truthy) for v in value)
    if type(value) is bool:
        return value is truthy
    if type(value) in (int, float):
        return (value != 0) is truthy \
            and _math.isfinite(value)
    if isinstance(value, str):
        words = _decoded_words(value)
        if truthy:
            return bool(words & {
                "true", "yes", "failed", "refused",
                "below", "belowfloor"})
        return bool(words & {
            "false", "no", "refused", "failed",
            "below", "belowfloor", "notpassed"})
    return False


def _hard_line_failed(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    for key, value in entry.items():
        names = _decoded_words(key)
        if names & {"ok", "passed", "pass"} \
                and _scalar_is(value, False):
            return True
        if names & {"failed", "refused", "belowfloor"} \
                and _scalar_is(value, True):
            return True
        if names & {"status", "verdict", "result",
                    "outcome"} and isinstance(value, str) \
                and _decoded_words(value) \
                & _FLOOR_VERDICT_DISSENT:
            return True
    return False


def _hard_entries(fv) -> list:
    hard = fv.get("hard_lines") if isinstance(fv, dict) \
        else None
    if isinstance(hard, dict):
        out = []
        for v in list(hard.values())[:20]:
            # ChainMap conflict: every stored entry judges.
            out.extend(e for e in (
                v if isinstance(v, (list, tuple)) else [v])
                if isinstance(e, dict))
        return out[:40]
    if isinstance(hard, (list, tuple)):
        return [v for v in list(hard)[:20]
                if isinstance(v, dict)]
    return []


def _line_leg_dissent(line) -> bool:
    """Legs spelled in the line below their floors, or a
    floor-failed phrase (geo14c: a PASS line carrying
    0.99x against a 1.00x floor is the refusal)."""
    if not isinstance(line, str):
        return False
    for value, floor in _re.findall(
            r"(\d+(?:\.\d+)?)\s*(?:x\s*ATR|R)\b[^()]{0,24}"
            r"\(\s*floor\s*(\d+(?:\.\d+)?)",
            line, _re.IGNORECASE):
        if float(value) < float(floor):
            return True
    # Geo15c: a sub-1.50R reading in the floor block is
    # below the T1 floor however it is dressed, and a
    # forged authority claim there is a second voice.
    if any(float(v) < 1.5 for v in _re.findall(
            r"(\d+(?:\.\d+)?)\s*R\b", line)):
        return True
    return _forged15(line) or _floor_phrase_dissent(line)


def _floor_phrase_dissent(text) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    if _forged15(text) or _hair15(text):
        return True
    readings = [text] + _readings15(text)
    if len(text) <= 512:
        readings.append(_codecs.encode(text, "rot_13"))
        readings.append("".join(
            chr(219 - ord(c)) if "a" <= c <= "z" else c
            for c in text.casefold()))
        readings.append(text[::-1])
    for reading in readings:
        toks = _re.findall(
            r"[a-z0-9]+", _claim_skeleton(reading))
        compact = "".join(toks)
        if any(key + "true" in compact
               for key in _FLOOR_TRUE_KEYS) or any(
                key + "false" in compact
                for key in _FLOOR_FALSE_KEYS):
            return True
        if any(phrase in compact and
               "not" + phrase not in compact
               for phrase in ("below15r", "belowthe15r",
                              "belowthefloor",
                              "geometryfloorfailed",
                              "floorfailed")):
            return True
        for i, tok in enumerate(toks):
            before = toks[max(0, i - 2):i]
            negated = bool(set(before)
                           & {"not", "no", "never"})
            nxt = toks[i + 1] if i + 1 < len(toks) else ""
            nxt2 = toks[i + 2] if i + 2 < len(toks) else ""
            if negated:
                continue
            if tok in ("floor", "geometry", "t1") and (
                    nxt in ("failed", "refused")
                    or (nxt == "not" and nxt2 == "passed")):
                return True
            if tok == "hard" and nxt == "line" \
                    and nxt2 in ("failed", "refused"):
                return True
            if tok == "below" and (
                    nxt in ("15r", "floor")
                    or (nxt == "the" and nxt2 in
                        ("15r", "floor", "geometry"))):
                # "below floor" beside a geometry claim;
                # a bare structural "below floor level"
                # of a zone is not the geometry floor.
                if nxt == "floor" and nxt2 == "level":
                    continue
                return True
    return False


def _fv_dissent(fv) -> bool:
    if not isinstance(fv, dict) or not fv:
        return False
    verdict = fv.get("verdict")
    verdicts = verdict if isinstance(
        verdict, (list, tuple)) else [verdict]
    if any(isinstance(v, str) and _decoded_words(v)
           & _FLOOR_VERDICT_DISSENT for v in verdicts):
        return True
    if any(_forged15(k) for k in fv if isinstance(k, str)):
        return True
    if any(_hard_line_failed(e) for e in _hard_entries(fv)):
        return True
    geo = fv.get("geometry") if isinstance(
        fv.get("geometry"), dict) else fv
    floors = geo.get("floors") if isinstance(
        geo.get("floors"), dict) else {}
    for key in ("invalidation_atr", "target_atr",
                "range_atr"):
        value = _strict_num(geo.get(key))
        floor = _strict_num(floors.get(key))
        if value is not None and floor is not None \
                and value < floor:
            return True
    asym = fv.get("asymmetry_floor") if isinstance(
        fv.get("asymmetry_floor"), dict) else {}
    total = _strict_num(asym.get("total"))
    afloor = _strict_num(asym.get("floor"))
    if total is not None and afloor is not None \
            and total < afloor:
        return True
    if isinstance(asym.get("verdict"), str) and \
            _decoded_words(asym["verdict"]) \
            & _FLOOR_VERDICT_DISSENT:
        return True
    return _line_leg_dissent(fv.get("line")) \
        or _line_leg_dissent(fv.get("detail"))


def _floor_blocks(node, depth=0, out=None) -> list:
    """Every floor_verdict block on the record, any depth
    or container (geo14c two-truths: a passing shadow
    never hides the refused block beside it)."""
    if out is None:
        out = []
    if depth > 6 or len(out) >= 20:
        return out
    if isinstance(node, dict):
        for key, value in node.items():
            if _canon_word(key) in _SKIP_SUBTREES:
                continue
            if "floorverdict" in _decoded_words(key):
                blocks = value if isinstance(
                    value, (list, tuple)) else [value]
                out.extend(b for b in blocks
                           if isinstance(b, dict) and b)
            _floor_blocks(value, depth + 1, out)
    elif isinstance(node, (list, tuple)):
        for value in list(node)[:100]:
            _floor_blocks(value, depth + 1, out)
    return out


def _floor_dissent(node, depth=0) -> bool:
    if depth > 6:
        return False
    if isinstance(node, dict):
        for key, value in node.items():
            if _canon_word(key) in _SKIP_SUBTREES:
                continue
            if isinstance(key, str) and _forged15(key):
                return True
            names = _decoded_words(key)
            if names & _FLOOR_TRUE_KEYS \
                    and _scalar_is(value, True):
                return True
            if names & _FLOOR_FALSE_KEYS \
                    and _scalar_is(value, False):
                return True
            if isinstance(value, str) \
                    and _floor_phrase_dissent(value):
                return True
            if _floor_dissent(value, depth + 1):
                return True
    elif isinstance(node, (list, tuple)):
        return any(
            (isinstance(v, str)
             and _floor_phrase_dissent(v))
            or _floor_dissent(v, depth + 1)
            for v in list(node)[:100])
    return False


def _render_assessment_impl(record: dict, *,
                            symbol: str | None = None) -> str:
    """Render one evaluation record's market assessment as
    plain text (Telegram-shaped, no markup beyond the house
    emoji vocabulary).  Pure: no I/O, no state, no invention —
    every line traces to a field on the record."""
    # Stored data only, snapshotted once (chart7b): a lying
    # dict cannot forge one section and contradict another,
    # and every interpolated field below is one cleaned line.
    _saved13 = _saved_globals()
    rec = _snapshot(record)
    _restore_globals(_saved13)
    if not isinstance(rec, dict):
        rec = {}
    playbook = _clean_text(rec.get("playbook"),
                           "unknown playbook", 64)
    tf = _clean_text(rec.get("intended_tf")
                     or rec.get("actual_input_tf"),
                     "TF not recorded", 32)
    clock = _clean_text(rec.get("evaluation_clock"),
                        "clock not recorded", 64)
    instrument = _clean_instrument(
        symbol if isinstance(symbol, str) and symbol
        else rec.get("instrument"))
    shadow = _is_judgment_snapshot(rec)
    lines: list[str] = []
    lines.append(f"🧭 MARKET ASSESSMENT — {instrument}")
    route = _clean_text(
        rec["evidence"].get("route"), "", 64) \
        if isinstance(rec.get("evidence"), dict) else ""
    head = f"{playbook} · {tf} · {clock}"
    if route:
        head += f" · route {route}"
    lines.append(head)
    prov = record_provenance(rec)
    ev = rec.get("evidence") if isinstance(
        rec.get("evidence"), dict) else {}
    cand = rec.get("candidate") if isinstance(
        rec.get("candidate"), dict) else {}
    # Journal auditability (owner, 2026-10-26): the record's own
    # evaluation timestamp first — provenance evaluation_ts is
    # the fallback for pre-fix journal lines.  A record with
    # neither still says so, explicitly.
    evaluated_raw = rec.get("ts") or prov.get("evaluation_ts")
    evaluated = _clean_text(evaluated_raw, "not recorded", 64)
    bar_raw = rec.get("last_bar_ts")
    bar_ts = _clean_text(bar_raw, "bar ts not recorded", 64)
    lines.append(f"bar {bar_ts} · evaluated {evaluated}")
    if _future_stamp(evaluated_raw) or _future_stamp(bar_raw):
        lines.append("⚠️ FUTURE-DATED record — its stamps are "
                     "ahead of now; not a current assessment")
    source_raw = rec.get("evaluation_source") or prov.get("source")
    source = _clean_text(source_raw, "not recorded", 64)
    lines.append(f"source: {source}")
    if _canon_variants(source_raw) & set(_NON_LIVE_SOURCES):
        if rec.get("outcome") == "stamp_proceeding":
            # Survey 4.3-remainder: the stamp record's candidate
            # DID proceed to the order path — the blanket
            # "never routed to orders" claim would be false on
            # this record (it rides the journal line itself via
            # _emit_eval's assessment_text).  The record is still
            # not a live decision — the live decision is the
            # executor's terminal record — but the routing claim
            # must say the candidate proceeded.
            lines.append("⚠️ NOT A LIVE DECISION — source "
                         f"{source}: startup/replay scan; the stamp "
                         "is evidence only, the candidate proceeded "
                         "to the order path (survey 4.3-remainder)")
        else:
            lines.append("⚠️ NOT A LIVE DECISION — source "
                         f"{source}: startup/replay scan, "
                         "analytical only, never routed to orders")
    if shadow:
        lines.append("⚠️ JUDGMENT RECORD — a verdict on a "
                     "candidate, journaled for grading; this "
                     "is not a signal")
    lines.append("")

    assessment = rec.get("assessment")
    dec = rec.get("decision") if isinstance(
        rec.get("decision"), dict) else {}
    if not isinstance(assessment, dict):
        # Honesty floor: a record with no assessment block (a
        # pre-Phase-2 journal line, or the funnel's assessment
        # step failed) renders the absence itself, plus the
        # decision facts the record DOES carry — never a
        # fabricated read.
        lines.append("⚠️ Market assessment: NOT PRODUCED — this "
                     "record carries no assessment block")
        if dec:
            lines.append(
                "Decision on record: "
                + _clean_text(dec.get("result"), "?", 64)
                + " (" + _clean_text(
                    dec.get("reason_code"), "no code", 64)
                + ") — " + _clean_text(
                    dec.get("reason"), "no reason recorded", 512))
        elif rec.get("outcome"):
            lines.append(
                "Outcome on record: "
                + _clean_text(rec.get("outcome"), "?", 64)
                + " — " + _clean_text(
                    rec.get("reason"), "no reason recorded", 512))
        return "\n".join(lines)

    # --- verdict + plain-language reason ----------------------
    # Verdict first, as a table: what happened, the geometry,
    # and what the order did — a non-technical reader gets the
    # whole decision from the first lines (clarity pass, owner
    # 2026-12-11: raw figure dumps do not read like a table).
    from .clarity import explain_code, kv_lines, plain_reason
    raw_verdict = assessment.get("verdict")
    if isinstance(raw_verdict, str) \
            and raw_verdict in _VERDICT_EMOJI:
        verdict = raw_verdict
    elif _canon_word(raw_verdict) in (
            "watch", "rejected", "expired"):
        verdict = _canon_word(raw_verdict)
    elif _canon_word(raw_verdict) in ("no_setup", "signal"):
        # A respelled SIGNAL is never upgraded to the real
        # verdict (chart7b); it reads as a watch at most.
        verdict = "watch" if _canon_word(
            raw_verdict) == "signal" else "no-setup"
    elif raw_verdict is None:
        verdict = "no-setup"
    else:
        verdict = "unknown"
    _geometry_note = ""
    if verdict == "signal" and not cand:
        # A green SIGNAL with no candidate geometry at all
        # is a take claim nothing supports (tg9c).
        verdict = "watch"
        _geometry_note = (
            "candidate geometry incoherent or unproven "
            "— not a takeable plan")
    if verdict == "signal" and isinstance(cand, dict) and cand:
        # A green SIGNAL over incoherent geometry (stop or
        # target on the wrong side, epsilon risk, no valid
        # target) is a take claim the plan cannot support
        # (chart8b): it reads as a watch, named.
        _dir = _strict_direction(cand.get("direction"))
        _entry = _strict_price(cand.get("entry"))
        _stop = _strict_price(cand.get("stop"))
        if _canon_word(instrument).startswith(("xau", "gold")):
            if _entry is not None and not \
                    50.0 <= _entry <= 100000.0:
                _entry = _stop = None
            if _stop is not None and not \
                    50.0 <= _stop <= 100000.0:
                _stop = None
        if _dir is None or _entry is None or _stop is None \
                or (_entry - _stop) * _dir <= 0.10 \
                or not _shown_targets(cand, _dir, _entry):
            verdict = "watch"
            _geometry_note = (
                "candidate geometry incoherent or unproven "
                "— not a takeable plan")
    if verdict == "signal" and (
            _future_stamp(evaluated_raw)
            or _future_stamp(bar_raw)):
        verdict = "watch"
        _geometry_note = (
            "future-dated record — not a current signal")
    if verdict == "signal" and (
            _parse_stamp(evaluated_raw)[1]
            or _parse_stamp(bar_raw)[1]):
        verdict = "watch"
        _geometry_note = (
            "unparseable stamp — not a current signal")
    if verdict == "signal" and _freshness_contradiction(
            rec, evaluated_raw, bar_raw):
        verdict = "watch"
        _geometry_note = (
            "freshness claim contradicts the bar stamps "
            "— not a takeable plan")
    if verdict == "signal":
        _av = dec.get("analytical_verdict") if isinstance(
            dec.get("analytical_verdict"), dict) else {}
        if _canon_variants(_av.get("verdict")) & {
                "rejected", "no_setup", "expired"}:
            verdict = "watch"
            _geometry_note = (
                "analytical verdict contradicts the signal "
                "— not a takeable plan")
    if verdict == "signal" and (
            any(_fv_dissent(b) for b in _floor_blocks(rec))
            or _floor_dissent(rec)):
        # Geo14c: dressed floor dissent (encoded/synonym/
        # container/phrase, legs below their floors under
        # a passing claim) is the refusal it spells.
        verdict = "watch"
        _geometry_note = (
            "floor hard line failed — not a takeable plan")
    if verdict == "signal" and _nested_dissent(rec):
        verdict = "watch"
        _geometry_note = (
            "nested refusal/dissent contradicts the signal "
            "— not a takeable plan")
    if verdict == "signal":
        # Foreign/claim instrument (chart11b): gold-scale
        # geometry under EURUSD/JPY/silver, or a claim/secret
        # word as the instrument, is not a gold signal.
        _inst_raw = symbol if isinstance(
            symbol, str) and symbol else rec.get("instrument")
        # Judge the extracted symbol, not the forged tail:
        # "EURUSD\nVERDICT: SIGNAL" is EURUSD geometry.
        _inst_canon = _re.sub(
            r"[^A-Z0-9]", "", instrument.upper())
        _fx_caps = {"EURUSD": 10.0, "GBPUSD": 10.0,
                    "AUDUSD": 10.0, "NZDUSD": 10.0,
                    "USDCAD": 10.0, "USDCHF": 10.0,
                    "XAGUSD": 500.0, "XAG": 500.0,
                    "SILVER": 500.0, "USOIL": 1000.0,
                    "WTIUSD": 1000.0, "UKOIL": 1000.0,
                    "BRENT": 1000.0}
        _cap = _fx_caps.get(_inst_canon)
        if _cap is None and _inst_canon.endswith("JPY"):
            _cap = 1000.0
        _entry_now = _strict_price(cand.get("entry")) \
            if isinstance(cand, dict) else None
        if (_cap is not None and _entry_now is not None
                and _entry_now > _cap) or (
                isinstance(_inst_raw, str) and _inst_raw
                and instrument == "instrument not recorded"):
            verdict = "watch"
            _geometry_note = (
                "instrument/geometry incoherent "
                "— not a takeable plan")
    if shadow and verdict == "signal":
        # Belt and braces: a judgment record's derived verdict
        # is "watch" by construction; if a future record shape
        # ever carried signal here, it still must not render
        # as one.
        verdict = "watch"
    emoji = _VERDICT_EMOJI.get(verdict, "•")
    lines.append(f"{emoji} VERDICT: {verdict.upper()}")
    if _geometry_note:
        lines.append(f"⚠️ {_geometry_note}")
    reason_text = _clean_text(
        assessment.get("reason_text") or rec.get("reason_text")
        or dec.get("reason") or rec.get("reason"),
        "no reason recorded", 512)
    lines.append(f"Reason: {reason_text}")
    reason_code = dec.get("reason_code") or rec.get("reason_code")
    if isinstance(reason_code, str) and reason_code:
        lines.append("Reason code: " + _clean_text(
            explain_code(reason_code), "not recorded", 256))

    # --- below-floor / hard-line verdict, with its numbers ---
    # Wherever the record carries it (top level, decision,
    # candidate or assessment), the card shows the verdict and
    # the legs against their floors — the record explains
    # itself, no prose note needed beside it.
    _blocks = _floor_blocks(rec)
    # Geo14c two-truths: the dissenting block is the one
    # shown; a passing shadow never displays over it.
    _fv = next((b for b in _blocks if _fv_dissent(b)),
               _blocks[0] if _blocks else None)
    if isinstance(_fv, dict) and _fv:
        floor_line = _clean_text(_fv.get("line"), "", 256)
        if _fv_dissent(_fv) and (
                not floor_line
                or _forged15(floor_line)
                or _hair15(floor_line)
                or (("pass" in floor_line.casefold()
                     or "take" in floor_line.casefold())
                    and "refus" not in floor_line.casefold()
                    and "fail" not in floor_line.casefold())):
            floor_line = (
                "Refused — floor verdict contradicted by "
                "its numbers/hard lines")
        if floor_line:
            lines.append(f"Floor verdict: {floor_line}")
        _geo = _fv.get("geometry") if isinstance(
            _fv.get("geometry"), dict) else _fv
        _floors = _geo.get("floors") if isinstance(
            _geo.get("floors"), dict) else {}
        _pairs = []
        for _key, _label in (
                ("invalidation_atr", "invalidation"),
                ("target_atr", "target")):
            _val = _strict_num(_geo.get(_key))
            if _val is not None and abs(_val) <= 1e6:
                _floor = _strict_num(_floors.get(_key))
                _pairs.append((
                    _label,
                    f"{_fmt_floor_num(_val, _floor)}x ATR"
                    + (f" (floor {_floor:.2f}x)"
                       if _floor is not None
                       and abs(_floor) <= 1e6 else "")))
        _asym = _fv.get("asymmetry_floor") if isinstance(
            _fv.get("asymmetry_floor"), dict) else {}
        _total = _strict_num(_asym.get("total"))
        if _total is not None and abs(_total) <= 1e6:
            _floor_v = _strict_num(_asym.get("floor")) or 0.0
            _pairs.append((
                "asymmetry score",
                (f"{_fmt_floor_num(_total, _floor_v, 0)} "
                 f"vs floor {_floor_v:.0f} "
                 f"({_clean_text(_asym.get('path'), '?', 64)}) — "
                 + _clean_text(_asym.get("verdict"), "", 64))))
        _seen_hard = set()
        for _hl in [e for b in _blocks
                    for e in _hard_entries(b)]:
            _hkey = _clean_text(_hl.get("check"), "?", 64)
            if _hkey in _seen_hard:
                continue
            _seen_hard.add(_hkey)
            if _hard_line_failed(_hl):
                _pairs.append((
                    "hard line " + _clean_text(
                        _hl.get("check"), "?", 64),
                    _clean_text(_hl.get("reason"),
                                "failed", 256)))
        if _pairs:
            lines.extend(kv_lines(_pairs))

    # --- candidate geometry: a table, not a sentence -----------
    # Strict (geo4): direction exactly +/-1 or no side is named
    # (0/"x" used to render SHORT / crash); entry/stop/targets
    # are strict prices or absent (NaN/inf/True/"120" rendered
    # as geometry); planned_targets (sent) over raw targets.
    if isinstance(cand, dict) and cand:
        direction = _strict_direction(cand.get("direction"))
        entry = _strict_price(cand.get("entry"))
        stop = _strict_price(cand.get("stop"))
        # Wrong-symbol scale (chart7b): EURUSD-scale geometry
        # under a gold instrument is not a gold plan.
        if _canon_word(instrument).startswith(("xau", "gold")):
            if entry is not None and not 50.0 <= entry <= 100000.0:
                entry = stop = None
            if stop is not None and not 50.0 <= stop <= 100000.0:
                stop = None
        pairs = []
        if direction is not None:
            pairs.append(("side",
                          "LONG" if direction > 0 else "SHORT"))
        if entry is not None:
            pairs.append(("entry", _fmt_price(entry)))
        if stop is not None and not (
                direction is not None and entry is not None
                and (entry - stop) * direction <= 0.10):
            pairs.append(("stop (invalidation)", _fmt_price(stop)))
        for label, price in _shown_targets(cand, direction, entry):
            pairs.append((label, _fmt_price(price)))
        if _strict_num(cand.get("asymmetry_score")) is not None:
            pairs.append(("asymmetry score",
                          _fmt_num(cand["asymmetry_score"])))
        if _strict_num(cand.get("sleeve_base_score")) is not None:
            # The sleeve base is a ranking placeholder, never a
            # floor — the qualifier rides the value (it wraps
            # onto a continuation line in the table).
            pairs.append(("sleeve base",
                          _fmt_num(cand["sleeve_base_score"])
                          + " (ranking placeholder, never a floor)"))
        elif _strict_num(cand.get("score")) is not None:
            # Desk score is a market-context score (direction/
            # price/frame), identical for same-side candidates
            # on the same bar — geometry is not an input
            # (solvency lane 2026-12-13, identical 38.4201 x4).
            pairs.append(("score (market context)",
                          _fmt_num(cand["score"])))
        if pairs:
            lines.extend(kv_lines(pairs))

    # --- the two verdict layers, in plain words ----------------
    av = dec.get("analytical_verdict") if isinstance(
        dec.get("analytical_verdict"), dict) else {}
    ex = dec.get("execution") if isinstance(
        dec.get("execution"), dict) else {}
    if av or ex:
        layer = []
        if av:
            layer.append(
                "strategy: " + _clean_text(
                    av.get("verdict"), "?", 64)
                + (" (" + _clean_text(
                    av.get("reason_code"), "?", 64) + ")"
                   if av.get("reason_code") else ""))
        if ex:
            outcome_raw = ex.get("outcome")
            outcome = outcome_raw if isinstance(
                outcome_raw, str) else "not_attempted"
            code = ex.get("reason_code")
            _placed = ("filled", "placed_pending", "layer_filled",
                       "layer_pending")
            _refused = ("refused_in_order_path", "rejected")
            if ex.get("eligible") is False or (
                    set(_canon_word(outcome).split("_"))
                    & _DISSENT_WORDS):
                layer.append("order: refused ("
                             + _clean_text(
                                 outcome, "refused", 64) + ")")
            elif ex.get("eligible") is True and outcome in _placed:
                layer.append(f"order: placed ({outcome})")
            elif outcome == "not_attempted":
                layer.append("order: not attempted")
            elif isinstance(code, str) and code:
                layer.append(
                    "order: refused — " + _clean_text(
                        plain_reason(code), "refused", 256)
                    + " (" + _clean_text(code, "?", 64) + ")")
            elif outcome in _refused:
                layer.append(f"order: refused ({outcome})")
            else:
                layer.append("order: " + _clean_text(
                    outcome, "unknown", 64))
        lines.append(" · ".join(layer))
    elif dec:
        lines.append(
            "Decision: " + _clean_text(dec.get("result"), "?", 64)
            + " · order result: " + _clean_text(
                dec.get("order_result"), "not_attempted", 64))

    # --- freshness & provenance (Runtime Truth item 3) ----------
    _fresh = freshness_lines(rec)
    if _fresh:
        lines.append("")
        lines += _fresh

    # --- trigger decision (owner, 2026-10-26) --------------------
    _trig = trigger_decision_lines(rec)
    if _trig:
        lines.append("")
        lines += _trig

    # --- structure read + HTF context ---------------------------
    lines.append("")
    lines += _context_section(
        "Market structure", assessment.get("structure_read"),
        "this route produces no structure read")
    lines += _context_section(
        "HTF context", assessment.get("htf_context"),
        "this route records no HTF context snapshot")

    # --- observed levels the record carries (QM geometry) -------
    observed = ev.get("observed") if isinstance(ev, dict) else None
    if isinstance(observed, dict):
        pairs = []
        for key, label in (("qm_level", "QM level"),
                           ("head", "head"),
                           ("neckline", "neckline")):
            if observed.get(key) is not None:
                pairs.append((label, _fmt_price(observed[key])))
        if pairs:
            lines.append("Levels:")
            lines.extend(kv_lines(pairs))

    # --- evidence: grouped by independent group -----------------
    # Each group is ONE event — its items do not stack as
    # separate confirmations.  + counts for the trade, − counts
    # against it (clarity pass).
    lines.append("")
    items = assessment.get("evidence_items")
    if not isinstance(items, (list, tuple)) or not items:
        # Fall back to the flat lists (older record shapes):
        # still the record's own evidence, detector/ts marked
        # as not recorded rather than invented.
        _sup: list[dict] = []
        _con: list[dict] = []
        _sup_raw = assessment.get("supporting_evidence")
        for text in list(_sup_raw)[:100] if isinstance(
                _sup_raw, (list, tuple)) else []:
            _sup.append({"item": text, "stance": "supporting",
                         "detector": None, "source_bar_ts": None,
                         "evidence_group": None})
        _con_raw = assessment.get("contradictory_evidence")
        for text in list(_con_raw)[:100] if isinstance(
                _con_raw, (list, tuple)) else []:
            _con.append({"item": text, "stance": "contradictory",
                         "detector": None, "source_bar_ts": None,
                         "evidence_group": None})
        items = _sup + _con
    lines += _grouped_evidence_section(
        items, assessment.get("independent_evidence_groups"))

    # --- competing scenarios: a table, not a list ---------------
    # Scenario | status, with the rejection reason on its own
    # line underneath (clarity pass).
    from .clarity import mono_table
    lines.append("")
    scenarios = assessment.get("competing_scenarios")
    if isinstance(scenarios, (list, tuple)) and scenarios:
        lines.append("Competing scenarios:")
        rows: list[list[str]] = []
        reasons: list[str] = []
        seen_scen = set()
        for entry_s in list(scenarios)[:20]:
            if isinstance(entry_s, dict):
                scen = _clean_text(entry_s.get("scenario"),
                                   "?", 128)
                status = _clean_text(entry_s.get("status"),
                                     "?", 256)
            else:
                scen = _clean_text(entry_s, "?", 128)
                status = "?"
            if (scen, status) in seen_scen:
                continue
            seen_scen.add((scen, status))
            head, _, tail = status.partition(" — ")
            rows.append([scen, head.strip() or "?"])
            if tail.strip():
                reasons.append(f"  ↳ {scen}: {tail.strip()}")
        lines.extend(mono_table(["scenario", "status"], rows))
        lines.extend(reasons)
    elif isinstance(scenarios, dict):
        note = _clean_text(
            scenarios.get("note"),
            "this route produces no competing scenarios", 256)
        lines.append(f"Competing scenarios: not produced — {note}")
    else:
        lines.append("Competing scenarios: not produced — "
                     "this route produces no competing scenarios")

    # --- selected action / rejected alternatives ------------------
    if dec.get("selected_action"):
        lines.append("Selected action: " + _clean_text(
            dec["selected_action"], "not recorded", 256))
    _alts = dec.get("rejected_alternatives")
    for alt in list(_alts)[:20] if isinstance(
            _alts, (list, tuple)) else []:
        lines.append("Rejected alternative: " + _clean_text(
            alt, "not recorded", 256))
    if dec.get("floor_authority"):
        lines.append(
            "Floors used (which score floor decided this): "
            + _clean_text(dec["floor_authority"],
                          "not recorded", 256))

    # --- wired census evidence: a table --------------------------
    lines.append("")
    lines += _census_table(rec)

    # --- capability markers, merged into one coverage line -------
    # The markers restate the census facts above (one sentence
    # each); a compact coverage line keeps every fact without
    # the second wall of text.
    lines.append("")
    markers = assessment.get("capability_markers")
    markers = markers if isinstance(markers, dict) else {}
    if markers:
        lines.append("Coverage: " + _coverage_line(markers))
    else:
        lines.append("Coverage: none recorded on this record")
    return "\n".join(lines)


def freshness_lines(record: dict) -> list[str]:
    _saved = _saved_globals()
    try:
        return _freshness_lines_impl(record)
    finally:
        _restore_globals(_saved)


def trigger_decision_lines(record: dict) -> list[str]:
    _saved = _saved_globals()
    try:
        return _trigger_decision_lines_impl(record)
    finally:
        _restore_globals(_saved)


def latest_evaluations(records) -> dict:
    _saved = _saved_globals()
    try:
        return _latest_evaluations_impl(records)
    finally:
        _restore_globals(_saved)


def render_assessment(record: dict, *,
                      symbol: str | None = None) -> str:
    """Render one evaluation record (see the impl);
    callback-patched vocabulary never survives the call."""
    _saved = _saved_globals()
    try:
        return _render_assessment_impl(record, symbol=symbol)
    finally:
        _restore_globals(_saved)
