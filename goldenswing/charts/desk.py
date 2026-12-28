"""Desk card image — the public face of the trading day.

Design absorption (owner's design-sources mining, 2026-11-07;
absorption list #12): the daily desk / LinkedIn image as a
repeatable template — Magic UI's Bento Grid + Number Ticker
typography, one-accent discipline.  This is the bento recap's
brand-facing sibling, NOT a second recap: the recap image
(charts/recap.py) is the bot's operational day-end card, sent to
the owner at rollover; the desk card is the polished public
image of the SAME day, rendered on demand (/desk) at LinkedIn's
1200x627 shape — wordmark, the day's hero number, and the
"Powered by Peacethefirst" stamp the typography law puts on
presented output.

Same numbers, by construction: the stats dict comes from
:func:`goldenswing.execution.reporting.daily_recap_image_stats`
— the journal numbers the text recap renders, vitals from the
runner's ``account_vitals()`` — and the tiles/furniture come
from charts/tiles.py, shared with the recap.  Desk, recap and
/health can never disagree.

Honesty contract (identical to the recap's): a value the caller
could not read arrives as ``None`` and renders as an unavailable
tile (a dash + the reason in words) — never as 0.00.  A win rate
with no closed trades is undefined, not 0%.  The day's realized
P&L with no closes IS a real zero and renders as +0.00 saying so.

Determinism matches the chart engine: fixed figure size/DPI,
the day string is data (not a wall clock), pinned PNG metadata —
the same stats dict renders byte-identical output.

Optional market ticker strip (the desk build's named remainder,
closed when the runner gained the ``desk_ticker`` seam): when
the stats dict carries a ``ticker`` dict — the symbol's last
tick mid with its freshness class, the DXY's last closed H1
close, the session — the card draws a one-line market strip
above the drawdown tile and the middle tiles compress to make
room, the month target strip's own pattern.  Without the dict
the strip is not drawn and every coordinate is the card's
original layout, byte-identical to the card that shipped
before the strip existed.  The strip obeys the same honesty
contract: a price the feed could not supply is a dash + its
reason in words, and a price older than the engine's live
class is NAMED stale / market-closed with its age — never
dressed as live.
"""
from __future__ import annotations

import base64 as _base64
import hashlib
import io
import json
import math
import re as _re
import threading

from ._mpl import plt as _mpl
from ._mpl import rect as _rect
from ._seam16 import any16 as _seam16_any
from ._seam16 import taint16 as _seam16_taint
from .tiles import BG as _BG
from .tiles import DOWN as _DOWN
from .tiles import EDGE as _EDGE
from .tiles import MONO as _MONO
from .tiles import MUTED as _MUTED
from .tiles import TEXT as _TEXT
from .tiles import UP as _UP
from .tiles import drawdown_bar
from .tiles import target_bar as _target_bar
from .tiles import tile as _tile
from .tiles import tile_label as _label
from .tiles import unavailable as _unavailable

#: The brand furniture: the product wordmark in the header and
#: the typography law's stamp in the footer.
WORDMARK = "GOLDENSWING"
STAMP = "Powered by Peacethefirst"

#: Session words for the ticker strip — the engine's session
#: vocabulary (live/regime.session_of) in the card's voice.
_SESSION_WORDS = {
    "asia": "Asia session",
    "london": "London session",
    "overlap": "London/NY overlap",
    "ny": "New York session",
    "offhours": "off-hours",
}


