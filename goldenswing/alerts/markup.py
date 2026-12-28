"""Telegram HTML markup + lossless splitting for long bot messages.

Why this module exists (owner directive 2026-11-09): the bot's long
messages — /status with its forecast blocks above all — were being
CUT OFF.  The sender sliced any text over Telegram's 4096-char limit
to ``text[:4095] + "…"``, silently swallowing the tail (the owner's
screenshot ends mid-data at "72h up: unproven — top-band 1/2...").
Two fixes, both applied HERE, at the Telegram boundary, so every
producer (command replies, runner-pushed recaps, summaries) gets
the same standard and the plain-text sources stay untouched for
the other surfaces:

1. **Markup** — the plain structured text the codebase already
   writes (emoji section headers, backtick-monospace values,
   indented detail blocks) renders as Telegram HTML: section
   headers bold, backtick spans become ``<code>``, and the
   deep-detail blocks — the probability book's per-horizon lines,
   the forecast-trust per-band lines, the battery lines, the
   retrain-accrual lines — are wrapped in ``<blockquote
   expandable>`` so the message opens compact with the detail one
   tap away.  All dynamic text is HTML-escaped first; a literal
   ``<key>`` placeholder in usage text renders as ``<key>``, never
   as a tag.

2. **Lossless splitting** — expandable content still counts toward
   the 4096-char limit, so markup alone cannot fix overflow.  When
   a rendered message exceeds the limit it splits into multiple
   messages at SECTION boundaries (never mid-section when the
   section fits a message of its own, never mid-line, never an
   ellipsis).  A single section longer than the limit splits at
   line boundaries, with an open ``<blockquote>`` closed and
   reopened across the seam so every part is complete, balanced
   HTML on its own.

Facts are never altered: rendering changes presentation only, and
the split-integrity contract is that the parts, stripped of tags,
contain every source line exactly once.
"""
from __future__ import annotations

import hashlib
import html
import numbers
import re
import unicodedata
from typing import NamedTuple
from urllib.parse import unquote as _unquote

from .model import (
    _forged15,
    _hair15,
    _protect_registry_names,
    _readings15,
    _restore_registry_names,
    phrase_dissent,
    redact_alert_secrets,
)
from .narrator import _readings16 as _narrator16
from .narrator import _redact16_text

MESSAGE_LIMIT = 4096           # Telegram text-message hard limit
_CAPTION_LIMIT = 1024          # Telegram photo/document caption limit
_QUOTE_OPEN = "<blockquote expandable>"
_QUOTE_CLOSE = "</blockquote>"

# Markers that open a verdict/marker row, never a section: lines
# starting with these are content, not headers.
_MARKER_HEADS = {"🟢", "🔴", "🟡", "➖", "✅", "❌", "⚠️", "⏸", "⏸️",
                 "▶", "▶️", "⏭", "⏭️", "•", "-", "—",
                 # Check-mark respellings of a verdict head are
                 # content, never a bold section header (tg8c:
                 # "✔️ TAKE — LONG filled:" wore header bold).
                 "✔", "✔️", "☑", "☑️", "✓", "🟩", "⛔"}

# Sub-header openers whose MORE-INDENTED children are deep detail:
# the opener line itself stays visible; the children collapse into
# an expandable quote.
_DETAIL_HEADERS = (
    "probability book (F2",
    "forecast trust (E3",
    "battery (F3",
)

# Detail openers that are data lines themselves: the line AND its
# more-indented followers collapse together.
_DETAIL_LINES = (
    "retrain accrual:",
)

_SPAN_RE = re.compile(r"\*\*([^*`\n]+)\*\*|`([^`\n]+)`")
# C0 (except tab/newline), DEL + C1, bidi controls/isolates,
# Zl/Zp line/paragraph separators, BOM/soft-hyphen, lone
# surrogates: none may ride into a Telegram message (bidi
# spoofing / fake line breaks / transport poison).
_UNCLEAN_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u034f"
    "\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b\u200e\u200f"
    "\u202a-\u202e\u2060-\u206f"
    "\u2800\u3164"
    "\ufeff\uffa0\ufff9-\ufffb\ud800-\udfff"
    "\U000e0000-\U000e007f]")


_MARKER_UNCLEAN_RE = re.compile(
    "(?<=[*`])" + _UNCLEAN_RE.pattern + "+"
    "|" + _UNCLEAN_RE.pattern + "+(?=[*`])")

# Invisibles _UNCLEAN_RE must spare inside emoji/script text
# (ZWJ sequences, VS16 presentation, ZWNJ) still may not join
# two ASCII word characters into a fabricated token (tg8c:
# "TAKE\u200dfilled" / "TAKE\ufe0ffilled" rode invisible).
_JOINER_INVISIBLE_RE = re.compile(
    "(?<=[A-Za-z0-9])"
    "[\u200c\u200d\ufe00-\ufe0f\ufff0-\ufff8"
    "\U0001bca0-\U0001bca3\U000e0100-\U000e01ef]+"
    "(?=[A-Za-z0-9])")

# An unclean invisible BETWEEN word characters must not join
# them into a fabricated token either (tg9c: "T\u200bAKE" /
# "T\u2060AKE" cleaned to a rendered TAKE the source never
# showed as one word): it becomes a space, like the joiners.
# Only the invisible/format subset spaces: C0 controls, DEL/C1
# and lone surrogates are transport poison and still DROP
# exactly as the statuslat pin holds ("a\x00b" -> "ab",
# "hi\ud800there" -> "hithere") — tg9c's fabricated-token
# concern is the invisible dress a reader cannot see.
_UNCLEAN_JOINER_RE = re.compile(
    "(?<=[A-Za-z0-9])"
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e"
    "\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f"
    "\u2800\u3164\ufeff\uffa0\ufff9-\ufffb"
    "\U000e0000-\U000e007f]+"
    "(?=[A-Za-z0-9])")