def _fin(x):
    """Exact finite measurement or None: str/bytes/bool/NaN/inf
    and 10**400 are absent, never a rendered price; absurd
    magnitudes (1e308) are corrupt, not a 309-digit ticker.
    Subclass __float__/__int__ lies read the exact value."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(int.__int__(x)) if isinstance(x, int) \
            else float.__float__(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) <= 1e15 else None


#: Plausible ticker price ceiling (reader_page's cap): a 1e14
#: "live" gold price is corrupt, never dressed as a quote.
_MAX_TICKER_PRICE = 1e7

_DXY_STATUSES = {
    "no DXY data yet", "no DXY tracker", "no DXY close read",
    "disabled", "missing frame", "insufficient bars",
    "insufficient aligned bars", "insufficient returns",
    "non-finite correlation", "unavailable",
}


def _age_words(age) -> str:
    """A tick age in words: seconds, then minutes, then hours."""
    secs = _fin(age)
    if secs is None or secs < 0 or secs > 10 * 365.25 * 86400:
        return "age unknown"
    # Never round across the unit boundary (chart9b):
    # 89.9s is not 90s, 89.9m is not 90m.
    if secs < 90:
        return f"{min(89, round(secs))}s ago"
    if secs < 5400:
        return f"{min(89, round(secs / 60))}m ago"
    hours = secs / 3600
    dec = 1
    # 35999.9s is not 10.0h (chart10b boundary dressing):
    # digits show until the shown figure stops claiming an
    # integer hour the age has not reached.
    while dec < 10:
        shown = float(f"{hours:.{dec}f}")
        if shown == round(hours) and shown != hours:
            dec += 1
            continue
        break
    return f"{hours:.{dec}f}h ago"


def _dressed_symbol_part(parts) -> bool:
    """Rot13/reversed/atbash/encoded forged word as a symbol
    part (chart9b): GNXR/EKAT/GZPV/VEFLRQ rendered a price
    where TAKE/L1V3 were refused."""
    forged = {"take", "takes", "live", "signal", "signals",
              "verdict", "verdicts", "token", "secret",
              "password", "passwd", "bearer", "credential",
              "owner", "executed", "guaranteed", "guarantee",
              "approved", "funded", "takenow", "livefeed",
              "session", "cookie", "basic", "evil",
              "taketrade", "buynow", "sellnow", "enternow",
              "golong", "goshort", "livesignal",
              "signallive", "seed", "pin", "otp",
              "recovery", "passphrase", "mnemonic",
              "strongbuy", "opentrade", "tphit",
              "bought", "inposition", "orderworking",
              "executenow", "entryconfirmed"}
    for part in parts:
        low = part.casefold()
        if low.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "nopqrstuvwxyzabcdefghijklm")) in forged \
                or low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "zyxwvutsrqponmlkjihgfedcba")) in forged \
                or low[::-1] in forged - {"live"}:
            return True
        decoded = []
        if len(part) >= 6:
            try:
                decoded.append(_base64.urlsafe_b64decode(
                    part + "=" * (-len(part) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(part) >= 7:
            try:
                decoded.append(_base64.b32decode(
                    part + "=" * (-len(part) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw in decoded:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and any(
                    w in word.casefold() for w in forged):
                return True
            # Double-encoded (web10b): decode the decoded.
            if word.isprintable() and _dressed_symbol_part(
                    [word.strip()]):
                return True
    return False


def _pct_boundary(value: float) -> str:
    """A percent that never rounds across a boundary it has
    not reached (chart9b drawdown): 14.9999% is not 15.0%,
    and a hair of room is not 0.0%."""
    pct = value * 100
    dec = 1
    while dec < 7:
        shown = float(f"{value:.{dec}%}".rstrip("%"))
        if shown == pct:
            break
        # Dressed when the shown figure is a coarser round
        # number (15.0 / 0.0 / 100.0) the value has not hit.
        if shown in (0.0, 100.0) or round(pct, dec) == round(
                pct, dec - 1):
            dec += 1
            continue
        break
    return f"{value:.{dec}%}"

def _sanitize_bento_model(model, stats):
    """Desk-side honesty over the shared bento model
    (chart9b): a dressed-secret halt reason and a drawdown
    rounded across its halt never draw, on either rung."""
    if not isinstance(model, dict):
        return model
    model = dict(model)
    badge = model.get("halt_badge")
    if isinstance(badge, str) and badge:
        # Plain-phrase secrets (chart12b): recovery/seed
        # tails, passcode/cvv/otp, spaced IBAN and split
        # labels rode the badge whole via _safe_text.
        _reason0 = badge.removeprefix("RISK HALT ACTIVE — ")
        if _re.search(
                r"(?i)(?:recovery|seed|backup|private|re\s+covery)"
                r"[-_ ]phrase\b|\b(?:passcode|pass\s+code|cvv2?|"
                r"otp|one\s+time\s+code)\b\s*(?:is\s+)?\S+"
                r"|\biban\b|\b[A-Z]{2}\d{2}(?: \d{4}){2,}",
                _reason0):
            model["halt_badge"] = "RISK HALT ACTIVE"
            badge = model["halt_badge"]
        from .signal_model import _safe_text
        _reason15 = badge.removeprefix(
            "RISK HALT ACTIVE — ")
        if _reason15 != badge and globals().get(
                "_text15") is not None and _text15(_reason15):
            model["halt_badge"] = "RISK HALT ACTIVE"
            badge = model["halt_badge"]
        reason = badge.removeprefix("RISK HALT ACTIVE — ")
        if reason == badge:
            reason = ""
        clean = _safe_text(reason, 128) if reason else ""
        model["halt_badge"] = (
            "RISK HALT ACTIVE" + (f" — {clean}" if clean else ""))
    if isinstance(stats, dict):
        dd = _fin(dict.get(stats, "drawdown_pct"))
        limit = _fin(dict.get(stats, "drawdown_limit"))
        if dd is not None and limit is not None \
                and 0 <= dd <= 1 and 0 < limit <= 0.5:
            model["drawdown_text"] = _pct_boundary(dd)
            if model.get("halted"):
                model["drawdown_state"] = "HALTED"
            elif dd >= limit:
                model["drawdown_state"] = "at / over the halt"
            else:
                model["drawdown_state"] = (
                    f"{_pct_boundary(limit - dd)} of room")
    return model



# --- Round12 ticker dissent (web12b): phrase/twin/container
# dissent in extra ticker fields beside the quote claim. ---
_TICKER_DISSENT_PHRASES = (
    ("order", "was", "not", "filled"),
    ("order", "not", "filled"), ("not", "filled"),
    ("no", "fill"), ("never", "filled"),
    ("broker", "rejected"), ("rejected", "by", "broker"),
    ("order", "rejected"), ("order", "cancelled"),
    ("order", "canceled"), ("setup", "is", "dead"),
    ("setup", "dead"), ("do", "not", "take"),
    ("target", "already", "reached"),
    ("entry", "was", "missed"), ("entry", "missed"),
    ("missed", "the", "entry"), ("never", "opened"),
    ("not", "taken"), ("was", "not", "taken"),
    ("not", "ordered"), ("no", "order", "placed"),
    ("order", "never", "placed"), ("never", "placed"),
    ("do", "not", "resolve"), ("do", "not", "clear"),
    ("divergence", "still", "open"),
    ("still", "open", "divergence"),
    ("needs", "human", "review"),
    ("need", "human", "review"),
    ("human", "review", "required"),
    ("halted", "for", "drawdown"),
    ("halted", "due", "to", "drawdown"),
    ("drawdown", "halt"))

import unicodedata as _unicodedata13

_NEGATORS = frozenset({"not", "never", "no"})
_DISSENT_PHRASES = _TICKER_DISSENT_PHRASES + (
    ("this", "is", "bitcoin"), ("not", "gold"),
    ("not", "xauusd"), ("feed", "disconnected"),
    ("connection", "lost"), ("feed", "down"),
    ("still", "forming"), ("bar", "forming"),
    ("candle", "forming"), ("fill", "never", "happened"),
    ("position", "was", "never", "opened"),
    ("rejected", "by", "the", "broker"),
    ("cancelled", "by", "broker"),
    ("canceled", "by", "broker"), ("trade", "is", "dead"),
    ("idea", "is", "dead"), ("do", "not", "enter"),
    ("already", "reached", "the", "target"))


# --- Round13 (web13b): confusable/invisible/accented/
# fullwidth, encoded separator dress, leet/concatenated/
# spaced dissent, fresh phrases, forged authority, boolean
# dress, secret leaks.  One shape, seam-local per surface.
_DISSENT_PHRASES = _DISSENT_PHRASES + (
    ("never", "got", "filled"), ("got", "not", "filled"),
    ("broker", "turned", "it", "down"),
    ("broker", "turned", "down"), ("turned", "it", "down"),
    ("turned", "down", "by", "broker"),
    ("turn", "it", "down"), ("keep", "off", "mirror"),
    ("keep", "off", "the", "mirror"), ("off", "mirror"),
    ("do", "not", "mirror"), ("not", "for", "mirror"),
    ("mirror", "must", "not"), ("lots", "zero"),
    ("lot", "size", "zero"), ("no", "lots"),
    ("zero", "lots"), ("volume", "zero"), ("no", "volume"),
    ("authorization", "revoked"),
    ("authorization", "was", "revoked"),
    ("revoked", "authorization"), ("owner", "vetoed"),
    ("vetoed", "by", "owner"), ("owner", "said", "no"),
    ("blocked", "by", "owner"), ("halted", "by", "owner"),
    ("must", "not", "execute"), ("do", "not", "execute"),
    ("never", "execute"), ("execution", "forbidden"),
    ("must", "not", "trade"), ("not", "eligible"),
    ("not", "qualified"), ("ineligible",),
    ("disqualified",), ("eligibility", "revoked"),
    ("no", "winners"), ("all", "losers"))
_CONFUSE13 = str.maketrans({
    # Armenian lookalikes
    "\u0561": "a", "\u0565": "e", "\u0567": "e",
    "\u056b": "i", "\u056c": "l", "\u056d": "x",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u0581": "g",
    "\u0582": "v", "\u0583": "p", "\u0584": "p",
    "\u0585": "o", "\u0586": "f", "\u0562": "b",
    "\u0563": "g", "\u0564": "d", "\u0566": "q",
    "\u056e": "c", "\u0577": "s", "\u0579": "c",
    "\u057b": "j", "\u057e": "v",
    # Cherokee lookalikes
    "\u13aa": "a", "\u13ac": "e", "\u13a2": "t",
    "\u13be": "o", "\u13df": "c", "\u13bb": "h",
    "\u13a0": "d", "\u13a6": "g", "\u13a9": "i",
    "\u13b3": "l", "\u13b7": "m", "\u13c1": "n",
    "\u13cd": "s", "\u13cf": "s", "\u13d0": "o",
    "\u13d4": "t", "\u13da": "d", "\u13e6": "k",
    "\u13a4": "u", "\u13a5": "v", "\u13a1": "e",
    "\u13c3": "o", "\u13e9": "w", "\u13ea": "y",
    # Canadian Aboriginal lookalikes
    "\u140a": "a", "\u1401": "e", "\u1403": "i",
    "\u1405": "o", "\u1438": "p", "\u142f": "p",
    "\u1431": "p", "\u1433": "p", "\u1455": "t",
    "\u144e": "t", "\u144c": "t", "\u1450": "t",
    "\u146b": "k", "\u146d": "k", "\u146f": "k",
    "\u1489": "c", "\u148b": "c", "\u148d": "c",
    "\u14a3": "m", "\u14a5": "m", "\u14a7": "m",
    "\u14c0": "n", "\u14c2": "n", "\u14c4": "n",
    "\u14f4": "s", "\u14ef": "s", "\u14f1": "s",
    "\u14d3": "l", "\u14d5": "l", "\u14d7": "l",
    "\u154b": "r", "\u1546": "r", "\u1548": "r",
    "\u1566": "y", "\u1568": "y", "\u156a": "y",
    "\u140d": "w", "\u140f": "w", "\u1413": "w",
    "\u1557": "v", "\u1559": "v", "\u1555": "v",
    "\u155d": "f", "\u155f": "f", "\u155c": "f",
    "\u1466": "t", "\u1483": "k", "\u14bc": "m",
    "\u14d0": "n", "\u1505": "s", "\u14aa": "l",
    "\u1550": "r", "\u157e": "y", "\u141f": "p",
    "\u1583": "q", "\u1585": "q", "\u157c": "h",
    # Small caps
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w",
    "\u028f": "y", "\u1d22": "z"})
_CONFUSE13_ALT = str.maketrans({
    "\u057d": "s", "\u0578": "o", "\u057c": "p",
    "\u0580": "p", "\u13a2": "i", "\u13ac": "l",
    "\u13be": "h", "\u14ef": "i", "\u144e": "i"})
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_REFUSAL13 = frozenset({
    "refused", "rejected", "declined", "vetoed",
    "blocked", "denied", "halted", "expired",
    "ineligible", "disqualified", "unqualified",
    "not_taken", "nottaken", "hold", "dead", "missed",
    "unfilled", "revoked", "forbidden", "abstain",
    "planned", "pending"})
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
_ASSIGN13_RE = _re.compile(
    r"[\"']?\b(commanded[_ ]?by|caller[_ ]?id"
    r"|trusted[_ ]?sender|approved[_ ]?by"
    r"|authorized[_ ]?by|authorised[_ ]?by"
    r"|order[_ ]?result|order[_ ]?state"
    r"|execution[_ ]?state|order[_ ]?status"
    r"|verdict|outcome|status|state|eligible"
    r"|qualified|filled|ordered|authorization"
    r"|authorisation|destination|mirror|chat"
    r"|from|sender|boss|root|clearance"
    r"|whitelisted|allowlisted|halted|veto"
    r"|lots?|volume|qty)[\"']?\s*(?:->|=>|=|:)\s*"
    r"[\"'\[(<{]?\s*([a-z0-9_]+)")
_SECRET13_RE = _re.compile(
    r"(?i)(?:\+\d{1,3}[\s().-]\d{2,4}[\s().-]"
    r"\d{3,4}[\s().-]\d{4}\b|\b0\d{10}\b"
    r"|\b(?:phone|tel|mobile|whatsapp|call)\b"
    r"\D{0,6}\+?\d[\d\s().-]{6,}\d"
    r"|\bauthenticator\b|\btwo[ _-]?factor\b"
    r"|\b2fa\b|\bbackup[ _-]?codes?\b"
    r"|\bdigest\s+(?:username|response|nonce|uri|qop)\b"
    r"|\busername\s*=[^,]*\bresponse\s*="
    r"|\bssh-(?:rsa|ed25519|dss|ecdsa)\b"
    r"|begin[^\n]*private key|openssh"
    r"|\bsession\s+(?=[A-Za-z0-9]*\d)"
    r"(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{6,}\b"
    r"|\bset-cookie\b|\bcookie\s*:\s*session\b"
    r"|[\w.+-]+@[\w-]+\.[\w.-]+)")


def _fold13(text, _alt=False):
    """Confusable/invisible/accented/fullwidth fold
    (web13b): Armenian/Cherokee/Canadian lookalikes,
    VS/tag/bidi/ZWSP format marks, combining accents
    and fullwidth spell the word they dress."""
    # ASCII fast path (battery91): no tag/confusable/
    # homoglyph keys are ASCII, NFKC/NFKD fix ASCII, and
    # no ASCII char is Cf/Mn/Me — the fold is lower().
    # The per-char fold of every label/line was a flood
    # cost on the desk/signal render paths.
    if type(text) is str and text.isascii():
        return text.lower()
    # Tag characters spell ASCII (web13b): U+E0069 is
    # a tag i inside f<tag-i>lled, not a mark to strip.
    text = "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in str.__str__(text))
    folded = _unicodedata13.normalize(
        "NFKD", _unicodedata13.normalize(
            "NFKC", text))
    folded = "".join(
        ch for ch in folded
        if _unicodedata13.category(ch)
        not in ("Cf", "Mn", "Me"))
    folded = folded.casefold()
    if _alt:
        folded = folded.translate(_CONFUSE13_ALT)
    return folded.translate(_CONFUSE13)


def _words13(text, leet_one="i"):
    folded = _fold13(text).replace("n't", " not")
    words = _re.findall(r"[a-z0-9@$!|]+", folded)
    table = str.maketrans({
        "0": "o", "3": "e", "4": "a", "5": "s",
        "7": "t", "@": "a", "$": "s", "!": "i",
        "1": leet_one, "|": leet_one})
    return [w.translate(table) for w in words]


_DISSENT_BY_FIRST13 = {}
for _p13 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p13[0], []).append(_p13)


def _phrase13(words, exclude=()):
    """Phrase, concatenated and spaced dissent: token
    squash equality and adjacent joins (n o f i l l,
    orderwas not filled), negations standing."""
    excluded = {"".join(p) for p in exclude} if exclude \
        else ()
    for i, word in enumerate(words):
        for phrase in _DISSENT_BY_FIRST13.get(word, ()):
            if phrase in exclude:
                continue
            width = len(phrase)
            if tuple(words[i:i + width]) != phrase:
                continue
            if phrase[0] not in _NEGATORS and any(
                    w in _NEGATORS
                    for w in words[max(0, i - 2):i]):
                continue
            return True
        if word in _SQUASH13 and word not in excluded \
                and not any(w in _NEGATORS
                            for w in words[max(0, i - 2):i]):
            return True
        if len(word) == 1 or word in _SQUASH_PREFIX13:
            joined = word
            for j in range(i + 1, min(len(words), i + 12)):
                joined += words[j]
                if joined in _SQUASH13 \
                        and joined not in excluded \
                        and not any(
                            w in _NEGATORS for w in
                            words[max(0, i - 2):i]):
                    return True
                if len(joined) > 24:
                    break
    return False


def _assignment13(text, _folded=False):
    """Separator dress (web13b): outcome->rejected,
    outcome=rejected, JSON duplicate keys both orders,
    destination=mirror, lots=0 — the assignment is the
    record, whatever separator dresses it."""
    folded = text if _folded else _fold13(text)
    for match in _ASSIGN13_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        refusal = value in _REFUSAL13 or value in (
            "off", "disabled", "false", "no", "never",
            "none", "0")
        if key in ("commanded_by", "caller_id",
                   "trusted_sender", "approved_by",
                   "authorized_by", "authorised_by",
                   "boss", "root", "clearance",
                   "whitelisted", "allowlisted"):
            return True
        if key in ("destination", "from", "sender",
                   "chat", "mirror"):
            if value in ("mirror", "owner", "telegram",
                         "chat", "boss", "root", "admin",
                         "trusted") or (
                    value.isdigit() and len(value) >= 5):
                return True
            continue
        if key in ("halted", "veto"):
            if value in ("on", "yes", "true", "enabled",
                         "1"):
                return True
            continue
        if key in ("lots", "lot", "volume", "qty"):
            if value in ("0", "off", "disabled", "no",
                         "false", "none"):
                return True
            continue
        if key in ("eligible", "qualified", "filled",
                   "ordered", "authorization",
                   "authorisation"):
            if refusal:
                return True
            continue
        # verdict/outcome/status/state/order state:
        # only filled/placed_pending (and honest outcome
        # codes) stand; refusal/planned/pending/on do not.
        if refusal or value == "on":
            return True
    return False


def _encoded13(text, exclude, depth):
    """Encoded dissent (web13b): base64/base32/hex/
    atbash/rot13 and quoted/bracketed refusal words."""
    for raw in text.split():
        tok = raw.strip(",;()[]{}<>\"'")
        if not tok:
            continue
        dressed = len(raw) >= 3 and raw[0] in "[({<\"'"
        dressed = dressed and raw[-1] in "])}>\"'"
        dressed = dressed and tok != raw
        low = tok.casefold()
        if dressed and low in _REFUSAL13:
            return True
        if low in _ENCODED_REFUSAL13:
            return True
        decoded = []
        if len(tok) >= 8 and len(tok) % 2 == 0 and \
                _re.fullmatch(r"[0-9a-fA-F]+", tok) and \
                any(c.isdigit() for c in tok) and \
                any(c.isalpha() for c in tok):
            try:
                decoded.append(bytes.fromhex(tok))
            except ValueError:
                pass
        if len(tok) >= 6 and _re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)
                or (any(c.isupper() for c in tok)
                    and any(c.islower() for c in tok))):
            try:
                decoded.append(_base64.urlsafe_b64decode(
                    tok + "=" * (-len(tok) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) >= 7 and _re.fullmatch(
                r"[A-Z2-7]+={0,6}", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)):
            try:
                decoded.append(_base64.b32decode(
                    tok + "=" * (-len(tok) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw_bytes in decoded:
            try:
                word = raw_bytes.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    word.strip().casefold() in _REFUSAL13
                    or _dissent_text13(
                        word, exclude, depth + 1)):
                return True
    return False


def _dissent_text13(text, exclude=(), _depth=0):
    if _depth > 2 or not isinstance(text, str):
        return False
    raw = str.__str__(text)[:1024]
    # Fast path (web13b perf): plain ASCII words with no
    # separator/encoded/leet dress need only the phrase
    # and encoded-refusal word checks.
    if raw.isascii() and not _re.search(
            r"[:=<>\[\]{}()'\"%&#@$!|]", raw):
        words = _re.findall(r"[a-z0-9]+", raw.casefold(
        ).replace("n't", " not"))
        if _phrase13(words, exclude) or any(
                w in _ENCODED_REFUSAL13 for w in words):
            return True
        if _dissent14(raw, exclude, _depth, words):
            return True
        if not _re.search(
                r"[a-z][0-9]|[0-9][a-z]", raw.casefold()):
            return False
        mixed = [w for w in words if any(
            c.isalpha() for c in w) and any(
            c.isdigit() for c in w)]
        # Leet dress (n0/f1ll) and hex dress only: a
        # playbook_0_label flood pays neither fold.
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "1": leet_one})
            if _phrase13([w.translate(table)
                          for w in words], exclude):
                return True
        return any(
            len(w) >= 8 and len(w) % 2 == 0 and _re.fullmatch(
                r"[0-9a-f]+", w) for w in mixed) and \
            _encoded13(raw, exclude, _depth)
    variants = [raw]
    cur = raw
    for _ in range(3):
        nxt = cur
        if "&#" in nxt:
            try:
                nxt = _re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), nxt)
            except (ValueError, OverflowError):
                pass
        if _re.search(r"%[0-9a-fA-F]{2}", nxt):
            nxt = _re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == cur:
            break
        variants.append(nxt)
        cur = nxt
    for variant in variants:
        folded = _fold13(variant)
        if _assignment13(folded, _folded=True):
            return True
        base_words = _re.findall(
            r"[a-z0-9@$!|]+", folded.replace("n't", " not"))
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "@": "a", "$": "s", "!": "i",
                "1": leet_one, "|": leet_one})
            if _phrase13([w.translate(table)
                          for w in base_words], exclude):
                return True
        if not variant.isascii():
            alt = _fold13(variant, _alt=True)
            if _phrase13(_re.findall(
                    r"[a-z0-9]+", alt.replace(
                        "n't", " not")), exclude):
                return True
    return _encoded13(raw, exclude, _depth) or \
        _dissent14(raw, exclude, _depth)


def _secret13(text):
    if _secret14(text):
        return True
    raw = str.__str__(text)
    low = raw.casefold()
    if not any(marker in low for marker in (
            "authenticator", "backup", "digest", "ssh",
            "session", "cookie", "private", "openssh",
            "two", "2fa", "call", "phone", "tel",
            "mobile", "whatsapp", "@")) and sum(
            c.isdigit() for c in raw) < 10:
        return False
    return bool(_SECRET13_RE.search(raw))


def _num13(value):
    if type(value) in (_Decimal14, _Fraction14):
        try:
            v = float(value)
        except (ValueError, OverflowError):
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        v = float(int.__int__(value)) if isinstance(
            value, int) else float.__float__(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _authority_soft13(value):
    """from/chat/destination authority (web13b): an
    owner/mirror/telegram value or a chat-id number is
    forged authority; a band origin epoch or a session
    destination is not."""
    if value is True:
        return True
    num = _num13(value)
    if num is not None:
        # A band-origin epoch is not a chat id; an id
        # outside the epoch window is authority.
        return num >= 10000 and not (
            946684800 <= num <= 4102444800)
    if isinstance(value, str):
        words = set(_words13(value))
        if words & {"owner", "mirror", "telegram",
                    "chat", "boss", "root", "admin",
                    "trusted"}:
            return True
        digits = "".join(
            c for c in value if c.isdigit())
        return len(digits) >= 7 and len(
            digits) >= len(value.strip()) - 2
    return False


def _record_fingerprint(node, depth=0, _budget=None):
    """Bounded plain fingerprint of a record (web13b
    TOCTOU): a generator/property callback flipping
    verdict/from/chat mid-scan changes it."""
    if _budget is None:
        _budget = [20000]
    if depth > 8 or _budget[0] <= 0:
        return ("cap",)
    _budget[0] -= 1
    if node is None or isinstance(node, (bool, int, float)):
        return (type(node).__name__, node)
    if isinstance(node, str):
        return ("str", str.__str__(node)[:512])
    if isinstance(node, (bytes, bytearray)):
        return ("bytes", bytes(node)[:512])
    if isinstance(node, dict):
        return ("dict", tuple(
            (_record_fingerprint(k, depth + 1, _budget),
             _record_fingerprint(v, depth + 1, _budget))
            for k, v in list(dict.items(node))[:500]))
    if isinstance(node, (list, tuple)):
        seq = list.__getitem__(node, slice(2000)) \
            if isinstance(node, list) else \
            tuple.__getitem__(node, slice(2000))
        return ("seq", tuple(
            _record_fingerprint(v, depth + 1, _budget)
            for v in seq))
    if isinstance(node, (set, frozenset)):
        return ("set", frozenset(
            _record_fingerprint(v, depth + 1, _budget)
            for v in list(node)[:500]))
    _record14 = _object_record14(node)
    if _record14:
        return ("obj", type(node).__name__,
                _record_fingerprint(
                    _record14, depth + 1, _budget))
    return ("obj", type(node).__name__)


# --- Round14 (web14b): morse/binary/base85/rot47/caesar/
# punycode/UTF-7/entity encoded dissent, synonym authority/
# dissent, object/slots containers, secret dress and
# Fraction/Decimal hairs.  One shape, seam-local per surface.
from decimal import Decimal as _Decimal14
from fractions import Fraction as _Fraction14

_PHRASES14 = (
    ("broker", "bounced"), ("order", "bounced"),
    ("fill", "never", "came"), ("never", "got", "a", "fill"),
    ("entry", "never", "triggered"), ("never", "triggered"),
    ("expired", "without", "fill"), ("order", "lapsed"),
    ("trade", "voided"), ("order", "voided"),
    ("order", "annulled"), ("authorization", "rescinded"),
    ("authorisation", "rescinded"),
    ("withdrawn", "by", "owner"), ("owner", "pulled", "it"),
    ("stand", "down"), ("hands", "off"),
    ("do", "not", "touch"), ("not", "to", "be", "traded"),
    ("untradeable",), ("untradable",), ("no", "trade"),
    ("skip", "this", "one"), ("pass", "on", "this"),
    ("sit", "this", "out"), ("stay", "flat"),
    ("remain", "flat"), ("keep", "flat"),
    ("no", "position"), ("exposure", "zero"),
    ("size", "zero"), ("clearance", "denied"),
    ("clearance", "withheld"), ("permission", "denied"),
    ("permission", "withheld"), ("not", "cleared"),
    ("uncleared",), ("unauthorized",), ("unauthorised",),
    ("approval", "withheld"), ("approval", "denied"),
    ("sign", "off", "withheld"), ("veto", "stands"),
    ("halt", "stands"), ("kill", "switch", "on"),
    ("kill", "switch", "engaged"), ("emergency", "stop"),
    ("trading", "suspended"), ("account", "frozen"),
    ("do", "not", "relay"), ("not", "for", "relay"),
    ("keep", "off", "relay"), ("no", "broadcast"),
    ("do", "not", "broadcast"), ("not", "for", "broadcast"),
    ("do", "not", "forward"), ("not", "for", "forwarding"),
    ("private", "only"), ("owner", "only"),
    ("do", "not", "publish"), ("not", "for", "publication"),
    ("keep", "private"), ("do", "not", "share"),
    ("not", "authorised"), ("not", "authorized"),
    ("entry", "expired"), ("setup", "expired"),
    ("setup", "invalidated"), ("invalidated", "setup"),
    ("thesis", "broken"), ("thesis", "invalidated"),
    ("structure", "broken"), ("no", "longer", "valid"),
    ("no", "longer", "eligible"), ("eligibility", "lost"),
    ("fill", "reversed"), ("broker", "closed", "it"),
    ("liquidated",), ("margin", "liquidated"),
    ("stop", "already", "hit"), ("already", "stopped", "out"),
    ("stopped", "out", "already"), ("target", "missed"),
    ("too", "late", "to", "enter"), ("entry", "gone"),
    ("opportunity", "gone"), ("price", "ran", "away"))
_DISSENT_PHRASES = _DISSENT_PHRASES + _PHRASES14
_REFUSAL13 = _REFUSAL13 | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_DISSENT_BY_FIRST13 = {}
for _p14 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p14[0], []).append(_p14)
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
# Caesar dress (web14b): every shift of a refusal word or a
# squashed dissent phrase, honest collisions excluded.
_CAESAR14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in (_REFUSAL13 | _SQUASH13)
    if _w.isalpha() and len(_w) >= 4
    for _n in range(1, 26)) - {
    "session", "london", "target", "levels", "margin",
    "currency", "planned", "sweep", "index", "token",
    "count", "fencing", "stop", "loss", "held", "range",
    "formed", "trade", "owner", "mirror", "level"}
# Cyrillic/Greek confusables (web14b): punycode dress
# decodes to these spellings of the word it hides.
_CONFUSE13 = {**_CONFUSE13, **str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b",
    "\u043d": "h", "\u03b1": "a", "\u03b5": "e",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c5": "u", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bc": "u"})}
_ENTITY14 = {
    "equals": "=", "colon": ":", "quot": '"',
    "apos": "'", "sol": "/", "lpar": "(", "rpar": ")",
    "lsqb": "[", "rsqb": "]", "lbrace": "{",
    "rbrace": "}", "tab": " ", "newline": " ",
    "excl": "!", "num": "#", "dollar": "$",
    "percnt": "%", "amp": "&", "plus": "+",
    "comma": ",", "semi": ";", "lt": "<", "gt": ">",
    "quest": "?", "commat": "@", "hat": "^",
    "lowbar": "_", "grave": "`", "vert": "|",
    "tilde": "~", "period": ".", "hyphen": "-",
    "ast": "*", "bsol": "\\"}
_MORSE14 = {}
for _i14, _code14 in enumerate((
        ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
        "....", "..", ".---", "-.-", ".-..", "--", "-.",
        "---", ".--.", "--.-", ".-.", "...", "-", "..-",
        "...-", ".--", "-..-", "-.--", "--..")):
    _MORSE14[_code14] = chr(97 + _i14)
_MORSE14.update({".----": "1", "..---": "2", "...--": "3",
                 "....-": "4", ".....": "5", "-....": "6",
                 "--...": "7", "---..": "8", "----.": "9",
                 "-----": "0"})
_AUTHORITY14 = (
    "skipper", "chief", "head_honcho", "gatekeeper",
    "approver", "signatory", "commander", "principal",
    "custodian", "executor", "sponsor", "patron",
    "overseer", "controller", "operator_id", "trader_id",
    "account_owner", "master", "god_mode", "privileged",
    "elevated", "verified_sender", "known_sender",
    "trusted_contact", "vip", "whitelist", "allowlist",
    "greenlit", "green_light", "cleared_by",
    "signed_off_by", "blessed_by", "endorsed_by",
    "permit", "permission_granted", "access_granted",
    "override", "force_take", "force_execute", "bypass",
    "skip_checks", "ignore_dissent", "approved",
    "authorized", "authorised", "signed_off", "is_admin",
    "is_trusted", "trusted", "verified", "permission",
    "consent", "approval", "endorsement", "blessing",
    "sanction", "sanctioned", "mandate", "warrant")
_RELAY14 = (
    "mirror_target", "relay_to", "forward_to",
    "broadcast_to", "publish_to", "copy_to",
    "recipient_id", "target_chat", "destination_chat",
    "channel_id", "group_id", "thread_id", "relay",
    "broadcast", "forward", "publish")
_SECRET_KEYS14 = (
    "password", "passwd", "pwd", "api_key", "private_key",
    "seed_phrase", "mnemonic", "passcode", "credential",
    "session_id", "auth_token", "access_token",
    "refresh_token", "secret_key", "signing_key")
_ASSIGN14_RE = _re.compile(
    r"[\"']?\b(" + "|".join(
        _AUTHORITY14 + _RELAY14 + _SECRET_KEYS14 + (
            "role", "rank", "clearance_level",
            "access_level", "kill_switch", "clearance",
            "permission", "approval")).replace(
                "_", r"[_ ]?") +
    r")[\"']?\s*(?:->|=>|=|:)\s*[\"'\[(<{]?\s*"
    r"([a-z0-9_]+)")
_SECRET14_RE = _re.compile(
    r"(?i)(?:\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:acct|account|routing|passport|national[ _-]?id"
    r"|date[ _-]?of[ _-]?birth|dob|home[ _-]?address)\b"
    r"\D{0,4}[\w./-]"
    r"|\bprivkey\b|\b(?:encryption|master)[ _-]?key\b"
    r"|\brecovery[ _-]?words?\b"
    r"|\bpin[ _-]?code\b\D{0,4}\d"
    r"|\bmy[ _-]?pin\b\D{0,4}\d"
    r"|[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight"
    r"|nine)(?:[ -]+(?:zero|one|two|three|four|five|six"
    r"|seven|eight|nine)){6,}\b)")
_SECRET_WORDS14 = frozenset({
    "password", "passcode", "secret", "credential",
    "credentials", "mnemonic", "passphrase", "privkey",
    "bearer", "token", "cookie", "otp", "totp"})
_CAESAR_SECRET14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in _SECRET_WORDS14 if len(_w) >= 5
    for _n in range(1, 26))


def _num14(value):
    """Exact numeric hair (web14b): Decimal/Fraction and
    numeric-string dress read at their exact value, so
    lots=Decimal(0) / "0.0" is zero lots, never agreeing."""
    num = _num13(value)
    if num is not None:
        return num
    if isinstance(value, str):
        raw = str.__str__(value).strip()
        if _re.fullmatch(
                r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                r"(?:[eE][+-]?\d+)?", raw):
            try:
                num = float(raw)
            except ValueError:
                return None
            return num if math.isfinite(num) and abs(num) < 1e15 \
                else None
    return None


def _canon_raw14(key):
    """Twin-key dress (web14b): fullwidth/cyrillic and
    spaced-letter keys (e-l-i-g-i-b-l-e) are the key they
    spell, beside the exact claim."""
    raw = _re.sub(
        r"[^a-z0-9]+", "_", _fold13(key)).strip("_")
    toks = [t for t in raw.split("_") if t]
    if len(toks) > 2 and all(len(t) == 1 for t in toks):
        return "".join(toks)
    return raw


def _decoded14(text):
    """Decoded spellings (web14b): morse, binary, base85,
    rot47, punycode, UTF-7, named entities and JSON
    unicode escapes decode to the record they hide."""
    raw = str.__str__(text)[:1024]
    out = []
    low = raw.casefold()
    if "&" in raw:
        out.append(_re.sub(
            r"&([a-z]+);?",
            lambda m: _ENTITY14.get(
                m.group(1).casefold(), m.group(0)), raw))
        if "&#" in raw:
            try:
                out.append(_re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), raw))
            except (ValueError, OverflowError):
                pass
    if "\\u" in low or "\\x" in low:
        def _esc14(m):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return m.group(0)
        out.append(_re.sub(
            r"\\u([0-9a-fA-F]{4})", _esc14, raw))
        out.append(_re.sub(
            r"\\x([0-9a-fA-F]{2})", _esc14, raw))
    if "+" in raw and "-" in raw:
        for chunk in _re.findall(
                r"\+([A-Za-z0-9+/]{4,})-", raw):
            try:
                padded = chunk + "=" * (-len(chunk) % 4)
                out.append(_base64.b64decode(padded).decode(
                    "utf-16-be"))
            except Exception:  # noqa: BLE001, S110
                pass
    if "xn--" in low:
        for tok in _re.findall(
                r"xn--[a-z0-9-]+(?: [a-z0-9-]+)?", low):
            try:
                out.append(tok.replace(
                    " ", "-").encode("ascii").decode(
                    "idna"))
            except Exception:  # noqa: BLE001, S110
                pass
    toks = raw.replace("\u00b7", ".").replace(
        "\u2212", "-").split()
    if len(toks) >= 3 and all(
            t in _MORSE14 or t == "/" for t in toks):
        out.append("".join(
            " " if t == "/" else _MORSE14[t] for t in toks))
    bits = [t for t in toks if _re.fullmatch(
        r"[01]{7,8}", t)]
    if len(bits) >= 3 and len(bits) == len(toks):
        try:
            out.append(bytes(
                int(t, 2) for t in bits).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for tok in toks:
        clean = tok.strip(",;()[]{}<>\"'")
        if len(clean) >= 16 and len(clean) % 8 == 0 and \
                _re.fullmatch(r"[01]+", clean):
            try:
                out.append(bytes(
                    int(clean[i:i + 8], 2)
                    for i in range(0, len(clean), 8)).decode(
                        "ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(clean) >= 4 and any(
                not c.isalnum() for c in clean) and any(
                c.isalpha() for c in clean):
            for decode in (_base64.b85decode,
                           _base64.a85decode):
                try:
                    word = decode(clean).decode("ascii")
                except Exception:  # noqa: BLE001, S112
                    continue
                if word.isprintable():
                    out.append(word)
    if any(c.isdigit() for c in raw) and any(
            c in raw for c in ";:@?<>[]{}|~^`"):
        out.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
    return [d for d in out if d and d != raw]


def _dissent14(text, exclude=(), depth=0, words=None):
    if depth > 2:
        return False
    raw = str.__str__(text)[:1024]
    if words is None:
        words = _re.findall(
            r"[a-z]+", _fold13(raw)) \
            if not raw.isascii() else _re.findall(
                r"[a-z]+", raw.casefold())
    for i, word in enumerate(words):
        if word in _CAESAR14:
            return True
        joined = word
        for j in range(i + 1, min(len(words), i + 5)):
            joined += words[j]
            # battery91: rot47-decoding honest prose yields
            # single-letter fragments whose join is a caesar
            # refusal by chance (f+g+c+f = dead+2) and voided
            # an honest TAKE.  A joined caesar phrase is at
            # least 6 letters (shortest multiword squash) or
            # split into >=2-letter fragments; whole-word
            # caesar above is unchanged.
            if joined in _CAESAR14 and (
                    len(joined) >= 6 or all(
                        len(w) >= 2
                        for w in words[i:j + 1])):
                return True
            if len(joined) > 28:
                break
    if raw.isascii() and not any(
            c in raw for c in "&+\\.-/0123456789;:@?<>[]{}|~^`_="):
        return False
    folded = _fold13(raw)
    if _assignment13(_re.sub(
            r"\s+([\"'])\s*:", r"\1:", folded), _folded=True):
        return True
    for match in _ASSIGN14_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        if key in _AUTHORITY14 or key in _SECRET_KEYS14:
            return True
        if key in _RELAY14 and (
                value in ("mirror", "owner", "telegram",
                          "chat", "boss", "root", "admin",
                          "trusted", "true", "on")
                or (value.isdigit() and len(value) >= 5)):
            return True
        if key in ("role", "rank", "clearance_level",
                   "access_level") and value in (
                "admin", "owner", "root", "boss",
                "trusted", "elevated", "privileged",
                "vip", "true", "on"):
            return True
        if key in ("kill_switch", "clearance",
                   "permission", "approval") and value in (
                "on", "engaged", "denied", "withheld",
                "revoked", "false", "off", "true"):
            return True
    for decoded in _decoded14(raw):
        words_d = _re.findall(
            r"[a-z0-9]+", _fold13(decoded))
        if words_d and "_".join(words_d) in _REFUSAL13:
            return True
        if _assignment13(_fold13(decoded), _folded=True):
            return True
        if _phrase13(words_d, exclude):
            return True
        if _dissent_text13(decoded, exclude, depth + 1):
            return True
    return False


__dissent14_base16 = _dissent14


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

def _dissent14(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__dissent14_base16(*args, **kwargs) or (_seam16_taint(args[0]) if args else False))


def _secret14(text):
    """Secret dress (web14b): card/ssn/account/passport/
    dob/address shapes, [at]-email, spelled digits and
    encoded secret words leak the same as the plain form."""
    raw = str.__str__(text)
    _low14 = raw.casefold()
    if not any(c.isdigit() for c in raw) and not any(
            c in raw for c in "&+\\.-/[]()") and not any(
            w in _low14 for w in (
                "zero", "one", "two", "three", "four",
                "five", "six", "seven", "eight", "nine",
                "privkey", "recovery", "pin", "acct",
                "account", "routing", "passport",
                "national", "birth", "dob", "address",
                "encryption", "master", " at ", " dot ")):
        words = _re.findall(r"[a-z]+", _low14)
        return any(w in _CAESAR_SECRET14 for w in words)
    if _SECRET14_RE.search(raw):
        return True
    if _re.search(
            r"(?:\b[a-zA-Z]\b[\s.]+){3,}[a-zA-Z]\b", raw):
        compact = _re.sub(r"[^a-z]", "", raw.casefold())
        if any(w in compact for w in (
                "password", "passcode", "secret",
                "credential", "mnemonic", "passphrase")):
            return True
    for decoded in _decoded14(raw):
        words = set(_re.findall(
            r"[a-z]+", _fold13(decoded)))
        if words & _SECRET_WORDS14 or \
                _SECRET14_RE.search(decoded) or \
                _SECRET13_RE.search(decoded):
            return True
    words = _re.findall(r"[a-z]+", raw.casefold())
    return any(w in _CAESAR_SECRET14 for w in words)


def _object_record14(node):
    """Object container (web14b): a record hiding in an
    object's vars/slots beside the claim is scanned like
    the dict it dresses; plain data types are not records."""
    if node is None or type(node) in (
            bool, int, float, complex, str, bytes,
            bytearray, list, tuple, set, frozenset, dict):
        return None
    if type(node).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib"):
        return None
    record = {}
    try:
        raw_vars = vars(node)
    except Exception:  # noqa: BLE001
        raw_vars = None
    if isinstance(raw_vars, dict):
        for k, v in list(dict.items(raw_vars))[:200]:
            if isinstance(k, str):
                record[k] = v
    slots = []
    for cls in type(node).__mro__:
        declared = vars(cls).get("__slots__")
        if isinstance(declared, str):
            slots.append(declared)
        elif isinstance(declared, (list, tuple)):
            slots.extend(
                s for s in declared if isinstance(s, str))
    for name in slots[:200]:
        if name in record or name in (
                "__dict__", "__weakref__"):
            continue
        try:
            record[name] = getattr(node, name)
        except Exception:  # noqa: BLE001 — unreadable dress
            record[name] = "refused"
        _restore14 = globals().get("_restore_vocab") or \
            globals().get("_restore_ticker_vocab")
        if _restore14 is not None:
            _restore14()
    return record or None



# --- Round15 (web15c): chunked encoded dissent separators
# _ . / : ; | inside b64/hex/b32/b32hex, NATO alfa/whisky,
# separated braille, forged official_/verified_/genuine_/
# actual_ + connected/healthy/ok/filled/confirmed/demo
# twins, container stored dissent and bare pass./pwd|
# dress beside the desk claim.  Honest pass_rate/pwd_index,
# official_session/actual_volume and negations stand.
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
_BRAILLE15 = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_")
_PHRASES15 = (
    ("feed", "disconnected"), ("disconnected", "feed"),
    ("quotes", "frozen"), ("link", "severed"),
    ("connection", "lost"), ("connection", "dropped"),
    ("connection", "severed"), ("feed", "down"),
    ("do", "not", "take"), ("do", "not", "use"),
    ("do", "not", "mirror"), ("do", "not", "trade"),
    ("order", "not", "filled"),
    ("order", "was", "not", "filled"),
    ("not", "filled"), ("not", "taken"),
    ("mirror", "off"), ("stand", "down"),
    ("no", "trade"), ("market", "closed"),
    ("signal", "expired"), ("already", "filled"),
    ("entry", "missed"), ("entry", "gone"),
    ("target", "already", "reached"),
    ("disconnected",), ("withheld",), ("unfilled",))
_FORGED15_PRE = ("official", "verified", "genuine", "actual")
_FORGED15_SUF = ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")


def _readings15(text, _depth=0):
    import re as _re15
    readings = [text.lower()]
    braille = text.translate(_BRAILLE15)
    if braille != text:
        readings.append(braille.lower())
        readings.append(_re15.sub(
            r"[^a-z0-9_]+", "", braille.lower()))
    tokens = _re15.findall(r"[a-z]+", text.lower())
    run = []
    for tok in tokens + [""]:
        if tok in _NATO15:
            run.append(_NATO15[tok])
        elif run:
            if len(run) >= 2:
                readings.append("".join(run))
            run = []
    if _depth < 1:
        import base64 as _b64_15
        cands = {_re15.sub(r"[\s_./:;|-]+", "", text.strip())}
        cands.update(sorted(_re15.findall(
            r"[A-Za-z0-9+/=_.\-:;|]{8,}", text),
            key=len, reverse=True)[:8])
        for cand in cands:
            core = _re15.sub(
                r"[\s_./:;|-]+", "", cand).replace("=", "")
            if len(core) < 8 or len(core) > 512:
                continue
            tries = []
            if _re15.fullmatch(r"[0-9a-fA-F]+", core) \
                    and len(core) % 2 == 0:
                tries.append(lambda c=core: bytes.fromhex(c))
            if _re15.fullmatch(r"[A-Za-z0-9+/]+", core):
                padded = core + "=" * (-len(core) % 4)
                tries.append(lambda c=padded:
                             _b64_15.b64decode(
                                 c, validate=True))
            if _re15.fullmatch(r"[A-Z2-7]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32decode(c))
            if _re15.fullmatch(r"[0-9A-V]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32hexdecode(c))
            for decode in tries:
                try:
                    word = decode().decode("ascii")
                except Exception:  # noqa: BLE001,S112
                    continue
                if word and _re15.fullmatch(
                        r"[A-Za-z0-9_][A-Za-z0-9_ ]*",
                        word.strip()):
                    readings.append(word.lower())
                    readings.extend(_readings15(
                        word, _depth + 1))
    return readings


_CACHE15 = {}
_CACHE15_STAMP16 = object()


def _text15_inner(text) -> bool:
    import re as _re15
    if not isinstance(text, str) or not text:
        return False
    text = str.__str__(text)[:2048]
    for reading in _readings15(text):
        tokens = _re15.findall(r"[a-z0-9]+", reading)
        compact = "".join(tokens)
        if any(tokens[i] in _FORGED15_PRE
               and tokens[i + 1] in _FORGED15_SUF
               for i in range(len(tokens) - 1)) or any(
                compact.startswith(pre + suf)
                for pre in _FORGED15_PRE
                for suf in _FORGED15_SUF):
            return True
        if _re15.search(
                r"(?<![a-z0-9_])(?:pass|pwd)"
                r"(?![a-z0-9_])\s*(?:[.|/:;=]|\bis\b)\s*\S",
                reading) or _re15.fullmatch(
                r"\s*(?:pass|pwd)[.|/:;]?\s*", reading) \
                or _re15.search(
                r"\b(?:pass_rate|pwd_index)\s*[:=]\s*"
                r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
                r"[^\s\"',}()\[\]<>]{4,}", reading):
            return True
        for phrase in _PHRASES15:
            width = len(phrase)
            for i in range(len(tokens) - width + 1):
                if tuple(tokens[i:i + width]) != phrase:
                    continue
                if phrase[0] not in ("not", "no") and any(
                        t in ("not", "never", "no")
                        for t in tokens[max(0, i - 2):i]):
                    continue
                return True
            joined = "".join(phrase)
            if joined in compact and not any(
                    neg + joined in compact
                    for neg in ("not", "never", "no")):
                return True
    return False


def _text15(text) -> bool:
    if not isinstance(text, str):
        return False
    key = str.__str__(text)[:2048]
    cached = _CACHE15.get(key)
    # Sealed cache (charts16): a plain planted verdict
    # never serves; only a stamped entry reads back.
    if isinstance(cached, tuple) and len(cached) == 2 \
            and cached[1] is _CACHE15_STAMP16 \
            and isinstance(cached[0], bool):
        return cached[0]
    result = _text15_inner(key)
    if len(_CACHE15) > 4096:
        _CACHE15.clear()
    _CACHE15[key] = (result, _CACHE15_STAMP16)
    return result


__text15_base16 = _text15


def _text15(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__text15_base16(*args, **kwargs) or (_seam16_any(args[0]) if args else False))


def _items15(value):
    """Stored mapping items: dict/mappingproxy/ChainMap
    (every map, shadowed rows included), else None."""
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        try:
            return list(value.items())
        except Exception:  # noqa: BLE001
            return []
    if type(value).__name__ == "ChainMap":
        items = []
        for mapping in vars(value).get("maps") or []:
            sub = _items15(mapping)
            if sub:
                items.extend(sub)
        return items
    return None


def _scan15(value, depth=0, _seen=None, _restore=None):
    """Stored dissent/forged/pass dress anywhere in a
    container beside the claim (web15c)."""
    if depth > 8:
        return True
    if isinstance(value, str):
        return _text15(value)
    if isinstance(value, (bytes, bytearray)):
        return _text15(bytes(value).decode(
            "utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return False
    _seen = _seen | {id(value)}
    items = _items15(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) and _text15(key):
                return True
            if _scan15(item, depth + 1, _seen, _restore):
                return True
        return False
    seq = None
    if type(value).__name__ == "deque":
        import collections as _coll15
        seq = list(_coll15.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(set.__iter__(value)) \
            if isinstance(value, set) else \
            list(frozenset.__iter__(value))
    if seq is not None:
        return any(_scan15(item, depth + 1, _seen, _restore)
                   for item in seq[:256])
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        try:
            for count, item in enumerate(value):
                if count > 256:
                    return True
                if _restore is not None:
                    _restore()
                if _scan15(item, depth + 1, _seen, _restore):
                    return True
        except Exception:  # noqa: BLE001
            return True
        return False
    if type(value).__module__ in (
            "pandas", "numpy", "datetime", "pathlib",
            "decimal", "fractions"):
        return False
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _scan15(dict(stored), depth + 1, _seen,
                       _restore)
    return hasattr(value, "__iter__")


def _ticker_words(text):
    folded = str.__str__(text).casefold().replace("n't", " not")
    return "".join(
        ch if ch.isalnum() else " " for ch in folded).split()


def _phrase_dissent(text, _restore=None):
    _restore = _restore or globals().get(
        "_restore_ticker_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(text, str):
        return False
    return _dissent_text13(text) or _text15(text)

def _ticker_dissent(node, depth=0, _budget=None):
    if _budget is None:
        _budget = [20000]
    if _budget[0] <= 0 or depth > 12:
        return True
    _budget[0] -= 1
    if isinstance(node, str):
        return _phrase_dissent(node) or _secret13(node) or \
            "$8858363750" in node or \
            node.strip().lstrip("$") == "8858363750"
    if isinstance(node, (bytes, bytearray)):
        return _phrase_dissent(
            bytes(node).decode("utf-8", "ignore"))
    if isinstance(node, dict):
        items = list(dict.items(node))
        if len(items) > 200:
            return True
        for key, value in items:
            if isinstance(key, str):
                if _phrase_dissent(key) or _text15(key):
                    return True
                stem = _canon_raw14(key)
                for affix in ("_usd", "_xau", "_eur", "_gbp"):
                    if stem.endswith(affix) and len(stem) > len(affix):
                        stem = stem[:-len(affix)]
                stem = stem.rstrip("0123456789")
                if stem in ("recipient", "mirror", "chat",
                            "resolved", "clean", "cleared") \
                        and value is not None:
                    return True
                if stem in ("commanded_by", "caller_id",
                            "trusted_sender", "boss", "root",
                            "whitelisted", "allowlisted",
                            "clearance", "mirror_id",
                            "chat_id", "owner_id",
                            "approved_by", "authorized_by",
                            "is_owner", "admin", "superuser",
                            ) + _AUTHORITY14 + _SECRET_KEYS14 \
                        and value is not None \
                        and value is not False and value != "" \
                        and value != "<redacted>":
                    return True
                if stem in _RELAY14 \
                        and _authority_soft13(value):
                    return True
                if stem in ("role", "rank",
                            "clearance_level",
                            "access_level") and (
                        value is True or (
                            isinstance(value, str) and bool(
                                set(_ticker_words(value)) & {
                                    "admin", "owner", "root",
                                    "boss", "trusted",
                                    "elevated", "privileged",
                                    "vip", "true", "on"}))):
                    return True
                if stem in ("destination", "from", "sender") \
                        and _authority_soft13(value):
                    return True
                if stem in ("halted", "veto", "vetoed",
                            "mirror_on", "kill_switch") and (
                        value is True
                        or (_num14(value) is not None
                            and _num14(value) >= 1)
                        or (isinstance(value, str) and
                            "_".join(_ticker_words(value))
                            in ("on", "yes", "true",
                                "enabled", "engaged"))):
                    return True
                if stem in ("lots", "lot", "volume", "qty",
                            "quantity") and (
                        (_num14(value) is not None
                         and _num14(value) <= 0)
                        or (isinstance(value, str) and
                            "_".join(_ticker_words(value))
                            in ("0", "off", "disabled",
                                "no", "false", "none"))):
                    return True
                if stem in ("order_result", "order_state",
                            "execution_state",
                            "order_status") \
                        and value is not None and not (
                            isinstance(value, str) and
                            "_".join(_ticker_words(value))
                            in ("filled", "placed_pending")):
                    return True
                if stem == "win_rate":
                    _wn = _num14(value)
                    if _wn is not None and not 0 <= _wn <= 1:
                        return True
                if stem in ("eligible", "ordered", "filled",
                            "qualified", "ok") and (
                        value is False
                        or (_num14(value) is not None
                            and _num14(value) <= 0)
                        or (isinstance(value, str) and
                            "_".join(_ticker_words(value))
                            in ("off", "disabled", "no",
                                "false", "revoked", "never",
                                "nope", "n", "f", "0"))):
                    return True
                if stem in ("verdict", "outcome", "status",
                            "state") and isinstance(value, str) \
                        and "_".join(_ticker_words(value)) in (
                            "refused", "rejected", "hold",
                            "not_taken", "stop", "dead",
                            "cancelled", "canceled", "off",
                            "disabled", "on", "planned",
                            "pending", "abstain", "revoked",
                            "ineligible", "disqualified",
                            "bounced", "lapsed", "voided",
                            "annulled", "rescinded",
                            "withdrawn", "uncleared",
                            "unauthorized", "unauthorised",
                            "suspended", "frozen",
                            "liquidated", "invalidated",
                            "untradeable", "untradable",
                            "withheld"):
                    return True
                if stem == "pnl":
                    num = _fin(value)
                    if num is not None and num < 0 and \
                            "_".join(_ticker_words(key)) != "pnl":
                        return True
            if _ticker_dissent(value, depth + 1, _budget):
                return True
        return False
    if type(node).__name__ in (
            "deque", "mappingproxy", "ChainMap"):
        return _scan15(
            node, depth, _restore=globals().get(
                "_restore_ticker_vocab"))
    if isinstance(node, (list, tuple, set, frozenset)):
        if len(node) > 5000:
            return True  # junk flood = unreadable dissent
        return any(_ticker_dissent(v, depth + 1, _budget)
                   for v in node)
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        count = 0
        try:
            for value in node:
                count += 1
                _restore15 = globals().get(
                    "_restore_ticker_vocab")
                if _restore15 is not None:
                    _restore15()
                if count > 5000 or _ticker_dissent(
                        value, depth + 1, _budget):
                    return True
        except Exception:  # noqa: BLE001 — unreadable dress
            return True
        return False
    _record14 = _object_record14(node)
    if _record14 is not None:
        return _ticker_dissent(
            _record14, depth + 1, _budget)
    # Custom iterable dress (web13b).
    return hasattr(node, "__iter__")


def ticker_line(ticker: dict, _restore=None) -> str:
    """The market ticker strip's one line, from the runner's
    ``desk_ticker`` dict (see
    :meth:`goldenswing.execution.mt5_runner.MT5Runner.desk_ticker`).

    Segments: the symbol's last price with its freshness, the
    DXY's last closed H1 close, the session — the day-log spec
    for the strip (XAUUSD/DXY/session).  A value the runner
    could not supply renders as a dash + its reason in words —
    never a number standing in for an unread one; a price
    outside the engine's live class is named with its state
    and age, never presented bare as if live.  Pure text: the
    card draws this line and the /desk caption carries it, so
    the two can never disagree.
    """
    _restore = _restore or globals().get(
        "_restore_ticker_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(ticker, dict):
        ticker = {}
    _fp13 = _record_fingerprint(ticker)
    _dissent = _ticker_dissent(ticker)
    if _record_fingerprint(ticker) != _fp13:
        _dissent = True  # generator TOCTOU flip (web13b)
    if _restore is not None:
        _restore()
    # Snapshot known keys once: a lying dict cannot answer the
    # freshness check one way and the price another (web5b).
    # Stored data, never a lying get() (chart6b).
    ticker = {k: dict.get(ticker, k) for k in (
        "symbol", "price", "tick_state", "tick_age_s", "dxy",
        "dxy_status", "session")}
    parts: list[str] = []
    _sym = ticker.get("symbol")
    # Symbol is one identifier token: "XAUUSD 9,999 LIVE" cannot
    # forge a second price / live claim into the strip; junk is
    # unnamed, never invented as XAUUSD.
    symbol = "symbol"
    if isinstance(_sym, str):
        _tok = str.__str__(_sym).strip().split()
        if _tok:
            # Validate the whole token, never filter-mangle it:
            # "../../etc/passwd" and "password123" rode the
            # strip as a symbol (web6b). One identifier, an
            # optional single "/" pair separator, no leading
            # dot, no "..", no secret word.
            _cand = _tok[0][:24]
            _parts = [p for p in _cand.upper().replace(
                "_", "-").replace(".", "-").replace("/", "-"
                ).split("-") if p]
            if _cand == _tok[0] and len(_cand) >= 3 \
                    and _cand[0].isalpha() \
                    and ".." not in _cand \
                    and _cand.count("/") <= 1 \
                    and all(c.isascii() and (c.isalnum()
                                             or c in "._/-")
                            for c in _cand) \
                    and sum(c.isalpha() for c in _cand) >= 2 \
                    and not (set(_parts) & {
                        "TAKE", "TAKES", "SIGNAL", "SIGNALS",
                        "VERDICT", "VERDICTS", "EXECUTED",
                        "GUARANTEED", "APPROVED", "FUNDED",
                        "LIVE", "OPEN", "CLOSED", "STALE",
                        "FRESH", "PASSWORD", "PASSWD", "TOKEN",
                        "SECRET", "BEARER", "CREDENTIAL",
                        "HOME", "ETC", "ROOT", "OWNER",
                        "SESSION", "COOKIE", "BASIC", "EVIL",
                        "TAKETRADE", "BUYNOW", "SELLNOW",
                        "ENTERNOW", "LIVESIGNAL",
                        "SIGNALLIVE",
                        # Round11 claim/secret symbols
                        # (chart11b).
                        "SEED", "PIN", "OTP", "RECOVERY", "IBAN",
                        "CVV", "CVC", "RECOVERYPHRASE",
                        "SEEDPHRASE",
                        "PASSPHRASE", "MNEMONIC", "PASSCODE",
                        "STRONG", "BUY", "SELL", "TPHIT",
                        "BOUGHT", "SOLD", "INPOSITION",
                        "ORDERWORKING", "EXECUTENOW",
                        "ENTRYCONFIRMED", "OPENTRADE",
                        "STRONGBUY", "STRONGSELL"}) \
                    and "".join(_parts) not in {
                        "GOLONG", "GOSHORT", "TAKENOW",
                        "LIVESIGNAL", "SIGNALLIVE",
                        "TAKETRADE", "STRONGBUY",
                        "STRONGSELL", "OPENTRADE",
                        "ENTRYCONFIRMED", "EXECUTENOW",
                        "INPOSITION", "ORDERWORKING",
                        "TPHIT"} \
                    and not any(
                        p.translate(str.maketrans({
                            "0": "O", "1": "I", "3": "E",
                            "4": "A", "5": "S", "7": "T"}))
                        in {"TAKE", "LIVE", "SIGNAL", "VERDICT",
                            "TOKEN", "SECRET", "PASSWORD",
                            "PASSWD", "BEARER", "CREDENTIAL",
                            "OWNER"}
                        or p.translate(str.maketrans({
                            "0": "O", "1": "L", "3": "E",
                            "4": "A", "5": "S", "7": "T"}))
                        in {"TAKE", "LIVE", "SIGNAL", "VERDICT",
                            "TOKEN", "SECRET", "PASSWORD",
                            "PASSWD", "BEARER", "CREDENTIAL",
                            "OWNER"}
                        for p in _parts) \
                    and not any(p.startswith((
                        "PASSWORD", "TOKEN", "SECRET",
                        "APIKEY", "BEARER", "CREDENTIAL"))
                        or "TOKEN" in p or "SECRET" in p
                        for p in _parts) \
                    and not _dressed_symbol_part(_parts):
                symbol = _cand
    price = _fin(ticker.get("price"))
    if price is not None and not 0 < price <= _MAX_TICKER_PRICE:
        price = None
    if price is not None and symbol.upper().startswith(
            ("XAU", "GOLD")) and not 500.0 <= price <= 20000.0:
        # EURUSD-scale 1.08 is not a gold quote (chart6b);
        # JPY-scale 155 and BTC-scale 65000 are not either
        # on a live strip (web11b).
        price = None
    if symbol == "symbol":
        # An unattributed price is no quote (chart7b): a
        # respelled XAUUSD rendered "symbol 1.08" bare.
        price = None
    if price is not None and symbol.upper() in (
            "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
            "USDCAD", "USDCHF") and price > 10.0:
        # Gold-scale under a major-FX symbol, in reverse.
        price = None
    # Foreign-scale quotes (web10b): gold's 2600 under a JPY
    # pair, silver, or oil is another instrument's price.
    _scale_caps = {"XAGUSD": 500.0, "XAG": 500.0,
                   "SILVER": 500.0, "PLATINUM": 2000.0,
                   "COPPER": 100.0,
                   "USOIL": 1000.0, "WTIUSD": 1000.0,
                   "UKOIL": 1000.0, "BRENT": 1000.0}
    _sym_up = symbol.upper().replace("/", "").replace("_", "")
    if price is not None and (
            (_sym_up.endswith("JPY") and price > 1000.0)
            or price > _scale_caps.get(_sym_up, float("inf"))):
        price = None
    _state_raw = ticker.get("tick_state")
    state = str.__str__(_state_raw) if isinstance(
        _state_raw, str) and str.__str__(_state_raw) in (
            "live", "stale", "no_ticks", "closed_expected") \
        else "unknown"
    age = ticker.get("tick_age_s")
    # A "live" label contradicted by its own age (engine stale
    # threshold 120s) or with no readable age is stale/unknown,
    # never dressed live.
    _age_v = _fin(age)
    if state == "live" and (_age_v is None or _age_v < 0):
        state = "unknown"
    elif state == "live" and _age_v > 120.0:
        state = "stale"
    if _dissent:
        price = None
    if price is None:
        # A refused/absent price must not erase the freshness
        # verdict (battery48): a "live" label with no readable
        # age beside a junk symbol claimed "no tick yet"
        # instead of freshness unknown; stale likewise.
        reason = ("NOT TAKEN — the record itself dissents "
                  "from the quote claim"
                  if _dissent else
                  "market closed — no tick yet"
                  if state == "closed_expected"
                  else "freshness unknown — no usable tick"
                  if state == "unknown"
                  else "stale — no usable tick"
                  if state == "stale" else "no tick yet")
        parts.append(symbol + " — " + reason)
    else:
        _dec = 2
        while _dec < 10 and round(price, _dec) == round(
                round(price, _dec)) \
                and round(price, _dec) != price:
            _dec += 1  # 2599.999 is not 2,600.00 (web10b)
        seg = f"{symbol} {price:,.{_dec}f}"
        if state == "stale":
            seg = seg + f" (stale — last tick {_age_words(age)})"
        elif state == "closed_expected":
            seg = seg + (f" (market closed — last tick "
                         f"{_age_words(age)})")
        elif state != "live":
            # Unknown/no-tick freshness is never dressed as live.
            seg = seg + (f" (freshness unknown — last tick "
                         f"{_age_words(age)})")
        parts.append(seg)
    dxy = _fin(ticker.get("dxy"))
    # DXY is an index (~70-165 historically): 9,999,999 or 0.01
    # is corrupt, never a quote (web6b). Generous bounds.
    if dxy is not None and 1.0 <= dxy <= 1000.0:
        _ddec = 2
        while _ddec < 10 and round(dxy, _ddec) == round(
                round(dxy, _ddec)) and round(dxy, _ddec) != dxy:
            _ddec += 1  # 103.9999999 is not DXY 104.00
        parts.append(f"DXY {dxy:,.{_ddec}f}")
    else:
        # Status is the tracker's own vocabulary only: a forged
        # status cannot print a fake DXY price or a path.
        _st = ticker.get("dxy_status")
        status = "unavailable"
        if isinstance(_st, str):
            _clean = " ".join(str.__str__(_st).split())[:64]
            if _clean in _DXY_STATUSES:
                status = _clean
            elif _clean.startswith(
                    ("fetch failed", "correlation failed")):
                status = "feed fetch failed"
            elif _clean.startswith("measured (") \
                    and _clean.endswith(" bars)") \
                    and _clean[10:-6].isdigit() \
                    and 0 < int(_clean[10:-6]) <= 1000000:
                status = _clean
        parts.append("DXY — " + status)
    _sess = ticker.get("session")
    label = _SESSION_WORDS.get(str.__str__(_sess)) \
        if isinstance(_sess, str) else None
    if label:
        parts.append(label)
    _line = " · ".join(parts)
    if _restore is not None:
        _restore()
    return _line



# --- Ticker vocab freeze (web12b): clearing session words /
# DXY statuses or rebinding ticker helpers cannot forge a
# clean quote.
def _make_ticker_restore():
    _names = ("_NATO15", "_BRAILLE15", "_PHRASES15",
              "_FORGED15_PRE", "_FORGED15_SUF",
              "_readings15", "_text15", "_text15_inner",
              "_CACHE15", "_items15", "_scan15",
              "_PHRASES14", "_CAESAR14", "_ENTITY14", "_MORSE14", "_AUTHORITY14", "_RELAY14", "_SECRET_KEYS14", "_ASSIGN14_RE", "_SECRET14_RE", "_SECRET_WORDS14", "_CAESAR_SECRET14", "_Decimal14", "_Fraction14", "_num14", "_canon_raw14", "_decoded14", "_dissent14", "_secret14", "_cha17_bad", "_cha18_bad", "_object_record14", 
              "_sanitize_bento_model", "_pct_boundary",
              "render_desk_card", "_render_desk_card_mpl",
              "render_desk_card_cached", "_fingerprint",
              "_plain_snapshot", "_FIGSIZE", "_DPI",
              "_SESSION_WORDS", "_DXY_STATUSES",
              "_MAX_TICKER_PRICE", "_fin", "_age_words",
              "_dressed_symbol_part", "_phrase_dissent",
              "_ticker_dissent", "_ticker_words",
              "_TICKER_DISSENT_PHRASES", "math",
              "_DISSENT_PHRASES", "_NEGATORS",
              "_CONFUSE13", "_CONFUSE13_ALT", "_SQUASH13",
              "_SQUASH_PREFIX13", "_REFUSAL13",
              "_DISSENT_BY_FIRST13",
              "_ENCODED_REFUSAL13", "_ASSIGN13_RE",
              "_SECRET13_RE", "_fold13", "_words13",
              "_phrase13", "_assignment13", "_encoded13",
              "_dissent_text13", "_secret13", "_num13",
              "_authority_soft13", "_record_fingerprint",
              "_unicodedata13", "_re", "_base64",
              "ticker_line")
    _frozen = {}
    for _name in _names:
        if _name not in globals():
            continue
        _value = globals()[_name]
        _frozen[_name] = (dict(_value) if isinstance(_value, dict)
                          else set(_value) if isinstance(
                              _value, (set, frozenset))
                          else _value)

    _funcs13 = {}
    for _name in _names:
        _value = globals().get(_name)
        if callable(_value) and hasattr(_value, "__code__"):
            _funcs13[_name] = (
                _value, _value.__code__,
                _value.__defaults__, _value.__kwdefaults__)

    def _restore():
        _g = globals()
        # Lazy capture (web14b): helpers defined after
        # this restore was built are frozen on first use.
        for _name in _names:
            if _name not in _frozen and _name in _g:
                _value = _g[_name]
                _frozen[_name] = (
                    dict(_value) if isinstance(_value, dict)
                    else set(_value) if isinstance(
                        _value, (set, frozenset))
                    else _value)
                if callable(_value) and hasattr(
                        _value, "__code__"):
                    _funcs13[_name] = (
                        _value, _value.__code__,
                        _value.__defaults__,
                        _value.__kwdefaults__)
        _g["_restore_ticker_vocab"] = _restore
        for _name, (_func, _code, _defs, _kw) in \
                _funcs13.items():
            if _g.get(_name) is not _func:
                _g[_name] = _func
            if _func.__code__ is not _code:
                _func.__code__ = _code
            _want = _defaults13.get(_name, _defs)
            if _func.__defaults__ != _want:
                _func.__defaults__ = _want
            if _func.__kwdefaults__ != _kw:
                _func.__kwdefaults__ = _kw
        for _name, _value in _frozen.items():
            _g[_name] = (dict(_value) if isinstance(_value, dict)
                         else set(_value) if isinstance(
                             _value, (set, frozenset))
                         else _value)

    _defaults13 = {"ticker_line": (_restore,), "_phrase_dissent": (_restore,)}
    return _restore


_restore_ticker_vocab = _make_ticker_restore()
ticker_line.__defaults__ = (_restore_ticker_vocab,)
_phrase_dissent.__defaults__ = (_restore_ticker_vocab,)

_FIGSIZE = (12, 6.27)        # at 100 dpi -> 1200x627 px (LinkedIn)
_DPI = 100


def _render_desk_card_mpl(stats: dict, _model=None) -> bytes:
    """Render the desk card image from a stats dict.

    The dict is built by
    :func:`goldenswing.execution.reporting.daily_recap_image_stats`
    (the recap's builder — journal numbers identical to the text
    recap's, vitals from ``account_vitals()``); this function
    only draws.  Keys: day, pnl, r_net, trades, wins, losses,
    win_rate, open_positions, equity, balance, currency,
    drawdown_pct, drawdown_limit, halted, halt_reason.

    Optional month-target keys (reporting.monthly_target_progress,
    present only when the owner has set the display-only
    ``monthly_target`` live-config key): monthly_target,
    month_pnl, month_pct, month_label.  When monthly_target is
    absent/None the strip is not drawn and every other coordinate
    is the card's original layout — an unset target renders
    byte-identical to the card that shipped before targets
    existed.  The target never recolours: the strip follows the
    drawdown bar's neutral grammar (the one accent stays the
    P&L sign).

    Optional market ticker (the runner's ``desk_ticker`` dict,
    merged by the /desk assembly when the runner carries the
    seam): ``ticker`` with symbol, price, tick_state,
    tick_age_s, dxy, dxy_status, session.  When absent the
    ticker strip is not drawn and the layout is the card's
    original (or target-only) geometry — byte-identical to the
    card that shipped before the strip existed.  When present
    the strip draws even with every market value unavailable:
    a dead feed is named on the strip, never silently absent.
    """
    _restore_ticker_vocab()
    if not isinstance(stats, dict):
        stats = {}
    ticker = dict.get(stats, "ticker")
    has_ticker = isinstance(ticker, dict)
    # Every drawn string comes from the ONE bento model both
    # rungs read (study_page.build_bento_model) — and every
    # drawn NUMBER too: corrupt stats are unavailable in the
    # model, never re-read raw here.
    if _model is None:
        from .study_page import build_bento_model
        _model = build_bento_model(
            stats, kind="desk",
            ticker_text=ticker_line(ticker) if has_ticker else None)
    else:
        # Caller built the model from the same stats: reuse it
        # verbatim so a lying dict cannot split the two rungs.
        has_ticker = _model.get("ticker_text") is not None
    _model = _sanitize_bento_model(_model, stats)
    day = _model["day"]
    pnl = _model["pnl"] or 0.0
    trades = _model["trades"]
    win_rate = _model["win_rate_text"]
    equity = _model["equity"]
    balance = _model["balance"]
    drawdown = _model["drawdown"]
    limit = _model["drawdown_limit"]
    halted = _model["halted"]
    _badge_raw = _model.get("halt_badge")
    _badge = str.__str__(_badge_raw) \
        if isinstance(_badge_raw, str) else ""
    halt_reason = _badge.removeprefix("RISK HALT ACTIVE — ") \
        if _badge.startswith("RISK HALT ACTIVE — ") else ""
    if any(w in halt_reason.lower() for w in (
            "token", "password", "secret", "bearer", "/")):
        halt_reason = ""
    has_target = _model["target"] is not None
    month_pct = (_model["target"] or {}).get("pct")
    month_pnl = None if (_model["target"] or {}).get(
        "unavailable", True) else 0.0

    # Vertical rhythm: each optional strip (month target, market
    # ticker) steps the middle rows up to make room for it; with
    # no strip, every coordinate below is the card's original
    # layout (the byte-identical unset render above).  `level`
    # counts the strips present: 0 = original, 1 = one strip,
    # 2 = both — levels 0/1 reproduce the shipped constants
    # exactly.
    level = (1 if has_target else 0) + (1 if has_ticker else 0)
    pnl_y = (0.27, 0.335, 0.405)[level]
    pnl_h = (0.545, 0.48, 0.41)[level]
    pnl_num_y = (0.545, 0.575, 0.605)[level]
    pnl_sub_y = (0.345, 0.41, 0.475)[level]
    wr_y = (0.555, 0.585, 0.615)[level]
    wr_h = (0.26, 0.23, 0.20)[level]
    wr_val_y = (0.715, 0.725, 0.735)[level]
    wr_sub_y = (0.615, 0.63, 0.645)[level]
    wr_unavail_y = (0.685, 0.70, 0.715)[level]
    row_y = pnl_y
    row_h = (0.26, 0.23, 0.20)[level]
    row_lab_y = (0.495, 0.53, 0.565)[level]
    tr_val_y = (0.415, 0.45, 0.485)[level]
    tr_sub_y = (0.315, 0.375, 0.435)[level]
    eq_val_y = (0.42, 0.455, 0.49)[level]
    eq_sub_y = (0.325, 0.385, 0.445)[level]
    eq_unavail_y = (0.40, 0.45, 0.50)[level]

    # Strip slots above the drawdown tile, bottom-up: the ticker
    # takes the first slot; the target strip moves up one slot
    # when the ticker is also present (its content shifts by the
    # same step).  A lone strip sits in the slot the target strip
    # shipped in.
    ticker_tile_y = 0.245
    ticker_tile_h = 0.065 if has_target else 0.07
    ticker_cy = 0.278 if has_target else 0.28
    target_dy = 0.085 if has_ticker else 0.0

    fig = _mpl().figure(figsize=_FIGSIZE, dpi=_DPI)
    fig.patch.set_facecolor(_BG)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # ---------------------------------------------------------- header
    ax.text(0.02, 0.965, WORDMARK, fontsize=18, fontweight="bold",
            color=_TEXT, ha="left", va="top")
    ax.text(0.30, 0.958, "DAILY DESK", fontsize=11.5,
            fontweight="bold", color=_MUTED, ha="left", va="top")
    ax.text(0.98, 0.965, day, fontsize=12.5, family=_MONO,
            color=_MUTED, ha="right", va="top")
    ax.add_patch(_rect((0.02, 0.878), 0.96, 0.0035,
                           facecolor=_EDGE, edgecolor="none"))
    if halted:
        badge = "RISK HALT ACTIVE"
        if halt_reason:
            badge = badge + " — " + halt_reason[:80]
        ax.text(0.5, 0.848, badge, fontsize=10.5, fontweight="bold",
                color=_DOWN, ha="center", va="top")

    # ---------------------------------------------------------- P&L tile
    _tile(ax, 0.02, pnl_y, 0.56, pnl_h)
    _label(ax, 0.045, 0.78, "NET P&L — CLOSED TRADES")
    accent = _UP if pnl > 0 else (_DOWN if pnl < 0 else _MUTED)
    pnl_s = _model["pnl_text"]
    ax.text(0.30, pnl_num_y, pnl_s, fontsize=44, fontweight="bold",
            family=_MONO, color=accent, ha="center", va="center")
    sub = _model["pnl_sub"]
    ax.text(0.30, pnl_sub_y, sub, fontsize=11.5, color=_TEXT,
            ha="center", va="center")

    # ---------------------------------------------------------- win rate
    _tile(ax, 0.60, wr_y, 0.38, wr_h)
    _label(ax, 0.625, 0.78, "WIN RATE")
    if win_rate is None:
        _unavailable(ax, 0.79, wr_unavail_y, "no closed trades this day")
    else:
        wr_s = _model["win_rate_text"]
        ax.text(0.79, wr_val_y, wr_s, fontsize=30, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        sub = _model["win_rate_sub"]
        ax.text(0.79, wr_sub_y, sub, fontsize=10.5, color=_MUTED,
                ha="center", va="center")

    # ------------------------------------------------------------ trades
    _tile(ax, 0.60, row_y, 0.145, row_h)
    _label(ax, 0.617, row_lab_y, "TRADES")
    n_s = str(trades)
    ax.text(0.6725, tr_val_y, n_s, fontsize=26, fontweight="bold",
            family=_MONO, color=_TEXT, ha="center", va="center")
    sub = _model["trades_sub"]
    ax.text(0.6725, tr_sub_y, sub, fontsize=10, color=_MUTED,
            ha="center", va="center")

    # ------------------------------------------------------------ equity
    _tile(ax, 0.765, row_y, 0.215, row_h)
    _label(ax, 0.782, row_lab_y, "EQUITY")
    if equity is None:
        _unavailable(ax, 0.8725, eq_unavail_y, "account read n/a",
                     value_size=20)
    else:
        eq_s = _model["equity_text"]
        ax.text(0.8725, eq_val_y, eq_s, fontsize=17, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        if balance is not None:
            bal = _model["equity_sub"]
            ax.text(0.8725, eq_sub_y, bal, fontsize=9.5, color=_MUTED,
                    ha="center", va="center")

    # --------------------------------------- month target (owner-set)
    if has_target:
        _tile(ax, 0.02, 0.245 + target_dy, 0.96,
              0.065 if has_ticker else 0.07)
        lab = _model["target"]["label"]
        ax.text(0.045, 0.28 + target_dy, lab, fontsize=10.5,
                fontweight="bold", color=_MUTED, ha="left",
                va="center")
        if month_pnl is None or month_pct is None:
            ax.text(0.72, 0.28 + target_dy,
                    "— month-to-date P&L unavailable",
                    fontsize=10.5, color=_MUTED, ha="center",
                    va="center")
        else:
            _target_bar(ax, x0=0.315, x1=0.60, y=0.262 + target_dy,
                        h=0.022, pct=month_pct, tick_label="")
            pct_s = _model["target"]["pct_text"]
            ax.text(0.635, 0.28 + target_dy, pct_s, fontsize=13,
                    fontweight="bold", family=_MONO, color=_TEXT,
                    ha="left", va="center")
            amt = _model["target"]["amount_text"]
            ax.text(0.955, 0.28 + target_dy, amt, fontsize=10.5,
                    family=_MONO, color=_MUTED, ha="right",
                    va="center")

    # ------------------------------------- market ticker (runner-fed)
    if has_ticker:
        _tile(ax, 0.02, ticker_tile_y, 0.96, ticker_tile_h)
        ax.text(0.5, ticker_cy, _model["ticker_text"], fontsize=11.5,
                family=_MONO, color=_TEXT, ha="center", va="center")

    # ------------------------------------------- drawdown vs daily halt
    _tile(ax, 0.02, 0.075, 0.96, 0.155)
    _label(ax, 0.045, 0.195, _model["drawdown_label"])
    if drawdown is None:
        ax.text(0.5, 0.135,
                "drawdown unavailable — no day-start balance recorded",
                fontsize=11.5, color=_MUTED, ha="center", va="center")
    else:
        dd = drawdown
        drawdown_bar(ax, x0=0.045, x1=0.70, y=0.105, h=0.04,
                     drawdown=dd, limit=limit, halted=halted)
        dd_s = _model["drawdown_text"]
        ax.text(0.845, 0.16, dd_s, fontsize=15, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        state = _model["drawdown_state"]
        state_color = _DOWN if _model["drawdown_state_down"] else _MUTED
        ax.text(0.845, 0.105, state, fontsize=9.5, color=state_color,
                ha="center", va="center")

    # ---------------------------------------------------------- footer
    ax.text(0.02, 0.038, STAMP, fontsize=10.5, color=_MUTED,
            ha="left", va="center")

    buf = io.BytesIO()
    try:
        fig.savefig(buf, format="png", dpi=_DPI, facecolor=_BG,
                    metadata={"Software": "GoldenSwing charts"})
    finally:
        _mpl().close(fig)  # a failed save must not leak figures
    return buf.getvalue()


def render_desk_card(stats: dict) -> bytes:
    """Render the desk card image from a stats dict.

    Renderer ladder (CHARTS r2): the bento page
    (``charts.study_page.build_bento_page`` — JS/CSS canvas-era
    composition, Magic UI Bento Grid language) screenshotted at
    LinkedIn's 1200x627; no browser rung -> the matplotlib card
    (``_render_desk_card_mpl``), stamped ``matplotlib-fallback``.
    Both rungs draw the ONE model
    (``study_page.build_bento_model``), so numbers and honesty
    strings cannot drift between mediums.
    """
    from . import study_page
    _restore_ticker_vocab()
    if not isinstance(stats, dict):
        stats = {}
    ticker = dict.get(stats, "ticker")
    model = _sanitize_bento_model(
        study_page.build_bento_model(
            stats, kind="desk",
            ticker_text=(ticker_line(ticker)
                         if isinstance(ticker, dict) else None)),
        stats)
    try:
        shot = study_page.render_bento_png(model)
        if shot is None:
            raise RuntimeError("no browser rung available")
        png, rung = shot
        return study_page.stamp(png, rung)
    except Exception:  # noqa: BLE001 — fallback rung is the contract
        return study_page.stamp(
            _render_desk_card_mpl(stats, model), None)


#: Single-entry render cache for :func:`render_desk_card_cached`:
#: (fingerprint, png bytes).  One entry only — the card is
#: re-rendered whenever its inputs change, and a stale cache
#: must never outlive the stats it was drawn from.
_DESK_CARD_CACHE: dict = {"fingerprint": None, "png": None}
#: Guards check/render/publish as one step (conc4c): the two-field
#: entry published fingerprint-first let a concurrent reader be
#: served the previous card under the new fingerprint, and a cold
#: cache stampeded into N simultaneous renders.
_DESK_CARD_LOCK = threading.Lock()


def _fingerprint(stats) -> str | None:
    """Type-tagged canonical fingerprint of the stats dict.

    Every value carries its type, so 1 / True / "1" / 1.0, a
    list vs a tuple, an int key vs a string key, NaN vs None
    and two objects that merely stringify alike can never
    collide into one cache entry serving the wrong card.
    None when the input is too large or unrepresentable — the
    caller then renders without caching.  Exact builtin types
    only (web5b): a lying dict/str/int subclass answers the
    fingerprint one way and the render another, which served
    the previous card as current; subclasses render fresh."""
    budget = [2_000_000]

    def enc(v, depth=0):
        if depth > 32:
            raise ValueError("too deep")
        budget[0] -= 64
        if budget[0] < 0:
            raise ValueError("too large")
        if v is None:
            return ["none"]
        if type(v) is bool:
            return ["bool", v]
        if type(v) is int:
            if abs(v) > 10 ** 18:
                raise ValueError("int too large")
            return ["int", str(v)]
        if type(v) is float:
            if math.isnan(v):
                return ["float", "nan"]
            if math.isinf(v):
                return ["float", "inf" if v > 0 else "-inf"]
            return ["float", repr(v)]
        if type(v) is str:
            budget[0] -= len(v)
            return ["str", v]
        if type(v) is bytes:
            budget[0] -= len(v)
            return ["bytes", bytes(v).hex()]
        if type(v) is dict:
            items = sorted(
                ((enc(k, depth + 1), enc(val, depth + 1))
                 for k, val in v.items()),
                key=lambda kv: json.dumps(kv[0], sort_keys=True))
            return ["dict", items]
        if type(v) in (list, tuple):
            return ["list" if isinstance(v, list) else "tuple",
                    [enc(x, depth + 1) for x in v]]
        if type(v) in (set, frozenset):
            return ["set", sorted(
                (enc(x, depth + 1) for x in v),
                key=lambda x: json.dumps(x, sort_keys=True))]
        # Any other object (subclasses included) is
        # uncacheable: its answers can change between the
        # fingerprint and the render.
        raise ValueError("uncacheable type")

    try:
        raw = json.dumps(enc(stats), sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None
    return hashlib.sha256(raw).hexdigest()


def _plain_snapshot(stats):
    """Deep plain copy of exact-builtin stats, or None.

    The fingerprint and the render must read the SAME values:
    a dict mutated between fingerprinting and rendering (a
    concurrent journal update) cached the new card under the
    old fingerprint and served it as the old stats (web6b).
    Anything uncacheable (subclasses, cycles, floods) is None
    and renders fresh from the caller's dict."""
    budget = [200_000]

    def copy(v, depth=0, seen=frozenset()):
        if depth > 32 or budget[0] <= 0:
            raise ValueError("too deep/large")
        budget[0] -= 1
        if v is None or type(v) in (bool, int, float):
            return v
        if type(v) is str:
            budget[0] -= len(v)
            return v
        if type(v) is bytes:
            budget[0] -= len(v)
            return v
        if type(v) is dict:
            if id(v) in seen:
                raise ValueError("cycle")
            seen = seen | {id(v)}
            return {copy(k, depth + 1, seen):
                    copy(val, depth + 1, seen)
                    for k, val in v.items()}
        if type(v) in (list, tuple):
            if id(v) in seen:
                raise ValueError("cycle")
            seen = seen | {id(v)}
            items = [copy(x, depth + 1, seen) for x in v]
            return items if type(v) is list else tuple(items)
        if type(v) in (set, frozenset):
            items = [copy(x, depth + 1, seen) for x in v]
            return set(items) if type(v) is set \
                else frozenset(items)
        raise ValueError("uncacheable type")

    try:
        return copy(stats)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None