# Strong secret shapes never ride the final Telegram boundary,
# whatever producer handed them over (tg9c): labelled values,
# provider keys, JWTs, bot tokens, URL credentials.  Ordinary
# prose mentioning a token with no value shape is untouched.
_SECRET_BOUNDARY_RE = re.compile(
    r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
    r"secret[\s_-]?key|private[\s_-]?key|token|secret|"
    r"password|passwd|authorization|bearer|cookie|"
    r"session[\s_-]?id|chat[\s_-]?id|owner[\s_-]?id|"
    r"mirror[\s_-]?id|account[\s_-]?id|passcode|iban|cvv|"
    r"otp|seed[\s_-]?phrase|recovery[\s_-]?phrase|"
    r"account[\s_-]?number|card[\s_-]?number|"
    r"sort[\s_-]?code|routing[\s_-]?number)"
    r"\s*(?:[:=]|\bis\b)\s*(?:basic\s+|bearer\s+)?\S+"
    r"|\bBearer\s+\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:sk_live_|sk_test_|sk-proj-|sk-|gh[pousr]_|"
    r"github_pat_|glpat-|xai-|hf_|npm_|pypi-|dop_v1_|"
    r"xox[baprs]-)[A-Za-z0-9_-]{8,}\b"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[A-Za-z0-9_-]{20,}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}\b"
    r"|://[^\s/@:]+:[^\s/@]+@")

#: Phrase secrets at the final boundary (tg13c): the
#: boundary regex redacted ONE token, so "password is
#: correct horse battery" / "wallet seed: alpha bravo"
#: rendered their tails, and 2fa/mfa/auth/one-time code
#: labels and Authorization Digest rode whole.  A phrase
#: label plus assignment redacts the whole clause; status
#: prose (reset/count/expired/...) survives.
_PHRASE_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])"
    r"((?:recovery|seed|secret|private|backup|wallet|pass)"
    r"[\s_-]phrase|wallet[\s_-]seed|seed[\s_-]words"
    r"|passphrase|password|passcode|pass[\s_-]code"
    r"|mnemonic"
    r"|(?:2fa|mfa|auth|one[\s_-]time|verification|security"
    r"|login|backup|recovery|reset|access|totp)[\s_-]code"
    r"|authorization)"
    r"(\s+(?:is|was)\s+|\s*[:=]\s*|\s+-\s+)"
    r"(?!(?:count|hint|reset|expired|changed|required"
    r"|incorrect|invalid|missing|empty|not|never|policy"
    r"|length|strength|manager|field|prompt|entry|screen"
    r"|format|valid|check)\b)"
    # tg14c: the clause tail stops at a protected
    # registry-name placeholder, never eating the name.
    r"(?:(?:basic|bearer|digest)\s+)?[^\n;|\ue010-\ue0ff]+")

_CLAIM_HEADS = frozenset({
    "take", "takes", "taken", "filled", "fills", "execute",
    "executed", "executing", "entered", "closed", "closes",
    "long", "longs", "short", "shorts", "buy", "buys",
    "sell", "sells", "live", "signal", "signals",
    "verdict", "rejected", "refused", "skipped", "blocked",
    "bought", "sold", "longing", "shorting", "untaken",
    "breakeven",
    # tg14c dressed TAKE/PASS: pass/passed/approved/
    # cleared/enter are weak heads (pass RATE, enter ZONE
    # stay honest titles); greenlit/took are strong below.
    "pass", "passed", "approved", "cleared", "enter",
    "greenlit", "took"})
_LEET_FOLD = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "@": "a", "$": "s", "l": "i", "|": "i"})
_SMALLCAPS_FOLD = str.maketrans(dict(zip(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ",
    "abcdefghijklmnoprstuvwyz")))


def _claim_tokens(text: str) -> list[str]:
    """Skeleton tokens past fullwidth/homoglyph/leet dress."""
    # Encoded/small-caps dress decodes for detection
    # (tg10c: "%54%41%4b%45" / "ᴛᴀᴋᴇ" wore header bold).
    # perf20c exact fast paths: unescape needs "&", unquote
    # needs "%" — without either the decode loop is identity;
    # ASCII then folds by lower alone (NFKD identity, no
    # M-category chars, small-caps keys non-ASCII).
    if "%" not in text and "&" not in text:
        if text.isascii():
            return [tok.translate(_LEET_FOLD) for tok in
                    re.findall(r"[a-z0-9@$|]+", text.lower())]
        decoded = text
    else:
        decoded = text
        for _ in range(3):
            nxt = _unquote(html.unescape(decoded))
            if nxt == decoded:
                break
            decoded = nxt
    folded = unicodedata.normalize(
        "NFKD", decoded).casefold().translate(_SMALLCAPS_FOLD)
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch).startswith("M")}
    if marks:
        folded = folded.translate(marks)
    return [tok.translate(_LEET_FOLD)
            for tok in re.findall(r"[a-z0-9@$|]+", folded)]


_STRONG_CLAIM_HEADS = frozenset({
    "take", "takes", "taken", "filled", "fills", "execute",
    "executed", "executing", "entered", "closed", "closes",
    "verdict", "rejected", "refused", "skipped", "blocked",
    "bought", "sold", "longing", "shorting", "untaken",
    "breakeven", "greenlit", "took"})
_CLAIM_COMPLEMENTS = frozenset({
    "filled", "taken", "long", "short", "buy", "sell",
    "now", "live", "signal", "executed", "closed",
    "trade", "position", "order", "open", "opened",
    "hit", "banked", "locked", "working", "on"})
_CLAIM_PAIRS = frozenset({
    ("not", "taken"), ("no", "trade"), ("order", "filled"),
    ("order", "executed"), ("position", "open"),
    ("position", "opened"), ("entry", "refused"),
    ("entry", "taken"), ("entry", "filled"),
    ("now", "long"), ("now", "short"), ("went", "long"),
    ("went", "short"), ("trade", "refused"),
    ("trade", "skipped"), ("trade", "blocked"),
    ("tp", "hit"), ("target", "hit"), ("sl", "hit"),
    ("stop", "loss"), ("stop", "hit"),
    ("breakeven", "hit"), ("partial", "banked"),
    ("trail", "locked"), ("in", "position"),
    ("open", "long"), ("open", "short"),
    ("position", "live"), ("entry", "live"),
    ("order", "live"), ("order", "working"),
    ("pending", "filled"), ("mt5", "open"),
    ("desk", "filled"), ("go", "long"), ("go", "short"),
    ("going", "long"), ("going", "short"),
    ("in", "trade"), ("trade", "on"), ("no", "take"),
    # tg14c TAKE/PASS synonym pairs.
    ("go", "ahead"), ("position", "taken"),
    ("trade", "taken"), ("fill", "confirmed"),
    ("confirmed", "fill"), ("we", "took"),
    ("entry", "approved"), ("checks", "passed"),
    ("floor", "passed"), ("geometry", "passed"),
    ("green", "light")})
# perf20c: leet-folded vocabularies are pure constants; they
# were rebuilt (4 set comprehensions of translates) on every
# _is_claim_line call — every header/detail line rendered.
_CLAIM_HEADS_FOLDED = frozenset(
    head.translate(_LEET_FOLD) for head in _CLAIM_HEADS)