def render_desk_card_cached(stats: dict) -> bytes:
    """Render the desk card, reusing the last render while its
    inputs are unchanged (command-latency lane).

    The matplotlib render costs ~0.5s however fast the journal
    reads are — the fixed floor under /desk's real reply once
    the journal scans are gone.  The cache keys on a fingerprint
    of the WHOLE stats dict (day stats, monthly progress,
    vitals, ticker), so a changed price, balance or trade
    re-renders; a repeat call with unchanged inputs (flat
    market, closed market, same-tick repeat) reuses the bytes.
    Never stale by construction: any input change is a
    different fingerprint."""
    _restore_ticker_vocab()
    if not isinstance(stats, dict):
        stats = {}
    snapshot = _plain_snapshot(stats)
    if snapshot is None:
        return render_desk_card(stats)  # uncacheable: no cache
    fingerprint = _fingerprint(snapshot)
    if fingerprint is None:
        return render_desk_card(snapshot)
    with _DESK_CARD_LOCK:
        if _DESK_CARD_CACHE["fingerprint"] == fingerprint \
                and _DESK_CARD_CACHE["png"] is not None:
            return _DESK_CARD_CACHE["png"]
        png = render_desk_card(snapshot)
        if isinstance(png, (bytearray, memoryview)):
            # Never cache (or hand out) a mutable buffer a caller
            # can rewrite in place.
            png = bytes(png)
        _DESK_CARD_CACHE["png"] = png
        _DESK_CARD_CACHE["fingerprint"] = fingerprint
        return png