_CLAIM_COMPLEMENTS_FOLDED = frozenset(
    c.translate(_LEET_FOLD) for c in _CLAIM_COMPLEMENTS)
_CLAIM_PAIRS_FOLDED = frozenset(
    (a.translate(_LEET_FOLD), b.translate(_LEET_FOLD))
    for a, b in _CLAIM_PAIRS)
_STRONG_CLAIM_HEADS_FOLDED = frozenset(
    h.translate(_LEET_FOLD) for h in _STRONG_CLAIM_HEADS)
_NOT_TAKEN_FOLDED = ["not", "taken".translate(_LEET_FOLD)]
_CLAIM_COMPOUNDS_FOLDED = frozenset(
    head + comp for head in _CLAIM_HEADS_FOLDED
    for comp in _CLAIM_COMPLEMENTS_FOLDED)


# Tel18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside telegram stems
# (mirror/owner/chat/alert/message/telegram/callback/
# command/identity/outcome/recipient/channel/execute)
# and census/geometry stems,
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
_TEL18_AUTH = frozenset((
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
_TEL18_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL18_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL18_HONEST_PAIR = _TEL18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_TEL18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel18_dechunk(body):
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


def _tel18_decodes(cand):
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


def _tel18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _tel18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL18_FOLD))
            out.add(decoded.translate(
                _TEL18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel18_dechunk(token):
        for word in _tel18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel18_dechunk(word):
                for word2 in _tel18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel18_transforms(low):
            out.add(word)
    return out


def _tel18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL18_MORSE for p in parts):
            return "".join(_TEL18_MORSE[p] for p in parts)
    return ""


def _tel18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL18_AUTH and b in _TEL18_STEM
                    and (a, b) not in _TEL18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL18_STEM and (
                        a, rest) not in _TEL18_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel18
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL18_DISSENT
                or compact in _TEL18_DISSENT
                or any(p in reading
                       for p in _TEL18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL18_HONEST_PAIR:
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



def _tel18_transforms_case(word):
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

def _tel18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel18_judge_reading(
            low, True, prose, secret_only)
    if _tel18_extra_bad(text, prose, secret_only):
        return True
    if _tel18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel18_morse_reading(text.strip())
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel18_transforms(
                            word.lower()):
                        if _tel18_judge_reading(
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
                for twin in _tel18_transforms_case(
                        cand_body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel18_transforms(body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel18_token_readings(label):
            if _tel18_judge_reading(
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
        for _reading in _tel18_token_readings(_head):
            if _reading in _TEL18_SECRET or \
                    _tel18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL18_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL18_AUTH
                    and tails & _TEL18_STEM):
                _auth17 = heads & _TEL18_AUTH
                _stem17 = tails & _TEL18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel18_token_readings(tokens[0]):
            if reading != low and _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _tel18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_TEL18_SKEL = {}
for _w in (_TEL18_AUTH | _TEL18_STEM | _TEL18_DISSENT
           | _TEL18_SECRET):
    _sk = _tel18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _TEL18_SKEL and _TEL18_SKEL[_sk] != _w:
            _TEL18_SKEL[_sk] = ""
        else:
            _TEL18_SKEL[_sk] = _w
_TEL18_SKEL = {k: v for k, v in _TEL18_SKEL.items() if v}
_TEL18_VOCAB = (_TEL18_AUTH | _TEL18_STEM
                | _TEL18_DISSENT | _TEL18_SECRET)


def _tel18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _TEL18_VOCAB or not word.isalpha():
        return ""
    hit = _TEL18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _TEL18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _TEL18_VOCAB:
            return cand
    return ""


def _tel18_codepoint_readings(text):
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


def _tel18_morse18_reading(text):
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
        if all(p in _TEL18_MORSE for p in norm):
            return "".join(_TEL18_MORSE[p] for p in norm)
    return ""


def _tel18_chunkrev_bodies(text):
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


def _tel18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _tel18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _tel18_codepoint_readings(token):
        out.add(word)
    morse = _tel18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _tel18_chunkrev_bodies(token):
        for word in _tel18_decodes(body):
            out.add(word.lower())
            for word2 in _tel18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _tel18_transforms_case(cand):
                for word in _tel18_decodes(twin):
                    out.add(word.lower())
    return out


def _tel18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_tel18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _tel18_judge_reading(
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
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note" for w in collapsed]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _tel18_codepoint_readings(text):
        if _tel18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_tel18_codepoint_readings(head))
            heads.add(_tel18_morse18_reading(head))
            heads |= _tel18_token_extra(head.strip())
            heads |= _tel18_token_readings(head.strip())
            if heads & _TEL18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _tel18_morse18_reading(text)
    if morse and _tel18_judge_reading(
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
                    _tel18_codepoint_readings(head.strip())
                    or _tel18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _TEL18_AUTH                         and tail.lower() not in _TEL18_STEM:
                    _heads = _tel18_token_readings(
                        head.strip())
                    _tails = _tel18_token_readings(
                        tail.strip())
                    if any(
                            a in _TEL18_AUTH
                            and b in _TEL18_STEM
                            and (a, b) not in
                            _TEL18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _tel18_token_extra(head.strip())
            heads |= set(_tel18_codepoint_readings(head))
            tails = _tel18_token_extra(tail.strip())
            tails |= set(_tel18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _TEL18_AUTH and b in _TEL18_STEM
                   and (a, b) not in _TEL18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _TEL18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _tel18_chunkrev_bodies(text):
        for word in _tel18_decodes(body):
            if _tel18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _tel18_decodes(word):
                if _tel18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _tel18_transforms_case(body):
                for word in _tel18_decodes(twin):
                    if _tel18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Tel17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside telegram stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_TEL17_AUTH = frozenset((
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
_TEL17_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL17_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel17_dechunk(body):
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


def _tel17_decodes(cand):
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


def _tel17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel17_token_readings(token):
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
            out.add(decoded.translate(_TEL17_FOLD))
            out.add(decoded.translate(
                _TEL17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel17_dechunk(token):
        for word in _tel17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel17_dechunk(word):
                for word2 in _tel17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel17_transforms(low):
            out.add(word)
    return out


def _tel17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL17_MORSE for p in parts):
            return "".join(_TEL17_MORSE[p] for p in parts)
    return ""


def _tel17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL17_AUTH and b in _TEL17_STEM
                    and (a, b) not in _TEL17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL17_STEM and (
                        a, rest) not in _TEL17_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel17
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL17_DISSENT
                or compact in _TEL17_DISSENT
                or any(p in reading
                       for p in _TEL17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL17_HONEST_PAIR:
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



def _tel17_transforms_case(word):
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

def _tel17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel17_judge_reading(
            low, True, prose, secret_only)
    if _tel17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel17_morse_reading(text.strip())
    if morse and _tel17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel17_transforms(
                            word.lower()):
                        if _tel17_judge_reading(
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
                for twin in _tel17_transforms_case(
                        cand_body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel17_transforms(body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel17_token_readings(label):
            if _tel17_judge_reading(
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
        for _reading in _tel17_token_readings(_head):
            if _reading in _TEL17_SECRET or \
                    _tel17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL17_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL17_AUTH
                    and tails & _TEL17_STEM):
                _auth17 = heads & _TEL17_AUTH
                _stem17 = tails & _TEL17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel17_token_readings(tokens[0]):
            if reading != low and _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _is_claim_line(text: str, _phrase=phrase_dissent,
                   _forged=_forged15, _hair=_hair15,
                   _readings=_readings15,
                   _heads=_CLAIM_HEADS_FOLDED,
                   _comps=_CLAIM_COMPLEMENTS_FOLDED,
                   _pairs=_CLAIM_PAIRS_FOLDED,
                   _strong=_STRONG_CLAIM_HEADS_FOLDED,
                   _compounds=_CLAIM_COMPOUNDS_FOLDED,
                   _not_taken=_NOT_TAKEN_FOLDED) -> bool:
    """A verdict/claim line in any dress (tg9c): TAKE / NOT
    TAKEN / FILLED / LIVE / SIGNAL opening the line, past a
    leading emoji/marker and leet/fullwidth respelling.

    Weak heads (live/signal/long/short/buy/sell) are ordinary
    title words too — "🎯 Live Setup" is the hub's own section
    header, not a LIVE claim (battery58): they claim only with
    a verdict complement ("LIVE filled", "SIGNAL LONG") or a
    claim separator ("LIVE — ...", "LIVE: ...").  Strong
    verdict verbs claim on their own."""
    if type(text) is str and (_tel17_bad(text) or _tel18_bad(text)):
        return True
    # Plain-English phrase dissent (tg12c) is a claim line:
    # never header bold, never collapsed into detail.
    if _phrase(text):
        return True
    # tg15c forged authority / sub-floor hair / encoded
    # PASS-TAKE dress is a claim line: never header
    # bold, never collapsed into detail.  Honest
    # counters (pass_rate=0.87) carry no such reading.
    if _forged(text) or _hair(text):
        return True
    _claim_words = {
        "pass", "passed", "take", "approved",
        "cleared", "filled", "confirmed"}
    _readings16 = list(_readings(text)) + \
        _narrator16(text)
    if (not set(re.findall(r"[a-z0-9]+", text.casefold()))
            & _claim_words and any(
            set(re.findall(r"[a-z0-9]+", r.casefold()))
            & _claim_words for r in _readings16)) or any(
            # tg16c: punycode/encoded dress whose plain
            # spelling already carries the claim segment
            # (xn--pass-) reads as the bare claim itself.
            set(re.findall(r"[a-z0-9]+", r.casefold()))
            and set(re.findall(r"[a-z0-9]+", r.casefold()))
            <= _claim_words for r in _readings16):
        # Encoded claim dress only: a plain honest
        # count ("12h: pass 40/44") is detail, and a
        # decoding beside it must not mint a claim
        # from the plain word it merely carries.
        return True
    tokens = _claim_tokens(text)
    if not tokens:
        return False
    heads = _heads
    complements = _comps
    # Synonym pairs / compound / reversed dress (tg10c:
    # ORDER FILLED, POSITION OPEN, TAKELONG, EKAT beside a
    # complement).
    pairs = _pairs
    # tg14c: a single-token compound (takelong/passlong)
    # claims with no second token to pair with.
    if tokens[0] in _compounds:
        return True
    if len(tokens) > 1 and (
            tuple(tokens[:2]) in pairs
            or (tokens[0][::-1] in heads
                and tokens[1] in complements)):
        return True
    if tokens[:2] == _not_taken:
        return True
    # Plain-English position claims (tg13c): "we are long",
    # "holding long", "trade is on", "in a trade",
    # "position is live", "long gold", "gold long",
    # "entry done" wore header bold and collapsed into
    # detail.  Honest titles survive: long/short TERM,
    # live SETUP, trade PLAN, position SIZING name no
    # held position.
    # Tokens are leet-folded (l -> i): "long" reads "iong".
    _side = ("iong", "short")
    if len(tokens) >= 3 and tokens[0] == "we" \
            and tokens[1] in ("are", "re") \
            and tokens[2] in _side:
        return True
    if len(tokens) >= 2 and tokens[0] in (
            "hoiding", "active", "running", "now") \
            and tokens[1] in _side:
        return True
    if tokens[:3] in (["trade", "is", "on"],
                      ["position", "is", "iive"],
                      ["position", "is", "open"],
                      ["in", "a", "trade"],
                      ["now", "in", "iong"],
                      ["now", "in", "short"],
                      # tg14c triple dress (folded).
                      ["in", "the", "trade"],
                      ["entry", "is", "iive"],
                      ["took", "the", "trade"],
                      ["aii", "checks", "passed"]):
        return True
    # tg14c: buy/sell gold now is a position claim like
    # long gold now; buy ZONE / sell PRESSURE stay titles.
    if len(tokens) >= 2 and tokens[0] in ("buy", "seii") \
            and tokens[1] in ("goid", "xauusd", "xau"):
        return True
    if len(tokens) >= 2 and (
            (tokens[0] in _side and tokens[1] in (
                "goid", "xauusd", "xau", "now"))
            or (tokens[0] in ("goid", "xauusd", "xau")
                and tokens[1] in _side)
            or (tokens[0] in ("entry", "order")
                and tokens[1] == "done")):
        return True
    if tokens[0] not in heads:
        return False
    strong = _strong
    if tokens[0] in strong or len(tokens) == 1:
        return True
    if tokens[1] in complements:
        return True
    return any(sep in text for sep in ("—", "–", ":", " - "))


def _exact_text(text) -> str | None:
    """The exact underlying str, else None (tg6c).

    A str subclass whose ``__contains__``/``split``/``strip``
    lie once passed ``escape_html`` unescaped (stored
    ``<b>hi</b>``, claimed no ``<``) and rendered claimed
    lines instead of its stored text — every consumer must
    read the same characters that ride to Telegram."""
    if type(text) is str:
        return text
    if isinstance(text, str):
        return str.__getitem__(text, slice(None))
    return None


_CLEAN_CACHE: dict = {}


def _clean_text(text) -> str:
    """Memoized seam (battery65): button labels/callbacks
    and status lines repeat across every live page and
    reply (~977 calls per /status details); short exact
    strings memoize in a bounded cache.  Long exact text
    memoizes too (battery80): one /status details reply
    cleaned the same 16k text three times, and the memo
    cap at 256 chars left every repeat at full regex cost.
    Long entries share the same bounded cache (a flood of
    distinct long texts stops memoizing at 512 entries,
    never grows it), non-str goes straight through.  Pure
    function — the cached value is the computed value."""
    if type(text) is str and len(text) <= 65536:
        # Checksummed cache (tg16c): a planted entry whose
        # checksum does not bind it to its key recomputes,
        # never rides as clean text.
        entry = _CLEAN_CACHE.get(text)
        if entry is not None:
            try:
                hit, checksum = entry
                if type(hit) is str and checksum == \
                        hashlib.sha256(
                            (text + "\0" + hit)
                            .encode()).hexdigest():
                    return hit
            except Exception:  # noqa: BLE001,S110
                pass
        result = _clean_text_uncached(text)
        sealed = (result, hashlib.sha256(
            (text + "\0" + result).encode()).hexdigest())
        if len(text) <= 256:
            if len(_CLEAN_CACHE) >= 8192:
                _CLEAN_CACHE.clear()
            _CLEAN_CACHE[text] = sealed
        elif len(_CLEAN_CACHE) < 512:
            _CLEAN_CACHE[text] = sealed
        return result
    return _clean_text_uncached(text)


# perf20c: exact char classes of _JOINER_INVISIBLE_RE /
# _UNCLEAN_RE as sets — a distinct-char intersection on a
# long status text is far cheaper than two regex scans
# that must fail at every position.
_JOINER_CHARS = frozenset(
    "\u200c\u200d"
    + "".join(chr(c) for c in range(0xFE00, 0xFE10))
    + "".join(chr(c) for c in range(0xFFF0, 0xFFF9))
    + "".join(chr(c) for c in range(0x1BCA0, 0x1BCA4))
    + "".join(chr(c) for c in range(0xE0100, 0xE01F0)))
_UNCLEAN_CHARS = frozenset(
    "".join(chr(c) for c in range(0x09))
    + "\x0b\x0c"
    + "".join(chr(c) for c in range(0x0E, 0x20))
    + "".join(chr(c) for c in range(0x7F, 0xA0))
    + "\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5"
    + "\u180e\u200b\u200e\u200f"
    + "".join(chr(c) for c in range(0x202A, 0x202F))
    + "".join(chr(c) for c in range(0x2060, 0x2070))
    + "\u2800\u3164\ufeff\uffa0"
    + "".join(chr(c) for c in range(0xFFF9, 0xFFFC))
    + "".join(chr(c) for c in range(0xD800, 0xE000))
    + "".join(chr(c) for c in range(0xE0000, 0xE0080)))
# perf20c trigger prefilter for _SECRET_BOUNDARY_RE: every
# alternative implies one of these lowered substrings or a
# 5+-digit colon run.  IGNORECASE also folds ſ/ı/İ into
# label letters a lowered check would miss, so those three
# chars void the prefilter and the regex runs as before.
_BOUNDARY_TRIGGERS = (
    "token", "api", "secret", "private", "password",
    "passwd", "authorization", "bearer", "cookie",
    "session", "chat", "owner", "mirror", "account",
    "passcode", "iban", "cvv", "otp", "phrase", "number",
    "sort", "routing",
    "sk_live_", "sk_test_", "sk-proj-", "sk-", "ghp_",
    "gho_", "ghu_", "ghs_", "ghr_", "github_pat_",
    "glpat-", "xai-", "hf_", "npm_", "pypi-", "dop_v1_",
    "xox", "sg.", "akia", "asia", "aiza", "eyj", "://")
_DIGIT_COLON_RE = re.compile(r"\d{5,}:")


def _clean_text_uncached(text, _boundary=_SECRET_BOUNDARY_RE,
                         _triggers=_BOUNDARY_TRIGGERS,
                         _redact=redact_alert_secrets) -> str:
    """Coerce to sendable text: non-str is absent (never a crash
    at the Telegram boundary), and characters Telegram/JSON
    cannot carry (NUL and other C0 controls except tab/newline,
    lone surrogates) are dropped instead of poisoning the whole
    message into a transport failure.

    Fast path (statuslat lane): clean text — the overwhelming
    case, every status line — returns untouched after one C
    regex scan instead of a per-character Python loop; the
    substitution drops exactly the same character set."""
    text = _exact_text(text)
    if text is None:
        return ""
    # Line separators are line breaks, never word-joiners:
    # "alpha\rbeta" must not render as the fabricated "alphabeta".
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Zl/Zp are breaks, never word-joiners (tg7c):
    # "alpha\u2028beta" deleted to the fabricated "alphabeta".
    # A space, not a newline: a separator must not mint a new
    # line-start verdict either ("note\u2028TAKE ...").
    if "\u2028" in text or "\u2029" in text:
        text = text.replace("\u2028", " ").replace(
            "\u2029", " ")
    _chars = set(text) if len(text) > 256 else None
    if (_chars is not None
            and not _chars & _JOINER_CHARS) or \
            (_chars is None
             and _JOINER_INVISIBLE_RE.search(text) is None):
        pass
    else:
        text = _JOINER_INVISIBLE_RE.sub(" ", text)
    if (_chars is not None
            and _chars & _UNCLEAN_CHARS) or \
            (_chars is None
             and _UNCLEAN_RE.search(text) is not None):
        # An invisible BETWEEN span markers must not join them
        # into a span the source never showed (tg7c:
        # "*\\u200b*TAKE*\\u200b*" rendered bold TAKE, a forged
        # verdict emphasis): marker-adjacent unclean chars
        # become a space, the rest still drop as before.  An
        # unclean invisible between word characters likewise
        # spaces instead of minting one token (tg9c).
        text = _MARKER_UNCLEAN_RE.sub(" ", text)
        text = _UNCLEAN_JOINER_RE.sub(" ", text)
        text = _UNCLEAN_RE.sub("", text)
    # tg14c: honest registry names survive every secret
    # pass below (a phrase-secret tail once ate
    # session_drive_reversal=80 beside a password).
    text, _registry_restore = _protect_registry_names(text)
    _lowered = text.lower()
    if any(word in _lowered for word in (
            "password", "passphrase", "passcode", "seed",
            "phrase", "mnemonic", "code", "authorization",
            "wallet")):
        # Keep a separator before a protected registry
        # placeholder the tail stopped at, or the boundary
        # pass reads redacted+placeholder as one token.
        text = _PHRASE_SECRET_RE.sub(
            lambda m: m.group(1) + m.group(2) + "<redacted>"
            + (" " if text[m.end():m.end() + 1]
               and "\ue010" <= text[m.end()] <= "\ue0ff"
               else ""), text)
        _lowered = text.lower()
    if ("\u017f" in text or "\u0131" in text
            or "\u0130" in text
            or any(trigger in _lowered
                   for trigger in _triggers)
            or _DIGIT_COLON_RE.search(text)) \
            and _boundary.search(text) is not None:
        text = _boundary.sub("<redacted>", text)
    # tg10c dress the boundary regex cannot spell: space /
    # encoded separators, leet/fullwidth/small-caps labels,
    # auth/pwd/session/credential, rk_live_/whsec_/private
    # key headers.
    text = _redact(text)
    # tg16c dressed secret label (seam/double/caesar dress
    # the model reading misses) beside its value.
    text = _redact16_text(text)
    return _restore_registry_names(text, _registry_restore)


def _sane_limit(limit, default: int = MESSAGE_LIMIT,
                floor: int = 128) -> int:
    """A usable message limit: degenerate limits (0/negative/NaN/
    junk) once hung the splitter forever; they read as the
    default.  Tiny-but-positive limits are honoured down to
    ``floor`` — the HTML renderer needs room for tags (128),
    but the plain-text splitter carries no tags and honours any
    positive limit exactly (battery2: flooring split_text at
    128 silently returned 4096-char chunks for a 17/100 limit,
    breaking its ``<= limit`` contract and the chunk_text
    behavior-identical fold pin)."""
    # Exact int only (4096.9 / "4096" / True are junk, not a
    # limit) and capped at Telegram's hard limit: a 10**30 limit
    # once produced parts Telegram refuses whole.  An int
    # subclass reads as its STORED value (tg6c: a lying
    # ``__int__`` once crashed the renderer, and a claimed
    # small limit must not widen past the stored one).
    if isinstance(limit, bool) or not isinstance(
            limit, numbers.Integral):
        return default
    if type(limit) is int:
        value = limit
    elif isinstance(limit, int):
        value = int.__add__(limit, 0)
    else:
        try:
            value = limit.__index__()
        except Exception:  # noqa: BLE001 — junk Integral
            return default
        if type(value) is not int:
            return default
    if value < floor:
        return default
    return min(value, MESSAGE_LIMIT)


def escape_html(text: str) -> str:
    """Escape the three characters Telegram HTML cares about."""
    cleaned = _clean_text(text)
    return _escape_cleaned(cleaned)


def _escape_cleaned(cleaned: str) -> str:
    """Escape text that is ALREADY _clean_text output
    (perf18): render_messages cleans once, then every
    line/segment re-ran the two cleaning regex scans.
    A substring of cleaned text is clean — unclean chars
    are absent, and a joiner-invisible between two alnums
    in a substring was between the same alnums in the
    whole, where cleaning already spaced it — so the
    internal render path escapes directly.  Public
    escape_html still cleans."""
    if "&" not in cleaned and "<" not in cleaned \
            and ">" not in cleaned:
        return cleaned
    return html.escape(cleaned, quote=False)


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_header(line: str, _claim=_is_claim_line) -> bool:
    """A section header in the house plain-text style.

    Shape: not indented, opens with a symbol/emoji token (never a
    status marker), then a short title — either Title/UPPER case
    (``📡 Feed``, ``📊 MT5 ENGINE STATUS``) or ending in a colon
    (``📊 last 12 MT5 trades:``, ``🚫 why no trades — blocked
    legs:``).  Content lines fail one of the arms: marker-led rows
    start with a marker, verdict lines start lowercase, trade rows
    start with ``-`` or a digit.
    """
    if not line or line[0] == " ":
        return False
    head, sep, rest = line.partition(" ")
    if not sep or not rest.strip():
        return False
    if head in _MARKER_HEADS or \
            head.rstrip("\ufe0f") in _MARKER_HEADS:
        return False
    if any(ch.isalnum() for ch in head):
        return False                    # a word/digit-led line
    if _claim(rest):
        # A claim line never wears header bold, whatever fresh
        # emoji dresses it (tg9c: "🚀 TAKE — LONG filled").
        return False
    if "`" in rest or len(rest.split()) > 9:
        return False
    if rest.rstrip().endswith(":"):
        return True
    first_alpha = next((ch for ch in rest if ch.isalpha()), "")
    return first_alpha.isupper()


def _detail_child_flags(lines: list[str],
                        _claim=_is_claim_line) -> list[bool]:
    """Per line: is it inside an expandable detail block?

    A detail block opens at one of the known detail headers/lines
    and covers the following lines that are MORE indented than the
    opener (a blank line or a dedent closes it).  ``_DETAIL_HEADERS``
    openers stay visible themselves; ``_DETAIL_LINES`` openers are
    detail too.
    """
    flags = [False] * len(lines)
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        is_header_detail = stripped.startswith(_DETAIL_HEADERS)
        is_line_detail = stripped.startswith(_DETAIL_LINES)
        if not (is_header_detail or is_line_detail):
            i += 1
            continue
        base = _indent_of(lines[i])
        if is_line_detail:
            flags[i] = True
        j = i + 1
        while j < len(lines):
            if not lines[j].strip():
                break
            if _indent_of(lines[j]) <= base:
                break
            # A verdict line indented under a detail opener is
            # never collapsed out of sight (tg8c: an indented
            # NOT TAKEN reason hid in the expandable quote;
            # tg9c: the same line with no marker emoji, a
            # warning emoji, or leet/fullwidth dress hid too).
            if lines[j].strip().startswith(
                    ("⛔", "✅", "❌", "⚠", "🚫")) \
                    or _claim(lines[j]):
                j += 1
                continue
            flags[j] = True
            j += 1
        i = j
    return flags


def _render_line(line: str, *, header: bool) -> str:
    """One plain line -> HTML: ``**bold**`` spans become ``<b>``,
    backtick spans become ``<code>`` with literal content (never
    ``<code><b>`` nesting), headers wrap the whole line in
    ``<b>``."""
    # Tokenise spans left-to-right: code content is LITERAL (a
    # ** inside backticks stays text — <code><b> nesting is
    # invalid Telegram HTML), bold content likewise carries no
    # nested spans.  Unpaired markers stay literal text.
    parts: list[str] = []
    pos = 0
    for match in _SPAN_RE.finditer(line):
        parts.append(_escape_cleaned(line[pos:match.start()]))
        if match.group(1) is not None:
            # A header is already bold: a nested <b> inside <b>
            # is invalid Telegram HTML, so the span stays plain.
            parts.append(_escape_cleaned(match.group(1)) if header
                         else f"<b>{_escape_cleaned(match.group(1))}</b>")
        else:
            parts.append(
                f"<code>{_escape_cleaned(match.group(2))}</code>")
        pos = match.end()
    parts.append(_escape_cleaned(line[pos:]))
    out = "".join(parts)
    if header:
        out = f"<b>{out}</b>"
    return out


_SPACE_SPLIT_RE = re.compile(r"( )")


def _escaped_len(text: str) -> int:
    """Rendered length of plain text: escaping expands & < >
    (``&`` -> ``&amp;`` is 5x), so wrapping must measure the
    ESCAPED form — a 4,000-ampersand line once rendered to a
    single 20,000-char part Telegram refuses whole."""
    if "&" not in text and "<" not in text and ">" not in text:
        return len(text)
    return len(_escape_cleaned(text))


def _char_cost(ch: str) -> int:
    """Rendered cost of one plain char (escape expansion)."""
    if ch == "&":
        return 5
    if ch in "<>":
        return 4
    return 1


def _chunk_word(word: str, limit: int, marker: str = "") -> list[str]:
    """Hard-split one monster word into pieces whose RENDERED form
    fits ``limit``; span pieces are re-wrapped in their marker so
    each piece renders as its own balanced span."""
    overhead = len(_render_line(marker + "x" + marker,
                                header=False)) - 1 if marker else 0
    budget = max(1, limit - overhead)
    pieces: list[str] = []
    cur: list[str] = []
    cur_cost = 0
    for ch in word:
        # ``*`` inside a code span can still pair into <b> tags;
        # charge it extra so the estimate never undercounts.
        cost = _char_cost(ch) + (1 if marker == "`" and ch == "*"
                                 else 0)
        if cur and cur_cost + cost > budget:
            pieces.append(marker + "".join(cur) + marker)
            cur, cur_cost = [], 0
        cur.append(ch)
        cur_cost += cost
    if cur:
        pieces.append(marker + "".join(cur) + marker)
    return pieces or [marker + marker]


def _plain_atoms(text: str, atoms: list, limit: int) -> None:
    for piece in _SPACE_SPLIT_RE.split(text):
        if piece == " ":
            atoms.append((" ", 1, True))
        elif piece:
            cost = _escaped_len(piece)
            if cost <= limit:
                atoms.append((piece, cost, False))
            else:
                for chunk in _chunk_word(piece, limit):
                    atoms.append((chunk, _escaped_len(chunk), False))


def _line_atoms(line: str, limit: int) -> list:
    """(source, rendered_cost, is_space) atoms for one line.

    Costs are RENDERED costs — escape expansion AND the <code>/<b>
    tags a span becomes.  Measuring only escaped length let a
    dense `` `a` `a` ...`` line render to a 13,500-char part.
    Total work is linear in the line: every atom is measured once.
    """
    atoms: list = []
    pos = 0
    for match in _SPAN_RE.finditer(line):
        _plain_atoms(line[pos:match.start()], atoms, limit)
        span = match.group(0)
        marker = "**" if span.startswith("**") else "`"
        rendered = len(_render_line(span, header=False))
        if rendered <= limit:
            atoms.append((span, rendered, False))
        else:
            content = match.group(1) if marker == "**" \
                else match.group(2)
            for piece in _SPACE_SPLIT_RE.split(content):
                if piece == " ":
                    atoms.append((" ", 1, True))
                elif piece:
                    for chunk in _chunk_word(piece, limit, marker):
                        atoms.append(
                            (chunk,
                             len(_render_line(chunk, header=False)),
                             False))
        pos = match.end()
    _plain_atoms(line[pos:], atoms, limit)
    return atoms


def _verify_segment(segment: str, limit: int) -> list[str]:
    """Safety net: a segment whose rendered form still exceeds the
    limit (marker interactions across atom seams) splits in half
    until it fits — bounded, never an over-limit part."""
    if len(_render_line(segment, header=False)) <= limit:
        return [segment]
    if len(segment) <= 1:
        return [segment]
    mid = len(segment) // 2
    cut = segment.rfind(" ", 0, mid + 1)
    if cut <= 0:
        cut = mid
        left, right = segment[:cut], segment[cut:]
    else:
        left, right = segment[:cut], segment[cut + 1:]
    return (_verify_segment(left, limit)
            + _verify_segment(right, limit))


def _wrap_long_line(line: str, limit: int) -> list[str]:
    """Split one over-long PLAIN line so its RENDERED form can
    never exceed the limit on its own.  Presentation-only: the
    words survive whole, span markers are re-wrapped per piece,
    and whitespace-only lines are preserved exactly (chunked),
    never dropped.  Linear time — the old binary search
    re-escaped the whole remainder per chunk (quadratic)."""
    limit = max(16, int(limit))
    if not line.strip():
        if len(line) <= limit:
            return [line]
        return [line[i:i + limit]
                for i in range(0, len(line), limit)]
    # Rendered length is < 10x source length always (escape
    # expansion <= 5x per char; span tags <= 13 chars per
    # >= 3-char span), so a short line provably fits without
    # rendering it here only to render it again in
    # render_messages (statuslat lane).
    if 10 * len(line) <= limit:
        return [line]
    if len(_render_line(line, header=False)) <= limit:
        return [line]
    segments: list[str] = []
    cur: list = []
    cur_cost = 0

    def flush(final: bool = False) -> None:
        nonlocal cur, cur_cost
        atoms = cur
        if not final and any(not is_space
                             for _, _, is_space in atoms):
            end = len(atoms)
            while end and atoms[end - 1][2]:
                end -= 1
            atoms = atoms[:end]
        if atoms:
            segments.append("".join(src for src, _, _ in atoms))
        cur, cur_cost = [], 0

    for src, cost, is_space in _line_atoms(line, limit):
        if cur and cur_cost + cost > limit:
            flush()
            if is_space:
                continue        # the wrap separator itself
        cur.append((src, cost, is_space))
        cur_cost += cost
    flush(final=True)
    out: list[str] = []
    for segment in segments:
        out.extend(_verify_segment(segment, limit))
    return out or [""]


class _Line(NamedTuple):
    html: str          # rendered line, quote tags NOT included
    in_run: bool       # belongs to an expandable quote run
    run_first: bool    # first line of its quote run
    run_last: bool     # last line of its quote run
    is_header: bool


def render_messages(text: str, limit: int = MESSAGE_LIMIT,
                    _clean=_clean_text,
                    _detail=_detail_child_flags,
                    _header=_is_header) -> list[str]:
    """Render plain structured text to Telegram HTML messages.

    Returns one HTML string per Telegram message, each ``<= limit``
    chars, tags balanced per message, every source line present
    exactly once across the parts (modulo the whitespace of wrapped
    monster lines).  Splitting prefers section boundaries: sections
    pack whole whenever they fit a message; only a section longer
    than the limit in itself splits at line boundaries, and an open
    blockquote is closed/reopened across such a seam.
    """
    limit = _sane_limit(limit)
    cleaned = _clean(text)
    if not cleaned:
        return []               # empty is no message, not success
    raw_lines: list[str] = []
    for line in cleaned.split("\n"):
        raw_lines.extend(_wrap_long_line(line, limit - 64))
    detail = _detail(raw_lines)
    headers = [_header(line) for line in raw_lines]

    lines: list[_Line] = []
    for idx, raw in enumerate(raw_lines):
        in_run = detail[idx]
        run_first = in_run and (idx == 0 or not detail[idx - 1])
        run_last = in_run and (idx == len(raw_lines) - 1
                               or not detail[idx + 1])
        lines.append(_Line(_render_line(raw, header=headers[idx]),
                           in_run, run_first, run_last, headers[idx]))

    # Sections: a header line starts a new section.
    sections: list[list[_Line]] = []
    current: list[_Line] = []
    for ln in lines:
        if ln.is_header and current:
            sections.append(current)
            current = []
        current.append(ln)
    if current:
        sections.append(current)

    def packed_len(items: list[_Line]) -> int:
        """Length of items packed into a FRESH part (quote runs get
        their open/close tags once per run they span here)."""
        total = 0
        for k, ln in enumerate(items):
            total += len(ln.html) + (1 if k else 0)
            if ln.run_first:
                total += len(_QUOTE_OPEN)
            if ln.run_last:
                total += len(_QUOTE_CLOSE)
        return total

    parts: list[str] = []
    cur: list[str] = []
    cur_len = 0
    quote_open = False        # a blockquote is open in the current part

    def flush() -> None:
        nonlocal cur, cur_len, quote_open
        if cur:
            body = "\n".join(cur)
            if quote_open:
                body += _QUOTE_CLOSE
            # Whitespace-only parts are content (blank-line runs),
            # never silently dropped.
            parts.append(body)
        cur, cur_len, quote_open = [], 0, False

    def add(ln: _Line) -> None:
        nonlocal cur_len, quote_open
        rendered = ln.html
        if ln.in_run and not quote_open:
            rendered = _QUOTE_OPEN + rendered
        closes = ln.run_last
        need = len(rendered) + (1 if cur else 0)
        if ln.in_run and not closes:
            need += len(_QUOTE_CLOSE)     # reserve the seam close
        if closes:
            need += len(_QUOTE_CLOSE)     # the run's own close tag
        if cur and cur_len + need > limit:
            flush()
            if ln.in_run:
                rendered = _QUOTE_OPEN + ln.html
        if closes:
            rendered += _QUOTE_CLOSE
        cur.append(rendered)
        cur_len += len(rendered) + (1 if len(cur) > 1 else 0)
        quote_open = ln.in_run and not closes

    for sec in sections:
        sec_len = packed_len(sec)
        if sec_len <= limit:
            need = sec_len + (1 if cur else 0)
            if quote_open:
                need += len(_QUOTE_CLOSE)
            if cur and cur_len + need > limit:
                flush()
            for ln in sec:
                add(ln)
        else:
            # Oversized section: line packing.  A header that would
            # end up as a part's last line moves with its content.
            for idx, ln in enumerate(sec):
                if idx == 0 and ln.is_header and cur and len(sec) > 1:
                    room = limit - (cur_len + len(ln.html) + 1)
                    if room < packed_len(sec[1:2]) + 1:
                        flush()
                add(ln)
    flush()
    return parts or [""]


def split_text(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Split PLAIN text into ``<= limit`` chunks on line boundaries.

    The plain-text sibling of :func:`render_messages`: surfaces
    that must deliver text verbatim (no HTML rendering — the
    backtest export summary above all) split here, so this module
    is the ONE splitting authority for Telegram-bound output.
    Lossless: ``"".join(split_text(text, limit)) == text``.  A
    single line longer than ``limit`` is hard-split into
    limit-sized pieces — otherwise one long line would produce one
    over-limit chunk.
    """
    text = _clean_text(text)
    limit = _sane_limit(limit, floor=1)
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0

    def _flush():
        nonlocal current, size
        if current:
            chunks.append("".join(current))
            current, size = [], 0

    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            room = limit - size
            if room <= 0:
                _flush()
                room = limit
            take = line[:room]
            current.append(take)
            size += len(take)
            line = line[room:]
            if size >= limit:
                _flush()
        if line:
            if size + len(line) > limit:
                _flush()
            current.append(line)
            size += len(line)
    _flush()
    return chunks


def render_html(text: str) -> str:
    """Render to ONE HTML message; raises ValueError when the
    rendered text cannot fit one message (callers that need the
    multi-part guarantee use :func:`render_messages`)."""
    parts = render_messages(text)
    if len(parts) != 1 or len(parts[0]) > MESSAGE_LIMIT:
        raise ValueError(
            f"message renders to {len(parts)} parts, not one "
            f"within {MESSAGE_LIMIT} chars")
    return parts[0]


def caption_parts(text: str) -> tuple[str, str | None]:
    """Split a photo/document caption at the caption limit.

    Returns ``(caption_html, overflow_plain)``: the caption rendered
    as HTML when it fits Telegram's caption limit, else ``""`` plus
    the ORIGINAL plain text, to be delivered as follow-up text
    messages — captions are never sliced anymore.
    """
    text = _clean_text(text)
    if not text.strip():
        return "", None
    rendered = render_messages(text, limit=_CAPTION_LIMIT)
    if len(rendered) == 1 and len(rendered[0]) <= _CAPTION_LIMIT:
        return rendered[0], None
    return "", text
