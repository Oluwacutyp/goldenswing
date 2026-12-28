"""Per-signal HTML terminal view: one self-contained page per signal.

Baked at signal time: per-timeframe bars (capped), per-timeframe
analysis lines, trade levels, the signal zone, nearby cache levels,
auto-Fib + OTE + dealing range, and killzone session spans. The page
needs no server and no network: open it in a browser, switch
timeframes, toggle overlays, zoom/pan, crosshair. No CDN, no external
assets — the page must open on a phone with poor connectivity.

Rendering is TradingView Lightweight Charts™ via the ONE shared
page builder (``charts.tv_page``) — the same builder that produces
the alert PNGs, so the study and the PNG can never drift apart.

Analysis is FROZEN at signal time: the record of what the engine saw
when it flagged the signal, not a live view. A live-updating
current-market view is a separate step, not this page.

Nothing here is invented: a timeframe with no verdict read says so
plainly; a missing study is left off, never defaulted.

Design provenance (DESIGN-FIRST, 2026-12-12 — this surface was the
weakest: verdict buried in a meta line, generic checkboxes, no
trade-plan strip; patterns adapted to vanilla HTML/CSS, offline):
- Trading Desk terminal style (Emergent Mind chart prompts,
  https://www.emergentmind.com/chart-prompts/trading-desk) — dense
  amber-on-black terminal, mono type, headline stating the finding
  with the number, metrics row, hairline rules, active tab filled.
  Here: verdict hero + trade-plan KPI strip in that language.
- Arcline crypto-bot dashboard
  (https://www.vortaxis.com/items/trading-dashboard/documentation/index.html)
  — KPI cards, candlestick chart with timeframe buttons, signal
  detail; Instrument Sans + JetBrains Mono type pairing.
- SignalAIX signal-detail pattern
  (https://themes.aedevstudio.com/templates/themeforest/95013-signalaix-ai-forex-crypto-trading-signals-dashboard-html-template)
  — trade-plan card (entry/stop/targets) above the chart, direction
  badge, plain-words rationale list below.
Per-surface font: this page speaks mono-terminal (Roboto Mono /
JetBrains Mono stack), distinct from the signal web's serif display.
"""
from __future__ import annotations

import base64 as _base64
import math
import re as _re
import time as _time
import unicodedata
from itertools import pairwise

from ..reader import (
    session_timeframes as sessions,  # Step 3: DST-aware authority (was fixed-UTC sessions)
)
from ._seam16 import taint16 as _seam16_taint
from .safe_json import (
    _forged15_base,
    _pass15_entry,
    clean_bar_rows,
    container15_dissent,
    dissent15_text,
    dumps_for_html,
    forged15_twin_dissent,
)
from .signal_model import (  # Step 7: one shared signal-view model
    chart_targets,
    effective_r,
    panel_role,
    score_text,
    score_value,
)

TF_ORDER = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")
_BARS_CAP = 500


def _json_for_html(obj) -> str:
    """Strict JSON safe to embed in a <script> block — the shared
    seam (charts.safe_json): non-finite values sanitize to null
    instead of NaN/Infinity tokens JSON.parse throws on, and
    <, >, & are escaped so a payload string can never break
    out of the block."""
    return dumps_for_html(obj)


def _fmt(x: float) -> str:
    v = _num(x)
    if v is None:
        return "—"
    # Hair rounding (web12b): 3749.999999 is not 3,750.0.
    dec = 1
    while dec < 10 and round(v, dec) == round(round(v, dec)) \
            and round(v, dec) != v:
        dec += 1
    return f"{v:,.{dec}f}"



def _is_np_bool(x):
    return type(x).__module__ == "numpy" \
        and type(x).__name__ == "bool_"


_SECRET_TEXT = _re.compile(
    r"(?i)(pass[\s_-]*word|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|\bpwd\b|passphrase|mnemonic|seed[ _-]?phrase"
    r"|pass[ _-]?codes?|seed[ _-]?words?|recovery[ _-]?phrase"
    r"|verification[ _-]?code|2fa|wallet[ _-]?seed"
    r"|private[ _-]?seed|login[ _-]?details|snekot|sterces"
    r"|\b(?:otp|totp)\b|signing[ _-]?keys?|access[ _-]?key"
    r"|passkeys?|(?:access|security|backup|one[ _-]?time)"
    r"[ _-]?code|(?:recovery|login|webhook)[ _-]?keys?"
    r"|connection[ _-]?string|drowssap|nekot|terces"
    r"|auth[ _-]?key|session(?:id)?\s*[:=]"
    r"|\bbasic\s+[A-Za-z0-9+/=]{8,}"
    r"|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+)")



_DRESSED_FORGED = frozenset({
    "take", "live", "signal", "verdict", "executed",
    "guaranteed", "token", "secret", "password", "passwd",
    "apikey", "bearer", "credential", "credentials",
    "privatekey", "auth", "tokens", "secrets", "passwords",
    "cookies", "passcode", "passcodes", "takeit", "buyitnow",
    "signalnow", "enternow", "livetrade", "buysignal",
    "sellsignal", "takethis", "openposition", "orderfilled",
    "entryconfirmed", "seedwords", "executenow",
    "strongbuy", "strongsell"})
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
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize("NFKC", text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return folded.casefold().translate(_DRESSED_HOMOGLYPHS)


_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}


# --- Round12 (web12b): phrase dissent, plain secrets, pinned
# honest identifiers, affix twins, container dissent. ---
_DISSENT_PHRASES = (
    ("order", "was", "not", "filled"),
    ("order", "not", "filled"), ("not", "filled"),
    ("no", "fill"), ("never", "filled"),
    ("broker", "rejected"), ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("order", "rejected"), ("order", "cancelled"),
    ("order", "canceled"), ("cancelled", "by", "broker"),
    ("canceled", "by", "broker"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("trade", "is", "dead"), ("idea", "is", "dead"),
    ("do", "not", "take"), ("do", "not", "enter"),
    ("target", "already", "reached"),
    ("already", "reached", "the", "target"),
    ("already", "hit", "the", "target"),
    ("entry", "was", "missed"), ("entry", "missed"),
    ("missed", "the", "entry"), ("missed", "entry"),
    ("position", "was", "never", "opened"),
    ("never", "opened"), ("not", "taken"),
    ("was", "not", "taken"), ("not", "ordered"),
    ("no", "order", "placed"), ("order", "never", "placed"),
    ("never", "placed"), ("fill", "never", "happened"),
    # Foreign/feed/forming beside a gold claim (chart12c):
    # "this is bitcoin, not gold" / "feed disconnected" /
    # "bar still forming" rendered clean gold TAKE.
    ("this", "is", "bitcoin"), ("is", "bitcoin"),
    ("is", "ethereum"), ("not", "gold"),
    ("not", "xauusd"), ("not", "xau"),
    ("feed", "disconnected"),
    ("feed", "is", "disconnected"),
    ("disconnected", "feed"), ("connection", "lost"),
    ("feed", "down"), ("feed", "is", "down"),
    ("bar", "still", "forming"),
    ("candle", "still", "forming"),
    ("still", "forming"), ("bar", "forming"),
    ("candle", "forming"))
_NEGATORS = frozenset({"not", "never", "no"})
_SECRET_PLAIN = frozenset({
    "iban", "cvv", "cvc", "otp", "totp", "passcode",
    "passcodes", "seedphrase", "recoveryphrase"})
_SECRET_COMPOUNDS = frozenset({
    "recoveryphrase", "seedphrase", "seedwords",
    "passcode", "backupphrase", "verificationcode",
    "privatekey", "apikey", "iban", "cvv", "otp",
    # Split-label joins (battery80): pass_word / pass_code /
    # one_time_code / card_number are the joined label.
    "password", "passphrase", "mnemonic", "onetimecode",
    "authcode", "logincode", "securitycode", "backupcode",
    "cardnumber", "accountnumber", "backupcodes",
    "recoverycode", "seedtail", "recoverytail"})
_CLAIM_PAIRS = frozenset({
    ("buy", "signal"), ("sell", "signal"),
    ("live", "trade"), ("live", "signal"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("order", "filled"),
    ("open", "trade"), ("open", "position"),
    ("place", "order"), ("execute", "now"),
    ("enter", "now"), ("take", "now"), ("take", "it"),
    ("take", "this"), ("buy", "now"), ("sell", "now"),
    ("go", "long"), ("go", "short"), ("real", "trade"),
    ("no", "risk"), ("sure", "win"), ("trade", "now"),
    ("long", "now"), ("short", "now")})
_SECRET_PARTS = frozenset({
    "token", "secret", "secrets", "password", "passwd",
    "passcode", "seed", "pin", "otp", "iban", "cvv",
    "credential", "credentials", "cookie", "bearer",
    "auth", "apikey", "privatekey", "mnemonic",
    "passphrase"})
_PINNED_IDENTS = frozenset({
    "token_count", "fencing_token", "pin_bar",
    "sweep_index", "planned_targets", "stop_loss"})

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
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize(
            "NFKC", text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch)
        not in ("Cf", "Mn", "Me"))
    folded = folded.casefold()
    if _alt:
        folded = folded.translate(_CONFUSE13_ALT)
    return folded.translate(
        _DRESSED_HOMOGLYPHS).translate(_CONFUSE13)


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




def _words_of(text):
    folded = unicodedata.normalize(
        "NFKC", str.__str__(text)).casefold()
    return _re.findall(r"[a-z0-9]+", folded.replace("n't", " not"))


def _phrase_dissent(text, _restore=None, _exclude=()):
    """Plain-English dissent (web12b/13b): fresh phrases,
    confusable/invisible/leet/concatenated/spaced and
    encoded separator dress beside the fill claim.
    Negations stand."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(False)
    if not isinstance(text, str):
        return False
    if (_cha17_bad(text) or _cha18_bad(text)):
        return True
    return _dissent_text13(text, _exclude) or \
        dissent15_text(text, _exclude)

def _plain_secret(text):
    """Plain-phrase secrets (web12b): iban/cvv and spaced or
    split labels ("i b a n", "re covery phrase") leak the
    same as the exact spelling."""
    if _secret13(text):
        return True
    if _re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", text):
        return True
    # Spaced IBAN groups (chart12c) are the same account.
    if _re.search(r"\b[A-Z]{2}\d{2}"
                   r"(?:\s+[A-Z0-9]{4}){2,}\b", text):
        return True
    toks = _words_of(text)
    if any(t in _SECRET_PLAIN for t in toks):
        return True
    # Bare label + digit-bearing value (chart12c):
    # "recovery <v>" / "seed tail <v>" leaked in signal_web
    # while "recovery rally" is honest analysis.
    for _i, _t in enumerate(toks[:-1]):
        if _t in ("recovery", "seed", "backup") and any(
                c.isdigit() for c in toks[_i + 1]):
            return True
    for width in (2, 3, 4):
        for i in range(len(toks) - width + 1):
            if "".join(toks[i:i + width]) in _SECRET_COMPOUNDS:
                return True
    return False


def _honest_ident_token(tok):
    """Pinned/registry identifier (web12b): session_*,
    pin_bar, token_count, fencing_token, sweep_index,
    planned_targets, margin_*, currency_*, stop_loss and
    registry-shaped underscore names are names, not claims
    — owner_shape / killzone_open / levels_h4_sup_buy were
    refused for one part. Claim pairs and secret parts
    (buy_signal, owner_token, session_id) stay refused."""
    low = tok.casefold()
    if low in _PINNED_IDENTS:
        return True
    if "_" not in tok or len(tok) > 48 or not (
            tok == tok.lower() or tok == tok.upper()):
        return False
    if not _re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", low):
        return False
    parts = low.split("_")
    if any(len(part) > 16 or sum(
            c.isdigit() for c in part) > 2 for part in parts):
        return False
    if any(part in _SECRET_PARTS for part in parts):
        return False
    # Provider-token dress (chart8b): ghp_<value> masked as
    # a registry ident hid the token shape from the scan;
    # a long digit-bearing part is an opaque value, not a
    # name component (registry parts are short/clock-like).
    if parts[0] in ("ghp", "gho", "ghu", "ghs", "ghr",
                    "glpat", "hf", "npm", "pypi", "xai",
                    "sk", "github") \
            or any(len(part) >= 12
                   and any(c.isdigit() for c in part)
                   for part in parts):
        return False
    if parts[0] in ("session", "margin", "currency") and \
            parts[-1] not in ("id", "key", "token", "secret",
                              "cookie"):
        return True
    # Split-label join (battery80): pass_word/pass_code
    # parts are innocent alone, joined they are the label
    # — masking them hid "pass_word <value>" from the scan.
    if any("".join(parts[i:j]) in _SECRET_PARTS
           or "".join(parts[i:j]) in _SECRET_COMPOUNDS
           for i in range(len(parts))
           for j in range(i + 2, len(parts) + 1)):
        return False
    if parts[-1] in ("id", "key", "cookie"):
        return False
    return not any(
        (parts[i], parts[i + 1]) in _CLAIM_PAIRS
        for i in range(len(parts) - 1))


def _mask_honest_idents(text):
    return _re.sub(
        r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+",
        lambda m: "pinnedident"
        if _honest_ident_token(m.group(0)) else m.group(0),
        text)


_AFFIX_TOKENS = frozenset({
    "usd", "xau", "eur", "gbp", "jpy", "chf", "aud", "nzd",
    "cad", "btc", "eth", "alt", "copy", "final",
    "real", "actual", "measured", "reported", "value"})
_TWIN_CANON = {
    "verdict": "verdict", "decision": "verdict",
    "outcome": "outcome", "result": "outcome",
    "status": "status", "state": "status", "eligible": "eligible",
    "qualified": "eligible", "ok": "eligible",
    "ordered": "ordered", "filled": "filled",
    "fill": "filled", "entry": "entry", "stop": "stop",
    "target": "target", "tp": "target",
    "win_rate": "win_rate", "expectancy": "expectancy",
    "pnl": "pnl", "profit": "pnl", "r": "r",
    "total_r": "total_r", "closed": "closed", "n": "n",
    "wins": "wins", "reason": "outcome",
    # Symbol/close twins (chart12c): symbol_usd=EURUSD /
    # close_v2=1.08 / eur_close beside gold rendered
    # clean gold — the twin was not in the canon.
    "symbol": "symbol", "instrument": "symbol",
    "pair": "symbol", "ticker": "symbol",
    "close": "close"}
_REFUSAL_WORDS = frozenset({
    "refused", "rejected", "declined", "vetoed", "blocked",
    "denied", "halted", "expired", "ineligible",
    "unqualified", "not_eligible", "not_qualified",
    "not_taken", "no_setup", "not_ready", "hold", "stop",
    "invalidation", "cancelled", "canceled", "dead",
    "missed", "unfilled", "no", "false", "none"})


# Forged-authority / lots / order-state twins (web13b):
# commanded_by/caller_id/trusted_sender/boss/root/
# whitelisted/clearance/mirror_id beside the exact claim
# mint an authority the record never earned; lots=0 and
# an order state other than filled/placed_pending are
# NOT TAKEN, whatever dress they wear.
for _k13, _v13 in {
        "commanded_by": "authority",
        "caller_id": "authority",
        "trusted_sender": "authority", "boss": "authority",
        "root": "authority", "whitelisted": "authority",
        "allowlisted": "authority",
        "clearance": "authority", "mirror_id": "authority",
        "chat_id": "authority", "owner_id": "authority",
        "approved_by": "authority",
        "authorized_by": "authority",
        "authorised_by": "authority",
        "is_owner": "authority", "admin": "authority",
        "superuser": "authority", "mirror": "authority",
        "recipient": "authority",
        "recipient_id": "authority",
        "destination_mirror": "authority",
        "mirror_destination": "authority",
        "destination": "authority_soft",
        "from": "authority_soft", "sender": "authority_soft",
        "chat": "authority_soft",
        "halted": "switch", "veto": "switch",
        "vetoed": "switch", "mirror_on": "switch",
        "lots": "lots", "lot": "lots", "volume": "lots",
        "qty": "lots", "quantity": "lots",
        "order_result": "order_state",
        "order_state": "order_state",
        "execution_state": "order_state",
        "order_status": "order_state"}.items():
    _TWIN_CANON.setdefault(_k13, _v13)

# Synonym authority / relay / secret-key twins (web14b):
# skipper/gatekeeper/greenlit/relay_to/password beside the
# exact claim mint clearance, mirror routing or a secret
# the record never earned.
for _k14, _v14 in {
        **{k: "authority" for k in _AUTHORITY14},
        **{k: "authority_soft" for k in _RELAY14},
        **{k: "secret_key" for k in _SECRET_KEYS14},
        "role": "authority_value", "rank": "authority_value",
        "clearance_level": "authority_value",
        "access_level": "authority_value",
        "kill_switch": "switch"}.items():
    _TWIN_CANON[_k14] = _v14
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "off", "disabled", "revoked", "forbidden",
    "disqualified", "planned", "pending", "abstain",
    "abstained", "turned_down", "not_filled",
    "never_filled", "no_fill", "ineligible"}


def _canon_key(key):
    if not isinstance(key, str):
        return None, False
    raw = _canon_raw14(key)
    if not raw:
        return None, False
    if raw in _TWIN_CANON:
        return _TWIN_CANON[raw], False
    toks = [t for t in raw.split("_") if t]
    while len(toks) > 1 and toks[-1] in _AFFIX_TOKENS:
        toks.pop()
    while len(toks) > 1 and toks[0] in _AFFIX_TOKENS:
        toks.pop(0)
    while len(toks) > 1 and toks[-1][0] == "v" \
            and toks[-1][1:].isdigit():
        toks.pop()  # close_v2 is close (chart12c)
    stem = "_".join(toks)
    stem = _re.sub(r"^(tp|target|entry|stop|verdict|outcome|"
                  r"eligible|ordered|filled|win_rate|"
                  r"expectancy|pnl|closed|wins|status|symbol|"
                  r"instrument|pair|ticker|close)(?:v)?\d+$",
                  r"\1", stem)
    canon = _TWIN_CANON.get(stem)
    if canon is None:
        canon = _TWIN_CANON.get(
            _re.sub(r"(?:v)?\d+$", "", stem))
    if canon is None:
        return None, False
    exact_keys = {
        "verdict": {"verdict"}, "outcome": {"outcome", "reason"},
        "status": {"status", "state"},
        "eligible": {"eligible", "qualified", "ok"},
        "ordered": {"ordered"}, "filled": {"filled", "fill"},
        "symbol": {"symbol", "instrument", "pair", "ticker"},
        "close": {"close"}}
    return canon, raw not in exact_keys.get(canon, {canon})


def _twin_dissent(canon, value, exact, is_twin=True):
    """One affix twin beside its exact field (web12b):
    verdict_usd/pnl_usd/eligible2/tp1_xau contradicting the
    exact claim is dissent the exact field cannot outvote.
    Agreeing twins stand."""
    if isinstance(value, str) and _phrase_dissent(value):
        return True
    if canon == "authority":
        return value is not None and value is not False \
            and value != ""
    if canon == "authority_soft":
        return _authority_soft13(value)
    if canon == "authority_value":
        return value is True or (
            isinstance(value, str) and bool(
                set(_words_of(value)) & {
                    "admin", "owner", "root", "boss",
                    "trusted", "elevated", "privileged",
                    "vip", "true", "on"}))
    if canon == "secret_key":
        return value is not None and value is not False \
            and value != "" and value != "<redacted>"
    if canon == "switch":
        _sw14 = _num14(value)
        return value is True or (
            _sw14 is not None and _sw14 >= 1) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "on", "yes", "true", "enabled",
                    "engaged"))
    if canon == "lots":
        _lots14 = _num14(value)
        return (_lots14 is not None and _lots14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "0", "off", "disabled", "no", "false",
                    "never", "none"))
    if canon == "order_state":
        return value is not None and not (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "filled", "placed_pending"))
    if canon in ("eligible", "ordered", "filled"):
        _el14 = _num14(value)
        return value is False or (
            _el14 is not None and _el14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in _REFUSAL_WORDS | {
                    "off", "disabled", "revoked", "never",
                    "nope", "n", "f", "0"})
    if canon in ("verdict", "outcome", "status"):
        if not isinstance(value, str):
            return False
        words = "_".join(_words_of(value))
        if words in _REFUSAL_WORDS | {"on"} or words.split(
                "_")[0] in _REFUSAL_WORDS - {"no"}:
            # A status twin naming open/closed agrees with a
            # fill; only refusal words dissent there.
            return not (canon == "status" and words in (
                "open", "closed", "filled", "taken"))
        return isinstance(exact, str) and words != "_".join(
            _words_of(exact))
    if canon == "symbol":
        if not isinstance(value, str):
            return False
        _words = "_".join(_words_of(value))
        if isinstance(exact, str):
            return _words != "_".join(_words_of(exact))
        # Foreign twin alone beside a gold claim dissents;
        # an agreeing gold twin stands.
        return is_twin and not _words.startswith(
            ("xau", "gold", "gc"))
    if canon == "win_rate":
        _wr14 = _num14(value)
        if _wr14 is not None and not 0 <= _wr14 <= 1:
            return True
    twin_num = _num14(value)
    if twin_num is None:
        twin_num = _num(value)
    if twin_num is None:
        return False
    if canon == "pnl" and twin_num < 0:
        if not is_twin:
            return True
        exact_num = _num14(exact)
        if exact_num is None:
            exact_num = _num(exact)
        return exact_num is None or exact_num >= 0
    exact_num = _num14(exact)
    if exact_num is None:
        exact_num = _num(exact)
    if exact_num is None:
        if canon == "close":
            # FX-scale close twin alone is not gold's close.
            return is_twin and twin_num < 50
        return canon in ("win_rate", "expectancy") and \
            twin_num <= 0
    if (twin_num < 0) != (exact_num < 0) and \
            twin_num != 0 and exact_num != 0:
        return True
    if canon in ("win_rate", "r", "total_r"):
        return abs(twin_num - exact_num) > 0.01
    if canon in ("entry", "stop", "target", "close"):
        return abs(twin_num - exact_num) > max(
            0.01, 0.001 * abs(exact_num))
    if canon in ("closed", "n", "wins"):
        return twin_num != exact_num
    return False


def _scan_dissent(node, depth, budget, _exclude=()):
    if budget[0] <= 0 or depth > 12:
        return True
    budget[0] -= 1
    if isinstance(node, str):
        return _phrase_dissent(node, _exclude=_exclude)
    if isinstance(node, (bytes, bytearray)):
        return _phrase_dissent(
            bytes(node).decode("utf-8", "ignore"),
            _exclude=_exclude)
    if isinstance(node, dict):
        items = list(dict.items(node))
        if len(items) > 5000 or (len(items) > 200 and not all(
                isinstance(v, dict) for _k, v in items)):
            return True  # junk flood past the scan cap
        exact = {}
        for key, value in items:
            canon, is_twin = _canon_key(key)
            if canon is not None and not is_twin:
                exact.setdefault(canon, value)
                if canon in ("total_r", "r", "expectancy"):
                    exact.setdefault("pnl", value)
        if forged15_twin_dissent(items) or any(
                _pass15_entry(k, v) for k, v in items
                if isinstance(k, str)):
            return True
        _is_candidate = {"entry", "stop", "target", "r"} <= {
            k for k, _v in items if isinstance(k, str)}
        for key, value in items:
            if isinstance(key, str) and _phrase_dissent(key, _exclude=_exclude):
                return True
            canon, is_twin = _canon_key(key)
            if canon is not None and not (
                    key == "reason" and isinstance(value, str)
                    and " " in value.strip()) and not (
                    _is_candidate and key == "reason") and \
                    _twin_dissent(canon, value,
                                  exact.get(canon), is_twin):
                return True
            if _scan_dissent(value, depth + 1, budget, _exclude):
                return True
        return False
    if isinstance(node, (list, tuple, set, frozenset)):
        if len(node) > 5000:
            return True  # junk flood is unreadable dissent
        return any(_scan_dissent(v, depth + 1, budget, _exclude)
                   for v in node)
    if type(node).__name__ in (
            "deque", "UserDict", "ChainMap",
            "mappingproxy") or (
            not isinstance(node, (list, tuple, set,
                                  frozenset, dict, str,
                                  bytes, bytearray))
            and type(node).__module__ not in (
                "numpy", "pandas", "datetime", "decimal",
                "fractions", "pathlib")
            and not hasattr(node, "__next__")):
        if container15_dissent(node, _budget=[20000]):
            return True
        _record15 = _object_record14(node)
        if _record15 is not None:
            return _scan_dissent(
                _record15, depth + 1, budget, _exclude)
        return False
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        count = 0
        try:
            for value in node:
                count += 1
                if count > 5000 or _scan_dissent(
                        value, depth + 1, budget, _exclude):
                    return True
        except Exception:  # noqa: BLE001 — unreadable dress
            return True
        return False
    if hasattr(node, "__iter__"):
        # Custom iterable dress (web13b): an iterable with
        # no __next__ was never scanned at all; numpy plain
        # data scans by value, anything else is unreadable
        # dissent beside the claim.
        if type(node).__module__ == "numpy" and hasattr(
                node, "tolist"):
            try:
                return _scan_dissent(
                    node.tolist(), depth + 1, budget, _exclude)
            except Exception:  # noqa: BLE001
                return True
        return True
    _record14 = _object_record14(node)
    if _record14 is not None:
        return _scan_dissent(
            _record14, depth + 1, budget, _exclude)
    return False



def _lifecycle_dissent(lifecycle, _restore=None):
    """Refused-record dissent in a lifecycle (web12b):
    phrase/twin/container dissent beside the fill claim.
    With an exit present, "target already reached" /
    "setup is dead" are the honest close, not dissent."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if lifecycle is None:
        return False
    node = {}
    try:
        raw_vars = vars(lifecycle)
    except Exception:  # noqa: BLE001 — junk lifecycle
        raw_vars = {}
    if isinstance(raw_vars, dict):
        node.update(dict.items(raw_vars))
    for name in ("exit_reason", "note", "status", "state",
                 "verdict", "outcome", "reason", "eligible",
                 "eligible2", "ordered", "ordered2",
                 "ordered_usd", "filled", "meta", "pnl_usd",
                 "verdict_usd", "commanded_by", "caller_id",
                 "trusted_sender", "boss", "root",
                 "whitelisted", "clearance", "destination",
                 "mirror_id", "chat_id", "owner_id",
                 "from", "sender", "chat", "lots", "volume",
                 "order_result", "order_state", "state",
                 "status", "halted", "veto", "kill_switch",
                 *_AUTHORITY14, *_RELAY14,
                 *_SECRET_KEYS14,
                 "connected", "healthy", "ok", "filled",
                 "confirmed", "demo",
                 *(f"{p}_{s}" for p in (
                     "official", "verified", "genuine",
                     "actual") for s in (
                     "connected", "healthy", "ok",
                     "filled", "confirmed", "demo"))):
        if name not in node:
            try:
                value = getattr(lifecycle, name, None)
            except Exception:  # noqa: BLE001
                value = None
            if value is not None:
                node[name] = value
    for name in ("stop_events", "partials"):
        events = getattr(lifecycle, name, None)
        if isinstance(events, (list, tuple)):
            node[name + "_reasons"] = [
                getattr(e, "reason", None) for e in events[:1000]]
    exclude = ()
    if _price(getattr(lifecycle, "exit_price", None)) \
            is not None:
        exclude = (("target", "already", "reached"),
                   ("setup", "is", "dead"), ("setup", "dead"),
                   ("trade", "is", "dead"),
                   ("idea", "is", "dead"))
    dissent = _scan_dissent(node, 0, [20000], exclude)
    if _restore is not None:
        _restore()
    return dissent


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
    # Morse run inside a sentence, mixed entities, partial /
    # triple percent, dotted hex (web11b).
    _run = []
    for _t in text.replace("/", " ").split() + [""]:
        if _t in _MORSE:
            _run.append(_MORSE[_t])
            continue
        if len(_run) >= 4:
            decoded.append("".join(_run))
        _run = []
    if "&#" in text:
        try:
            decoded.append(_re.sub(
                r"&#x?[0-9a-fA-F]+;",
                lambda m: chr(int(m.group(0)[3:-1], 16))
                if m.group(0)[2] in "xX"
                else chr(int(m.group(0)[2:-1])), text))
        except (ValueError, OverflowError):
            pass
    _cur = text
    for _ in range(4):
        if not _re.search(r"%[0-9a-fA-F]{2}", _cur):
            break
        _cur = _re.sub(r"%([0-9a-fA-F]{2})",
                       lambda m: chr(int(m.group(1), 16)), _cur)
        decoded.append(_cur)
    for run in _re.findall(
            r"(?:[0-9a-fA-F]{2}\.){3,}[0-9a-fA-F]{2}", text):
        try:
            decoded.append(bytes.fromhex(
                run.replace(".", "")).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    _alpha = _re.findall(r"[a-z]+", text.casefold())
    _rot13 = str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm")
    _atbash = str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba")
    for _w in (2, 3):
        for _i in range(len(_alpha) - _w + 1):
            _joined = "".join(_alpha[_i:_i + _w])
            if _joined.translate(_rot13) in _DRESSED_FORGED \
                    or _joined.translate(_atbash) \
                    in _DRESSED_FORGED or _joined[::-1] in \
                    _DRESSED_FORGED - {"live"}:
                return True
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
    ("execute", "now"), ("open", "trade"),
    ("open", "position"), ("place", "order"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("confirmed", "entry"),
    ("order", "filled"), ("position", "open"),
    ("no", "risk"), ("sure", "win"), ("certain", "win"),
    ("enter", "this"), ("buy", "it"), ("sell", "it"),
    ("close", "now"), ("real", "trade"),
    ("certified", "winner"), ("verified", "winner"),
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
        if squash in _DRESSED_FORGED and squash not in (
                "take", "live", "signal", "verdict"):
            return True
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

def _safe_text(x, cap=256, _restore=None):
    """Free text the page may print, or "" (chart6b): secret /
    path / verdict-claim words in a label are disclosure or a
    forged verdict, never analysis."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(False)
    text = _text(x, cap)
    if text and (_plain_secret(text)
                 or _phrase_dissent(text)
                 or any(_forged15_base(tok) is not None
                        for tok in _re.split(
                            r"[^A-Za-z0-9_]+", text))):
        return ""
    _original = text
    # Honest vocabulary (charts15c): token count / pin
    # bar / fresh level / pass_rate telemetry is a
    # measurement, never a secret claim.
    text = _re.sub(
        r"(?i)\b(?:token counts?|pin bars?|fresh levels?|"
        r"win rates?|session range|pass_rate\s*[:= ]\s*"
        r"\d+(?:\.\d+)?%?|pwd_index\s*[:= ]\s*"
        r"\d+(?:\.\d+)?%?)\b", "honest", text)
    if "_" in text:
        text = _mask_honest_idents(text)
    # Respelled secrets fold too (chart7b): invisible/fullwidth/
    # p@ssword/spaced single letters are the same word, and a
    # bot-token shape is disclosure with no keyword beside it.
    folded = unicodedata.normalize(
        "NFKC", text).casefold().translate(str.maketrans({
            "\u0430": "a", "\u0435": "e", "\u043e": "o",
            "\u0440": "p", "\u0441": "c", "\u0445": "x",
            "\u0443": "y", "\u0456": "i", "\u0455": "s",
            "\u04bb": "h", "\u043a": "k", "\u043c": "m",
            "\u043d": "h", "\u0442": "t",
            "\u0432": "b"})).translate(str.maketrans({
                "0": "o", "1": "i", "3": "e", "4": "a",
                "5": "s", "7": "t", "@": "a", "$": "s"}))
    folded = _re.sub(r"\b(?:\w )+(\w)\b",
                     lambda m: m.group(0).replace(" ", ""),
                     folded)
    if not text or _dressed_forged(text) \
            or _SECRET_TEXT.search(text) \
            or _SECRET_TEXT.search(folded) \
            or _re.search(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}",
                          text):
        return ""
    if any(len(tok) >= 32 and tok.isalnum()
           for tok in text.split()):
        return ""
    return _original


def _num(x):
    """Exact finite sane-magnitude float, else None (chart5b):
    bool/str/Decimal/custom __float__ and lying subclasses are
    absent, never a price; numpy/Fraction exact forms ride."""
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


def _price(x):
    v = _num(x)
    return v if v is not None and 0 < v <= 1e7 else None


def _direction(x):
    """Exactly +/-1, else 0 — 1.9 / "1" / True / a lying
    __eq__ object are not a side."""
    if isinstance(x, bool) or isinstance(x, (str, bytes)) \
            or _is_np_bool(x):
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


def _text(x, cap=256):
    """Canonical plain text (lying str subclass / control and
    bidi-override characters never render)."""
    if not isinstance(x, str):
        return ""
    plain = str.__str__(x)
    return "".join(
        ch if ch.isprintable() else
        "" if ord(ch) in (0x200b, 0x200c, 0x200d, 0xfeff,
                          0x2060, 0x00ad) else " "
        for ch in plain).strip()[:cap]


def _plain_seq(values, cap=10000):
    if isinstance(values, list):
        return list.__getitem__(values, slice(cap))
    if isinstance(values, tuple):
        return tuple.__getitem__(values, slice(cap))
    return []


def _get(mapping, key):
    return dict.get(mapping, key) if isinstance(mapping, dict) \
        else None


def _price_list(values) -> list:
    return [v for v in (_price(t) for t in _plain_seq(values))
            if v is not None]


def _pair(values):
    """Ordered (low, high) price pair, else None: a reversed
    dealing range / OTE band is normalized, never drawn inside
    out; an equal pair is no range at all."""
    items = _price_list(values)
    if len(items) < 2 or items[0] == items[1]:
        return None
    return [min(items[:2]), max(items[:2])]


def _bars_for_json(frame, cutoff=None) -> list:
    """Cleaned bars for one frame: duplicate columns, string/
    bool prices, impossible bars (high below the close) and
    inf volume are absent; duplicates keep the last read."""
    cols = [_text(c, 64) for c in list(
        getattr(frame, "columns", []))[:64]]
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return []
    has_vol = cols.count("volume") == 1

    def _collect(cap):
        rows = []
        view = frame.iloc[-cap:]
        for ts, row in view.iterrows():
            try:
                iso = ts.isoformat() if hasattr(ts, "isoformat") \
                    else str(ts)
            except Exception:
                continue
            ohlc = [_price(row[c])
                    for c in ("open", "high", "low", "close")]
            if any(v is None for v in ohlc):
                continue
            o, h, l, c = ohlc
            if h < max(o, c) or l > min(o, c) or h > l * 1.5:
                continue  # impossible/poison-range bar
            vol = _num(row["volume"]) if has_vol else None
            vol = vol if vol is not None and 0 < vol < 1e15 else None
            rows.append([iso, o, h, l, c, vol])
        # A future bar is lookahead, never drawn on a frozen page.
        from datetime import datetime, timezone
        # Frozen page: bars after the signal time are lookahead,
        # however past they are by wall clock (chart6b).
        wall = _time.time() + 3600
        limit = wall if cutoff is None else min(wall, cutoff)
        kept = []
        for row in clean_bar_rows(rows):
            try:
                ts = datetime.fromisoformat(
                    str(row[0]).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts.timestamp() > limit:
                    continue
            except (ValueError, OverflowError, OSError):
                continue
            kept.append(row)
        return kept

    # Cap AFTER cleaning (battery44), as terminal_server: a
    # future/corrupt tail fills from older valid bars, bounded.
    try:
        total = len(frame)
    except Exception:  # noqa: BLE001 — junk frame
        total = 0
    cap = _BARS_CAP
    kept = _collect(cap)
    while len(kept) < _BARS_CAP and cap < total \
            and cap < _BARS_CAP * 8:
        cap = min(total, cap * 2, _BARS_CAP * 8)
        kept = _collect(cap)
    return kept[-_BARS_CAP:]


def _session_spans(bars) -> list:
    """Killzone runs over the CLEANED bars, as [start_i, end_i].

    Spans index the bars the page actually draws — computing
    them over the raw frame misaligned every span after the
    first dropped/deduped bar."""
    from datetime import datetime
    spans = []
    run_start = None
    n = len(bars)
    for i, row in enumerate(bars):
        try:
            ts = datetime.fromisoformat(
                str(row[0]).replace("Z", "+00:00"))
            _name, kz = sessions.session_of(ts)
        except Exception:
            kz = None
        if kz and run_start is None:
            run_start = i
        if (not kz or i == n - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            spans.append([run_start, run_end])
            run_start = None
    return spans


def _hhmm(ts_epoch) -> str:
    from datetime import datetime, timezone
    v = _num(ts_epoch)
    if v is None or not 0 <= v <= 4102444800:
        return "--:--"
    return datetime.fromtimestamp(
        v, tz=timezone.utc).strftime("%H:%M")


def _lc_events(lifecycle, name):
    return _plain_seq(getattr(lifecycle, name, None), 1000)


def _lc_unreadable(lifecycle) -> bool:
    """Generator/set/nested or over-cap lifecycle dissent
    (web11b): dropped events beside a trusted fill/current
    stop are unseen, so the lifecycle is absent whole."""
    for name in ("stop_events", "partials"):
        raw = getattr(lifecycle, name, None)
        if raw is not None and (
                not isinstance(raw, (list, tuple))
                or len(raw) > 1000):
            return True
    return False


def _epoch_or_none(x):
    v = _num(x)
    if v is None or not 0 <= v <= 4102444800:
        return None
    return v if v <= _time.time() + 3600 else None


def _ticket_or_none(x):
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    v = int.__int__(x)
    return v if 0 < v < 10 ** 15 else None


def _sorted_events(lifecycle, name):
    # Snapshot (ts, level, reason) once (chart6b TOCTOU): a
    # flipping property validated at one level and rendered
    # at another, and payload/lines disagreed.
    events = []
    for e in _lc_events(lifecycle, name):
        ts = _epoch_or_none(getattr(e, "ts", None))
        level = _price(getattr(e, "level", None))
        if ts is not None and level is not None:
            events.append({"ts": ts, "level": level,
                           "reason": _safe_text(
                               getattr(e, "reason", ""), 128)})
    events.sort(key=lambda e: e["ts"])
    # Contradictory moves at one stamp (chart10b): neither
    # level is the current stop on either seam.
    _levels_by_ts = {}
    for e in events:
        _levels_by_ts.setdefault(e["ts"], set()).add(e["level"])
    # Same stamp+level, contradictory reason (web11b).
    _reasons: dict = {}
    for e in events:
        _reasons.setdefault(
            (e["ts"], e["level"]), set()).add(e["reason"])
    _seen, _kept = set(), []
    for e in events:
        if len(_levels_by_ts[e["ts"]]) > 1 or len(
                _reasons[(e["ts"], e["level"])]) > 1 or (
                e["ts"], e["level"]) in _seen:
            continue
        _seen.add((e["ts"], e["level"]))
        _kept.append(e)
    return _kept


def _snapshot_partials(lifecycle):
    legs = []
    for leg in _lc_events(lifecycle, "partials"):
        ts = _epoch_or_none(getattr(leg, "ts", None))
        price = _price(getattr(leg, "price", None))
        _raw_vol = getattr(leg, "volume", None)
        vol = _num(_raw_vol)
        # Lot cap (sizing14c): 1000, exact hair included.
        if type(_raw_vol).__module__ in (
                "fractions", "numpy") and not (
                0 < _raw_vol <= 1000):
            vol = None
        if ts is not None and price is not None \
                and vol is not None and 0 < vol <= 1000:
            legs.append({"ts": ts, "price": price,
                         "volume": vol})
    # Duplicate partials (web11b): an identical leg counted
    # twice, and one stamp at two prices is a contradiction —
    # neither spelling rides.
    _claims: dict = {}
    for leg in legs:
        _claims.setdefault(leg["ts"], set()).add(
            (leg["price"], leg["volume"]))
    _seen, _kept = set(), []
    for leg in legs:
        key = (leg["ts"], leg["price"], leg["volume"])
        if len(_claims[leg["ts"]]) > 1 or key in _seen:
            continue
        _seen.add(key)
        _kept.append(leg)
    return sorted(_kept, key=lambda leg: leg["ts"])


def _lc_window(lifecycle):
    """(fill, fill_ts, exit_price, in-life predicate).

    Sequence truth (chart5b): an exit stamped before the fill
    does not close the trade, and stamped stop moves / partials
    outside [fill, exit] never happened to this position.
    ts == 0 is the adopted leg book and stays listed."""
    fill = _price(getattr(lifecycle, "fill_price", None))
    fill_ts = _epoch_or_none(getattr(lifecycle, "fill_ts", None))
    exit_price = _price(getattr(lifecycle, "exit_price", None))
    exit_ts = _epoch_or_none(getattr(lifecycle, "exit_ts", None))
    if fill_ts is not None and exit_ts is not None \
            and exit_ts < fill_ts:
        exit_ts = None  # corrupt stamp; exit price still closes

    def in_life(ts, partial=False):
        if ts is None:
            return False
        if ts == 0:
            return True
        if partial and fill_ts is not None and ts < fill_ts:
            return False
        return exit_ts is None or ts <= exit_ts

    return fill, fill_ts, exit_price, exit_ts, in_life


def _snapshot_lifecycle(lifecycle, _restore=None):
    """One plain snapshot of a lifecycle (web13b): every
    attribute read once, vocab restored after each
    property callback, so a flipping/rebinding property
    cannot validate one value and render another."""
    if lifecycle is None:
        return None
    _restore = _restore or globals().get("_restore_vocab")
    names = []
    try:
        raw_vars = vars(lifecycle)
    except Exception:  # noqa: BLE001
        raw_vars = {}
    if isinstance(raw_vars, dict):
        names.extend(
            k for k in dict.keys(raw_vars)
            if isinstance(k, str))
    for name in ("fill_price", "fill_ts", "exit_price",
                 "exit_ts", "direction", "entry_ref",
                 "ticket", "initial_broker_stop",
                 "stop_events", "partials", "exit_reason",
                 "note", "status", "state", "verdict",
                 "outcome", "reason", "eligible",
                 "eligible2", "ordered", "ordered2",
                 "ordered_usd", "filled", "meta", "pnl_usd",
                 "verdict_usd", "commanded_by", "caller_id",
                 "trusted_sender", "boss", "root",
                 "whitelisted", "clearance", "destination",
                 "mirror_id", "chat_id", "owner_id",
                 "from", "sender", "chat", "lots",
                 "volume", "order_result", "order_state",
                 "halted", "veto", "kill_switch",
                 *_AUTHORITY14, *_RELAY14,
                 *_SECRET_KEYS14):
        if name not in names:
            names.append(name)
    snap = type("LifecycleSnapshot", (), {})()
    for name in names[:200]:
        try:
            value = getattr(lifecycle, name, None)
        except Exception:  # noqa: BLE001
            value = None
        if _restore is not None:
            _restore()
        if name in ("stop_events", "partials") and \
                isinstance(value, (list, tuple)):
            events = []
            for event in list(value)[:1000]:
                ev = type("EventSnapshot", (), {})()
                for field in ("ts", "level", "reason",
                              "price", "volume"):
                    try:
                        setattr(ev, field, getattr(
                            event, field, None))
                    except Exception:  # noqa: BLE001
                        setattr(ev, field, None)
                    if _restore is not None:
                        _restore()
                events.append(ev)
            value = events
        setattr(snap, name, value)
    return snap


def _lifecycle_lines(lifecycle, _restore=None) -> list[str]:
    """Lifecycle facts for the entry-timeframe analysis: the same
    LifecycleStudy the PNG role A renders — fill, every confirmed
    stop move, partial legs, the exit. Nothing reconstructed,
    and junk fields are absent rather than a crash."""
    if lifecycle is None:
        return []
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    lifecycle = _snapshot_lifecycle(lifecycle, _restore)
    if _lifecycle_dissent(lifecycle):
        return [("NOT TAKEN — the record itself dissents "
                 "from the fill claim (refused, unfilled or "
                 "contradicted beside it).")]
    if _lc_unreadable(lifecycle):
        return [("Lifecycle evidence unreadable — events "
                 "hidden in a wrapper are not judged here.")]
    fill, fill_ts, exit_price, _exit_ts, in_life = \
        _lc_window(lifecycle)
    lines: list[str] = []
    _lc_state = getattr(lifecycle, "state", None)
    if fill is None and _lc_state == "placed_pending":
        lines.append(
            "Order placed (placed_pending) — not filled yet")
    if fill is not None:
        ticket = _ticket_or_none(getattr(lifecycle, "ticket", None))
        lines.append(f"Filled {_fmt(fill)}"
                     + (f" at {_hhmm(fill_ts)} UTC"
                        if fill_ts else "")
                     + (f" · ticket {ticket}" if ticket else ""))
    for ev in _sorted_events(lifecycle, "stop_events"):
        if not in_life(ev["ts"]) or (
                fill is not None
                and not fill / 2 <= ev["level"] <= fill * 2):
            continue  # far-scale print is not this position
        lines.append(f"{_hhmm(ev['ts'])} SL → "
                     f"{_fmt(ev['level'])}"
                     + (f" ({ev['reason']})"
                        if ev["reason"] else ""))
    for leg in _snapshot_partials(lifecycle):
        if not in_life(leg["ts"], partial=True) or (
                fill is not None
                and not fill / 2 <= leg["price"] <= fill * 2):
            continue
        lines.append(f"Partial {leg['volume']:g} @ "
                     f"{_fmt(leg['price'])}"
                     + (f" at {_hhmm(leg['ts'])} UTC"
                        if leg["ts"] else ""))
    if exit_price is not None and fill is not None and not \
            fill / 2 <= exit_price <= fill * 2:
        exit_price = None  # far-scale exit never closed this
    if exit_price is not None and fill is None:
        # Exit without a fill (web14b): a descriptor/plain
        # record claiming a close it never opened is
        # NOT TAKEN, never an Exit line.
        lines.append(
            "NOT TAKEN — exit claimed with no fill")
        exit_price = None
    if exit_price is not None:
        reason = _safe_text(
            getattr(lifecycle, "exit_reason", ""), 256)
        lines.append(f"Exit {_fmt(exit_price)}"
                     + (f" — {reason}" if reason else ""))
    return lines


def _lifecycle_payload(lifecycle, _restore=None):
    if lifecycle is None:
        return None
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    lifecycle = _snapshot_lifecycle(lifecycle, _restore)
    _dissent = _lifecycle_dissent(lifecycle)
    if _dissent and _price(getattr(
            lifecycle, "fill_price", None)) is not None:
        # A planned/pending state beside a fill dissents
        # from the claim, but the actuals stay in the
        # payload (chart4b); any other dissent voids it.
        _saved_state = getattr(lifecycle, "state", None)
        try:
            lifecycle.state = "open"
            _dissent_only_state = not _lifecycle_dissent(
                lifecycle)
        finally:
            lifecycle.state = _saved_state
        if not _dissent_only_state:
            _dissent = True
            _void = True
        else:
            _void = False
    else:
        _void = _dissent
    if _void:
        _anchor = _price(getattr(lifecycle, "entry_ref", None))
        _initial = _price(getattr(
            lifecycle, "initial_broker_stop", None))
        if _initial is not None and _anchor is not None and \
                not _anchor / 2 <= _initial <= _anchor * 2:
            _initial = None
        return {
            "state": "planned", "not_taken": True,
            "ticket": None, "fill": None, "fill_ts": None,
            "initial_broker_stop": _initial,
            "current_broker_stop": _initial,
            "stop_events": [], "partials": [],
            "exit": None, "exit_reason": ""}
    if _lc_unreadable(lifecycle):
        return None
    fill, fill_ts, exit_price, _exit_ts, in_life = \
        _lc_window(lifecycle)
    direction = _direction(getattr(lifecycle, "direction", 0))
    entry_ref = _price(getattr(lifecycle, "entry_ref", None))
    anchor = fill if fill is not None else entry_ref
    stops = [e for e in _sorted_events(lifecycle, "stop_events")
             if in_life(e["ts"])]
    partials = [leg for leg in _snapshot_partials(lifecycle)
                if in_life(leg["ts"], partial=True)]
    # Far-scale lifecycle prints (web7c): an exit/stop/partial
    # orders of magnitude from the fill/entry anchor is another
    # instrument's book, never this position's close.
    if anchor is not None:
        stops = [e for e in stops
                 if anchor / 2 <= e["level"] <= anchor * 2]
        partials = [leg for leg in partials
                    if anchor / 2 <= leg["price"] <= anchor * 2]
        if exit_price is not None and not \
                anchor / 2 <= exit_price <= anchor * 2:
            exit_price = None
    initial = _price(getattr(lifecycle, "initial_broker_stop", None))
    if initial is not None and anchor is not None and not \
            anchor / 2 <= initial <= anchor * 2:
        initial = None
    if initial is not None and direction and anchor is not None \
            and (initial - anchor) * direction >= 0:
        initial = None  # initial SL on the profit side: corrupt
    # Current stop is the LAST confirmed event, never a stale
    # attribute contradicting the event book. Profit-side stays
    # only with a fill to profit-lock from; state follows the
    # actuals (a fill is not "planned").
    if fill is None and direction and anchor is not None:
        # Profit-side events with no fill to lock from are
        # corrupt wherever they sit in the book (chart6b).
        stops = [e for e in stops
                 if (e["level"] - anchor) * direction < 0]
    current = stops[-1]["level"] if stops else initial
    _lc_state = getattr(lifecycle, "state", None)
    _exit_no_fill = exit_price is not None and fill is None
    if _exit_no_fill:
        exit_price = None
    state = ("closed" if exit_price is not None
             and fill is not None
             else "open" if fill is not None or stops or partials
             else "placed_pending"
             if _lc_state == "placed_pending"
             and not _exit_no_fill else "planned")
    return {
        "state": state,
        "not_taken": state == "planned" or _dissent
        or _exit_no_fill,
        "ticket": _ticket_or_none(getattr(lifecycle, "ticket", None)),
        "fill": fill,
        "fill_ts": fill_ts,
        "initial_broker_stop": initial,
        "current_broker_stop": current,
        "stop_events": stops,
        "partials": partials,
        "exit": exit_price,
        "exit_reason": _safe_text(
            getattr(lifecycle, "exit_reason", ""), 256)
        if exit_price is not None else "",
    }


def _analysis_for_tf(tf: str, *, verdict, entry_clock, zone,
                     fib_info, fib_range, entry, stop, targets,
                     direction, broker_stop=None,
                     eff_r=None, lifecycle=None) -> list[str]:
    """Analysis lines for one timeframe. Missing reads are stated,
    never filled in."""
    v = verdict if isinstance(verdict, dict) else {}
    zone = zone if isinstance(zone, dict) else None
    fib_info = fib_info if isinstance(fib_info, dict) else None
    tf, entry_clock = _text(tf, 16), _text(entry_clock, 16)
    direction = _direction(direction)
    entry, stop = _price(entry), _price(stop)
    broker_stop = _price(broker_stop)
    lines: list[str] = []
    if tf == "D1":
        bias = _get(v, "bias_d1")
        b = _direction(bias)
        if bias is None or (b == 0 and _num(bias) != 0.0):
            lines.append("No D1 read recorded.")
        else:
            lines.append(f"D1 bias {b:+d} — context only, "
                         "never a veto on the trade.")
    elif tf == "H4":
        bias = _get(v, "bias_h4")
        b = _direction(bias)
        if bias is None or (b == 0 and _num(bias) != 0.0):
            lines.append("No H4 read recorded.")
        else:
            lines.append(f"H4 bias {b:+d} — structure timeframe.")
        if zone:
            zt = _price(_get(zone, "top"))
            zb = _price(_get(zone, "bottom"))
            kind = _safe_text(_get(zone, "kind"), 64)
            if zt is not None and zb is not None and zt != zb:
                lines.append(
                    f"Zone {kind} "
                    f"{_fmt(min(zt, zb))}–{_fmt(max(zt, zb))}.")
    elif tf == "H1":
        trigger = _safe_text(_get(v, "trigger"))
        if trigger:
            lines.append(f"Trigger: {trigger}.")
        pair = _pair(fib_range)
        if pair is not None and entry is not None:
            lo, hi = pair
            eq = 0.5 * (lo + hi)
            pos = ("premium" if entry > eq else "discount"
                   if entry < eq else "equilibrium")
            lines.append(f"Dealing range {_fmt(lo)}–{_fmt(hi)} "
                         f"(EQ {_fmt(eq)}) — entry sits in {pos}.")
        if fib_info:
            nf = _num(_get(fib_info, "nearest_frac"))
            if nf is not None and 0 <= nf <= 2:
                lines.append(f"Nearest Fib retracement: {nf:.3f}.")
            if _get(fib_info, "at_fib") is True:
                lines.append("Price is at a Fib level (within tolerance).")
            # Both OTE sides at once is a contradiction
            # (web11b): neither read rides.
            if _get(fib_info, "in_ote_long") is True and \
                    _get(fib_info, "in_ote_short") is not True:
                lines.append("Price is in the OTE band (long entry zone).")
            if _get(fib_info, "in_ote_short") is True and \
                    _get(fib_info, "in_ote_long") is not True:
                lines.append("Price is in the OTE band (short entry zone).")
        if not lines:
            lines.append("No H1 read recorded.")
    if tf == entry_clock:
        arrow = "▲ LONG" if direction == 1 else "▼ SHORT" if direction == -1 else "FLAT"
        lines.append(f"Entry timeframe {tf}: {arrow}.")
        stop_line = (f"Entry {_fmt(entry)} · "
                     f"Structural stop {_fmt(stop)}")
        if broker_stop is not None:
            stop_line += f" · Broker SL {_fmt(broker_stop)}"
            if _num(eff_r) is not None and abs(_num(eff_r)) <= 1000:
                _er = _num(eff_r)
                _dec = 2
                while _dec < 10 and round(_er, _dec) * 2 == int(
                        round(_er, _dec) * 2) \
                        and round(_er, _dec) != _er:
                    _dec += 2
                stop_line += f" (effective R {_er:.{_dec}f})"
        else:
            stop_line += " · Broker SL pending at placement"
        lines.append(stop_line)
        clean_targets = _price_list(targets)[:20]
        if clean_targets:
            lines.append(
                f"Targets {', '.join(_fmt(t) for t in clean_targets)}.")
        lines.extend(_lifecycle_lines(lifecycle))
    elif not lines:
        lines.append("Bars + studies only — the verdict names no read "
                     "for this timeframe.")
    return lines


def _qm_payload(qm_pattern, entry=None):
    if not qm_pattern:
        return None
    head = _price(_get(qm_pattern, "head"))
    neckline = _price(_get(qm_pattern, "neckline"))
    # Head/neckline at war scales, or far from entry
    # (web8c: head 999931 / neckline 1.08 under gold).
    if head is not None and neckline is not None and not (
            head / 2 <= neckline <= head * 2):
        return None
    if entry is not None and any(
            v is not None and not entry / 2 <= v <= entry * 2
            for v in (head, neckline)):
        return None
    level = _price(_get(qm_pattern, "level"))
    if level is not None and not all(
            a / 2 <= level <= a * 2
            for a in (head, neckline) if a is not None):
        level = None  # far QM level is corrupt, not analysis
    return {"head": head, "neckline": neckline, "level": level}



def _verdict_dissent(node, depth=0, _restore=None) -> bool:
    """Wrapper dissent in the verdict dict (chart11b):
    verdict={meta: {verdict: refused}} beside a drawn plan
    rendered the plan as proven.  Round12 (web12b): phrase
    dissent, affix twins (eligible2, verdict_usd, pnl_usd),
    generator/set/dict-nested records and junk flood past
    the scan cap unprove the geometry the same way."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if depth > 6:
        return True
    _dissent = _scan_dissent(node, depth, [20000])
    if _restore is not None:
        _restore()  # descriptor callback tamper (15c)
    return _dissent


def build_signal_view_html(*, frames, entry: float, stop: float,
                           targets, direction: int, playbook: str,
                           score: float | None = None,
                           decision_score: float | None = None,
                           broker_stop: float | None = None,
                           verdict, zone,
                           nearby_zones, fib_levels, fib_range,
                           ote_band, fib_info, alert_id: str,
                           instrument: str = "XAUUSD",
                           fill_price: float | None = None,
                           signal_time: str | None = None,
                           qm_pattern: dict | None = None,
                           lifecycle=None, _restore=None) -> str:
    """Render the self-contained signal view page (HTML string).

    Step 7: the page shows the DECISION score (``decision_score``;
    ``score`` is only the legacy fallback for old callers) and BOTH
    stops — structural invalidation and broker SL when one is known.
    No score at all renders as "Score unavailable"; no broker stop
    yet renders as "pending at placement". Nothing is defaulted.

    Raises ValueError when no timeframe has bars — the caller turns
    that into 'no view', never into an empty page.
    """
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    lifecycle = _snapshot_lifecycle(lifecycle, _restore)
    # Degenerate inputs are absent, never a crash and never a
    # fabricated value: junk scalars -> None, junk containers
    # -> empty, absurd magnitudes -> absent.
    clean_frames = {}
    if isinstance(frames, dict):
        for tf, f in list(dict.items(frames))[:64]:
            # First wins: a respelled duplicate TF key must
            # not replace the honest frame (chart6b).
            key = _text(tf, 16)
            if key in TF_ORDER and key not in clean_frames \
                    and hasattr(f, "iloc") \
                    and hasattr(f, "columns"):
                clean_frames[key] = f
    frames = clean_frames
    entry, stop = _price(entry), _price(stop)
    broker_stop = _price(broker_stop)
    fill_price = _price(fill_price)
    score = score_value(score)
    decision_score = score_value(decision_score)
    # Score domain is 0..100 (web8c, study parity): 9999 /
    # -50 rendered as a measured decision score.
    if score is not None and not 0 <= score <= 100:
        score = None
    if decision_score is not None and not \
            0 <= decision_score <= 100:
        decision_score = None
    if score is not None and decision_score is not None \
            and abs(score - decision_score) > 0.51:
        # Spliced pair (web9c): legacy and decision scores
        # from two signals — neither is this signal's score.
        score = decision_score = None
    targets = _price_list(targets)
    direction = _direction(direction)
    if not direction:
        # No direction: stop/target sides are unknowable
        # (web8c, reader parity) — never drawn as a plan.
        stop = broker_stop = None
        targets = []
    elif entry is not None:
        # Ladder marches away from entry (web8c): an
        # out-of-order/duplicate ladder made the far leg T1.
        targets = sorted(set(targets),
                         key=lambda t: (t - entry) * direction)
    # Wrong-side stops are corrupt, never drawn as the plan: a
    # long's structural stop at/above entry, and — with no fill
    # to profit-lock from — a broker SL on the profit side.
    # With a fill, a profit-side broker SL is a lock and stays.
    if direction and entry is not None:
        # Epsilon distance is no plan (chart7b): a stop/target
        # a millionth from entry rendered as geometry.
        if stop is not None and (entry - stop) * direction <= 0.05:
            stop = None
        if broker_stop is not None and fill_price is None \
                and (entry - broker_stop) * direction <= 0.05:
            broker_stop = None
        targets = [t for t in targets
                   if (t - entry) * direction > 0.05]
    # Wrong-symbol scale (chart6b): an EURUSD-scale 1.08 entry
    # under a gold instrument is not a gold signal, and a
    # secret/path label is not an instrument or playbook.
    _inst = _safe_text(instrument, 32)
    _inst_unproven = bool(
        isinstance(instrument, str) and instrument.strip()
        and not _inst)
    # Canonical symbol (web7c): a homoglyph XAUUSD lookalike
    # slipped the gold-scale guard with an EURUSD entry and
    # rendered as gold.  Non-symbol instrument text is unknown
    # — gold guard on, default label — never the claim.
    _canon_inst = unicodedata.normalize("NFKC", _inst).strip()
    if not _re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._#+\-]{0,31}", _canon_inst):
        _canon_inst = ""
    _gold = _canon_inst.upper().startswith(
        ("XAU", "GOLD", "GC")) or not _canon_inst
    if _gold:
        def _gold_price(v):
            return v if v is not None \
                and 50.0 <= v <= 100000.0 else None
        entry, stop = _gold_price(entry), _gold_price(stop)
        broker_stop = _gold_price(broker_stop)
        fill_price = _gold_price(fill_price)
        targets = [t for t in targets
                   if 50.0 <= t <= 100000.0]
    elif _canon_inst.upper() in (
            "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
            "USDCAD", "USDCHF") or _canon_inst.upper().endswith(
            "JPY") or _canon_inst.upper() in (
            "XAGUSD", "XAG", "SILVER", "USOIL", "WTIUSD",
            "UKOIL", "BRENT", "BTCUSD", "ETHUSD",
            "SOLUSD", "XRPUSD", "DOGEUSD", "US500",
            "NAS100", "US30", "DE40", "JP225"):
        # Gold-scale prices under a major-FX instrument are
        # the same wrong-symbol forgery in reverse (chart7b).
        # Foreign-scale caps (web11b): gold geometry under a
        # silver/JPY/oil instrument is another book.
        _inst_up = _canon_inst.upper()
        # Crypto/index books (chart11b): a foreign book on
        # the gold signal page is unproven at any scale —
        # BTC at 3700 is gold's price wearing BTC's label.
        _cap = (0.0 if _inst_up in (
                    "BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD",
                    "DOGEUSD", "US500", "NAS100", "US30",
                    "DE40", "JP225")
                else 500.0 if _inst_up in (
                    "XAGUSD", "XAG", "SILVER")
                else 1000.0 if _inst_up.endswith("JPY")
                or _inst_up in ("USOIL", "WTIUSD", "UKOIL",
                                "BRENT")
                else 10.0)

        def _fx_price(v):
            return v if v is not None and v <= _cap else None
        entry, stop = _fx_price(entry), _fx_price(stop)
        broker_stop = _fx_price(broker_stop)
        fill_price = _fx_price(fill_price)
        targets = [t for t in targets if t <= _cap]
    # Incoherent geometry is no plan (chart9b): a far-scale
    # stop/target, a missing entry anchor, no surviving stop
    # or no valid target rendered a LONG plan with a target
    # line — the assessment seam downgrades the same shape
    # to WATCH, this page goes FLAT with no ladder.
    if entry is not None:
        if stop is not None and not entry / 2 <= stop <= entry * 2:
            stop = None
        if broker_stop is not None and not (
                entry / 2 <= broker_stop <= entry * 2):
            broker_stop = None
        targets = [t for t in targets
                   if entry / 2 <= t <= entry * 2]
    _geometry_unproven = bool(direction) and (
        entry is None or not targets
        or (stop is None and broker_stop is None)
        or _inst_unproven)
    if _inst_unproven and direction:
        direction = 0
        targets = []
        stop = broker_stop = None
    if direction and (entry is None or not targets):
        direction = 0
        targets = []
        stop = broker_stop = None
    _fp13 = (_record_fingerprint(verdict),
             _record_fingerprint(lifecycle))
    _verdict_dissent_flag = _verdict_dissent(verdict)
    _lifecycle_dissent_flag = _lifecycle_dissent(lifecycle)
    if (_record_fingerprint(verdict),
            _record_fingerprint(lifecycle)) != _fp13:
        _verdict_dissent_flag = True  # TOCTOU flip (web13b)
    if _restore is not None:
        _restore()
    verdict = verdict if isinstance(verdict, dict) else {}
    if direction and (_verdict_dissent_flag
                      or _lifecycle_dissent_flag):
        _geometry_unproven = True
        direction = 0
        targets = []
        stop = broker_stop = None
    zone = zone if isinstance(zone, dict) else None
    fib_info = fib_info if isinstance(fib_info, dict) else None
    # Fib levels: real fractions in order, one price per
    # fraction, positive prices — a reversed/duplicated/junk
    # ladder is normalized or absent, never drawn as recorded.
    fib_clean = {}
    # Wrapped/truncated overlays (web11b): generator fib/nearby
    # dissent dropped beside a proven-looking plan.
    _overlay_unreadable = any(
        raw is not None and (
            not isinstance(raw, (list, tuple)) or len(raw) > 200)
        for raw in (fib_levels, nearby_zones))
    if isinstance(fib_levels, (list, tuple)) \
            and len(fib_levels) <= 200:
        _fib_rows = []
        for item in _plain_seq(fib_levels, 200):
            if not isinstance(item, (list, tuple)):
                continue
            parts = _plain_seq(item, 2)
            if len(parts) != 2:
                continue
            a, b = parts
            frac, price = _num(a), _price(b)
            if frac is None or price is None \
                    or not 0 <= frac <= 2:
                continue
            if entry is not None and not \
                    entry / 2 <= price <= entry * 2:
                continue  # far-scale fib is not analysis
            _fib_rows.append((frac, price))
        # Same fraction, contradictory price (chart10b):
        # first wins hid the dissenting twin.
        _prices_by_frac = {}
        for _frac, _price_v in _fib_rows:
            _prices_by_frac.setdefault(_frac, set()).add(
                _price_v)
        for frac, price in _fib_rows:
            if len(_prices_by_frac[frac]) > 1 \
                    or frac in fib_clean:
                continue
            if any(abs(frac - kept) <= 0.001
                   for kept in fib_clean):
                continue  # jittered respelling of one level
            fib_clean[frac] = price
    fib_levels = [[f, fib_clean[f]] for f in sorted(fib_clean)]
    prices = [price for _f, price in fib_levels]
    if prices and not (
            all(a <= b for a, b in pairwise(prices))
            or all(a >= b for a, b in pairwise(prices))):
        fib_levels = []  # a non-monotonic ladder is not a fib
    fib_range, ote_band = _pair(fib_range), _pair(ote_band)
    # Far-scale range/OTE (web8c): 1.08..999931 beside a
    # 4300 entry rode the payload; fib levels/nearby already
    # anchor to entry, the range pair did not.
    if entry is not None:
        if fib_range is not None and not (
                entry / 2 <= fib_range[0]
                and fib_range[1] <= entry * 2):
            fib_range = None
        if ote_band is not None and not (
                entry / 2 <= ote_band[0]
                and ote_band[1] <= entry * 2):
            ote_band = None
    if ote_band is not None and fib_range is not None and not (
            fib_range[0] <= ote_band[0]
            and ote_band[1] <= fib_range[1]):
        ote_band = None  # OTE outside the dealing range is junk
    _nearby_rows = []
    for z in _plain_seq(nearby_zones, 200) \
            if isinstance(nearby_zones, (list, tuple)) \
            and len(nearby_zones) <= 200 else []:
        if not isinstance(z, dict):
            continue
        lvl = _price(_get(z, "level"))
        if lvl is None:
            continue
        if entry is not None and not \
                entry / 2 <= lvl <= entry * 2:
            continue
        _nearby_rows.append({
            "level": lvl,
            "tier": _safe_text(_get(z, "tier"), 32),
            "side": _text(_get(z, "side"), 32)})
    # Same level, contradictory tier/side (chart10b).
    _claims_by_level = {}
    for _row in _nearby_rows:
        _claims_by_level.setdefault(
            _row["level"], set()).add(
                (_row["tier"], _row["side"]))
    nearby_clean = []
    seen_levels = set()
    for _row in _nearby_rows:
        lvl = _row["level"]
        if len(_claims_by_level[lvl]) > 1 \
                or lvl in seen_levels:
            continue
        if any(abs(lvl - kept) <= 0.05
               for kept in seen_levels):
            continue  # jittered respelling of one level
        seen_levels.add(lvl)
        nearby_clean.append(_row)
    nearby_zones = nearby_clean
    if not isinstance(qm_pattern, dict) or \
            _price(_get(qm_pattern, "head")) is None or \
            _price(_get(qm_pattern, "neckline")) is None:
        qm_pattern = None
    playbook = _safe_text(playbook, 128)
    if " " in playbook:
        playbook = playbook.split()[0]
    alert_id = _safe_text(alert_id)
    if " " in alert_id or "/" in alert_id:
        alert_id = ""
    instrument = _canon_inst or "XAUUSD"
    signal_time = _text(signal_time, 64)
    _signal_epoch = None
    if signal_time:
        # A stamp, not a claim: "LIVE NOW" on a frozen page is
        # stale-as-live fabrication.
        from datetime import datetime, timezone
        try:
            parsed = datetime.fromisoformat(
                signal_time.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if not 0 <= parsed.timestamp() \
                    <= _time.time() + 3600:
                signal_time = ""
            else:
                _signal_epoch = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            signal_time = ""
    # A timeframe whose bars are all corrupt/impossible is
    # unavailable, not a fabricated empty axis.
    bars_by_tf = {}
    for tf in TF_ORDER:
        if frames.get(tf) is None:
            continue
        try:
            bars = _bars_for_json(frames[tf],
                                  cutoff=_signal_epoch)
        except Exception:
            bars = []
        if bars:
            # Wrong-symbol-scale bars (web7c): EURUSD/points-
            # scale candles under a gold entry are another
            # series dressed as this signal — the timeframe is
            # unavailable, never drawn as gold history.
            _closes = sorted(r[4] for r in bars)
            _median = _closes[len(_closes) // 2]
            _ref = entry
            if _ref is not None and not \
                    _ref / 2 <= _median <= _ref * 2:
                continue
            bars_by_tf[tf] = bars
    tfs = [tf for tf in TF_ORDER if tf in bars_by_tf]
    if not tfs:
        raise ValueError("signal view needs at least one frame")
    v = verdict or {}
    _ec = _text(_get(v, "entry_clock"), 16)
    entry_clock = _ec if _ec in TF_ORDER else "M15"
    shown_score = (decision_score if decision_score is not None
                   else score)
    eff_r = effective_r(entry=entry, broker_stop=broker_stop,
                        targets=targets, direction=direction)
    # Ladder-aware (2026-11-05): the page draws the same chart
    # targets as the PNGs (signal_model.chart_targets) — a
    # 20+-leg hot_scalp ladder must not tile the canvas either.
    _shown_t, _total_t = chart_targets(targets or [], entry=entry,
                                       direction=direction)
    drawn_targets = [t for _rank, t in _shown_t]
    zone_d = None
    if zone:
        zt = _price(_get(zone, "top"))
        zb = _price(_get(zone, "bottom"))
        if zt is not None and zb is not None and zt != zb \
                and (entry is None or (
                    entry / 2 <= min(zt, zb)
                    and max(zt, zb) <= entry * 2)):
            zone_d = {"top": max(zt, zb), "bottom": min(zt, zb),
                      "kind": _safe_text(
                          _get(zone, "kind"), 64)}
    if _overlay_unreadable:
        _geometry_unproven = True
    header_lines = []
    amd = _safe_text(_get(v, "amd_phase"), 128)
    if amd not in ("", "?"):
        header_lines.append(f"AMD phase: {amd}")
    qm = _get(v, "qm") if isinstance(_get(v, "qm"), dict) else {}
    qm_status = _safe_text(_get(qm, "status"), 128)
    if qm_status:
        header_lines.append(f"QM: {qm_status}")
    vol = _get(v, "volume") \
        if isinstance(_get(v, "volume"), dict) else {}
    vr = _num(_get(vol, "volume_ratio"))
    if vr is not None and 0 <= vr <= 1000:
        header_lines.append(f"Volume ratio: {vr:g}")
    if _verdict_dissent_flag or _lifecycle_dissent_flag:
        header_lines.append(
            "NOT TAKEN — the record itself dissents from "
            "the plan claim (refused, unfilled or "
            "contradicted beside it)")
    if _geometry_unproven:
        header_lines.append(
            "Geometry unproven — stop/target incoherent or "
            "missing; this plan is not a proven signal")
    if _total_t > len(drawn_targets):
        header_lines.append(
            f"Targets: {_total_t} planned legs — chart draws the "
            f"first {len(drawn_targets) - 1} + ladder top")
    if _restore is not None:
        _restore()
    payload = {
        "meta": {
            "instrument": instrument, "playbook": playbook,
            "direction": int(direction),
            "score": shown_score,
            "score_text": score_text(decision_score, fallback=score),
            "entry": entry, "stop": stop,
            "structural_stop": stop,
            "broker_stop": broker_stop,
            "effective_r": eff_r,
            "targets": drawn_targets,
            "target_ranks": [int(r) for r, _t in _shown_t],
            "targets_total": _total_t,
            "fill": fill_price,
            "alert_id": alert_id, "signal_time": signal_time,
            "verdict_lines": header_lines,
            "geometry_unproven": _geometry_unproven,
            "entry_clock": entry_clock,
        },
        "lifecycle": _lifecycle_payload(lifecycle),
        "zone": zone_d,
        "qm": _qm_payload(qm_pattern, entry),
        "nearby": [{"level": z["level"], "tier": z["tier"],
                    "side": (z["side"]
                             if z["side"] in ("support",
                                              "resistance")
                             and (entry is None
                                  or (z["side"] == "support"
                                      and z["level"] <= entry)
                                  or (z["side"] == "resistance"
                                      and z["level"] >= entry))
                             else "")}
                   for z in nearby_zones],
        "fib": {
            "levels": fib_levels,
            "ote": ote_band,
            "range": fib_range,
        },
        "tfs": {
            tf: {
                "bars": bars_by_tf[tf],
                "sessions": _session_spans(bars_by_tf[tf]),
                "role": panel_role(tf, playbook=playbook,
                                   entry_clock=entry_clock),
                "analysis": _analysis_for_tf(
                    tf, verdict=v, entry_clock=entry_clock, zone=zone,
                    fib_info=fib_info, fib_range=fib_range, entry=entry,
                    stop=stop, targets=drawn_targets,
                    direction=direction,
                    broker_stop=broker_stop, eff_r=eff_r,
                    lifecycle=lifecycle),
            }
            for tf in tfs
        },
    }
    buttons = "".join(
        f'<button class="tf" data-tf="{tf}">'
        f"{tf} · {panel_role(tf, playbook=playbook, entry_clock=entry_clock)}"
        f"</button>" for tf in tfs)
    data_json = _json_for_html(payload)
    from . import tv_page
    _page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Signal view</title>
<style>{_STUDY_CSS}</style></head><body data-theme="dark">
<header id="hero">
<div id="hero-top"><span id="brand">GOLDENSWING</span><span id="frozen">Frozen at signal time</span><button id="theme-btn">Light theme</button></div>
<h1 id="title">Signal view</h1>
<div id="meta"></div>
<div id="plan">
<div class="kpi"><span class="k">Entry</span><span class="v" id="k-entry">—</span></div>
<div class="kpi down"><span class="k">Stop</span><span class="v" id="k-stop">—</span><span class="s" id="k-stop-sub"></span></div>
<div class="kpi up"><span class="k">Target 1</span><span class="v" id="k-t1">—</span><span class="s" id="k-t1-sub"></span></div>
<div class="kpi"><span class="k">Score</span><span class="v" id="k-score">—</span></div>
<div class="kpi"><span class="k">Risk</span><span class="v" id="k-risk">—</span><span class="s">entry to stop</span></div>
</div>
</header>
<div id="tfs">{buttons}</div>
<div id="toggles"><label class="chip c-zone"><input type="checkbox" id="ov-zone" checked> Zone</label><label class="chip c-nearby"><input type="checkbox" id="ov-nearby" checked> Nearby levels</label><label class="chip c-fib"><input type="checkbox" id="ov-fib" checked> Fib + OTE</label><label class="chip c-prem"><input type="checkbox" id="ov-prem" checked> Premium/Discount</label><label class="chip c-sess"><input type="checkbox" id="ov-sess" checked> Sessions</label><label class="chip c-levels"><input type="checkbox" id="ov-levels" checked> Entry/SL/TP</label><label class="chip c-qm"><input type="checkbox" id="ov-qm" checked> QM pattern</label></div>
<div id="wrap"><div id="chart"></div></div>
<div id="readout">Hover a candle for its values. Scroll to zoom, drag to pan, double-click to reset.</div>
<h2>Analysis on this timeframe</h2><div id="analysis"></div>
<div id="foot">Frozen at signal time — the record of what the engine saw when it flagged this signal, not a live view. Rendered by TradingView Lightweight Charts™ (vendored — works offline).</div>
<script>{tv_page.lwc_js()}</script>
<script id="signal-data" type="application/json">{data_json}</script>
<script>{tv_page.CHART_BUILDER_JS}</script>
<script>{_STUDY_JS}</script>
</body></html>"""
    if _restore is not None:
        _restore()
    return _page


_STUDY_CSS = """
*{box-sizing:border-box}
body{background:var(--bg);color:var(--txt);margin:0;padding:14px;
 font-family:"Instrument Sans",system-ui,-apple-system,"Segoe UI",sans-serif}
body[data-theme="dark"]{--bg:#000;--txt:#e8e8e8;--panel:#0a0a0a;--line:#3a3a3a;
 --grid:#242424;--muted:#8c8c8c;--amber:#ffa028;--up:#1fd65f;--down:#ff4040;
 --btn:#111;--chip:#141414}
body[data-theme="light"]{--bg:#faf8f4;--txt:#1a1d23;--panel:#fff;--line:#d8d2c4;
 --grid:#e8e2d4;--muted:#6b6455;--amber:#b36a00;--up:#0a7d38;--down:#c81e1e;
 --btn:#f0ead9;--chip:#fff}
#hero{border:1px solid var(--line);background:var(--panel);padding:14px 16px 12px;margin-bottom:12px}
#hero-top{display:flex;align-items:center;gap:12px;margin-bottom:8px}
#brand{background:var(--amber);color:#000;font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;
 font-weight:700;font-size:13px;letter-spacing:.08em;padding:3px 8px}
#frozen{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
#theme-btn{margin-left:auto;background:var(--btn);color:var(--txt);border:1px solid var(--line);
 padding:7px 12px;font-size:13px;cursor:pointer;font-family:inherit}
h1{font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;font-size:26px;
 font-weight:700;text-transform:uppercase;color:var(--amber);margin:0 0 4px;line-height:1.15}
body[data-dir="long"] h1{color:var(--up)} body[data-dir="short"] h1{color:var(--down)}
#meta{color:var(--muted);font-size:13px;margin-bottom:12px}
#plan{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));
 border-top:1px solid var(--line)}
.kpi{padding:10px 12px 2px 0;border-right:1px solid var(--grid)}
.kpi:last-child{border-right:0}
.kpi .k{display:block;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.08em}
.kpi .v{display:block;font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;
 font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px}
.kpi .s{display:block;color:var(--muted);font-size:11px;margin-top:1px}
.kpi.up .v{color:var(--up)} .kpi.down .v{color:var(--down)}
h2{font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;font-size:13px;
 text-transform:uppercase;letter-spacing:.08em;margin:16px 0 6px;color:var(--amber)}
#tfs{display:flex;flex-wrap:wrap;gap:0;margin-bottom:10px}
button.tf{background:var(--btn);color:var(--muted);border:1px solid var(--line);
 padding:9px 16px;margin:0 -1px 0 0;font-size:14px;cursor:pointer;
 font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;font-weight:700}
button.tf.on{background:var(--amber);color:#000;border-color:var(--amber)}
#toggles{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
.chip{display:flex;align-items:center;gap:7px;min-height:40px;padding:0 13px;
 border:1px solid var(--line);background:var(--chip);font-size:13px;cursor:pointer;
 color:var(--muted);border-left:4px solid var(--line)}
.chip input{width:16px;height:16px;accent-color:var(--amber)}
.chip:has(input:checked){color:var(--txt)}
.chip.c-zone{border-left-color:#ffa028}.chip.c-nearby{border-left-color:#ef5350}
.chip.c-fib{border-left-color:#ab47bc}.chip.c-prem{border-left-color:#42a5f5}
.chip.c-sess{border-left-color:#8c8c8c}.chip.c-levels{border-left-color:#1fd65f}
.chip.c-qm{border-left-color:#26c6da}
#wrap{position:relative;background:var(--panel);border:1px solid var(--line)}
#chart{width:100%;height:520px}
#readout{font-family:"Roboto Mono","JetBrains Mono",ui-monospace,monospace;
 font-size:13px;color:var(--amber);min-height:18px;margin:8px 0}
#analysis{background:var(--panel);border:1px solid var(--line);padding:12px 16px;line-height:1.65}
#foot{color:var(--muted);font-size:12px;margin-top:10px}
@media(max-width:640px){h1{font-size:20px}.kpi .v{font-size:18px}#chart{height:420px}}
"""

#: The study driver: builds the shared-builder config from the
#: frozen payload. Overlay semantics mirror the retired canvas
#: page exactly (same toggles, same studies, same admission rule
#: for the price range) — only the renderer changed.
_STUDY_JS = r"""
(function(){
"use strict";
const D = JSON.parse(document.getElementById('signal-data').textContent);
const GOLD = () => document.body.dataset.theme === 'dark'
  ? '#f7b924' : '#8a6d00';
const SOLID = 0, DOTTED = 1, DASHED = 2, LARGE_DASHED = 3;
let tf = (D.meta.entry_clock && D.tfs[D.meta.entry_clock])
  ? D.meta.entry_clock
  : (D.tfs.H1 ? 'H1' : Object.keys(D.tfs)[0]);
let built = null;
function ov(id){ return document.getElementById(id).checked; }
function fmtR(x){
  let dec = 2;
  while (dec < 10 && Math.round(x * 10 ** dec) / 10 ** dec * 2 ===
      Math.trunc(Math.round(x * 10 ** dec) / 10 ** dec * 2) &&
      Math.round(x * 10 ** dec) / 10 ** dec !== x) dec += 2;
  return x.toFixed(dec); }
function fmt(x){
  if (x === null || x === undefined || !isFinite(x)) return '—';
  return x.toLocaleString('en-US',
    {minimumFractionDigits: 1, maximumFractionDigits: 1}); }
function epoch(iso){ return Math.floor(Date.parse(iso) / 1000); }

function tfData(t){
  const rows = D.tfs[t].bars;
  const bars = [], volume = [];
  const dark = document.body.dataset.theme === 'dark';
  rows.forEach(function(r){
    const time = epoch(r[0]);
    bars.push({time: time, open: r[1], high: r[2], low: r[3],
               close: r[4]});
    if (r[5] !== null && r[5] !== undefined){
      volume.push({time: time, value: r[5],
        color: (r[4] >= r[1] ? 'rgba(38,166,154,' : 'rgba(239,83,80,')
               + (dark ? '0.75)' : '0.55)')});
    }
  });
  return {bars: bars, volume: volume.length ? volume : null,
          rows: rows};
}

function yRange(bars){
  const n = bars.length;
  const win = bars.slice(Math.max(0, n - 120));
  let mn = Infinity, mx = -Infinity;
  win.forEach(function(b){
    mn = Math.min(mn, b.low); mx = Math.max(mx, b.high); });
  const span = Math.max(mx - mn, 1e-9);
  const cand = [D.meta.entry, D.meta.stop]
    .concat(D.meta.broker_stop === null ? [] : [D.meta.broker_stop])
    .concat(D.meta.targets)
    .concat(D.zone ? [D.zone.top, D.zone.bottom] : [])
    .concat(D.qm ? [D.qm.head, D.qm.neckline]
      .concat(D.qm.level === null ? [] : [D.qm.level]) : []);
  cand.forEach(function(v){
    if (v !== null && v !== undefined && isFinite(v) &&
        v >= mn - 1.6 * span && v <= mx + 1.6 * span){
      mn = Math.min(mn, v); mx = Math.max(mx, v); } });
  const pad = 0.07 * Math.max(mx - mn, 1e-9);
  return [mn - pad, mx + pad];
}

function tfCfg(t){
  const data = tfData(t);
  const lines = [], bands = [], timeBands = [];
  const L = function(price, color, title, width, style){
    lines.push({price: price, color: color, title: title,
                width: width || 2, style: style || 0}); };
  if (ov('ov-sess')){
    const rows = data.rows;
    (D.tfs[t].sessions || []).forEach(function(s){
      const a = Math.max(0, Math.min(s[0], rows.length - 1));
      const b = Math.max(0, Math.min(s[1], rows.length - 1));
      if (rows[a] && rows[b] && b >= a){
        timeBands.push({from: epoch(rows[a][0]),
                        to: epoch(rows[b][0]),
                        fill: 'rgba(247,185,36,0.07)'}); } });
  }
  if (ov('ov-prem') && D.fib.range){
    const rlo = D.fib.range[0], rhi = D.fib.range[1],
          eq = (rlo + rhi) / 2;
    bands.push({top: rhi, bottom: eq, from: null, to: null,
                fill: 'rgba(239,83,80,0.05)', stroke: null});
    bands.push({top: eq, bottom: rlo, from: null, to: null,
                fill: 'rgba(38,166,154,0.05)', stroke: null});
    L(eq, '#787b86', 'EQ ' + fmt(eq), 1, DASHED);
  }
  if (ov('ov-zone') && D.zone){
    bands.push({top: D.zone.top, bottom: D.zone.bottom,
                from: null, to: null,
                fill: 'rgba(247,185,36,0.25)', stroke: null});
    L(D.zone.top, GOLD(),
      (D.zone.kind ? D.zone.kind + ' ' : '') + 'ZONE ' +
      fmt(D.zone.bottom) + '–' + fmt(D.zone.top), 1, DASHED);
  }
  if (ov('ov-nearby')){
    D.nearby.forEach(function(z){
      const col = z.side === 'support' ? '#26a69a'
        : z.side === 'resistance' ? '#ef5350' : '#787b86';
      L(z.level, col,
        (z.tier ? z.tier + ' ' : '') + fmt(z.level),
        z.tier === 'MAJOR' ? 2 : 1,
        z.tier === 'MAJOR' ? SOLID : DASHED); });
  }
  if (ov('ov-fib')){
    D.fib.levels.forEach(function(l){
      L(l[1], '#8d6e00', l[0].toFixed(3), 1, DASHED); });
    if (D.fib.ote){
      bands.push({top: D.fib.ote[1], bottom: D.fib.ote[0],
                  from: null, to: null,
                  fill: 'rgba(141,110,0,0.12)', stroke: null}); }
  }
  if (ov('ov-qm') && D.qm){
    L(D.qm.head, '#8e24aa', 'QM HEAD ' + fmt(D.qm.head), 1, DOTTED);
    L(D.qm.neckline, '#8e24aa', 'QM NECKLINE ' + fmt(D.qm.neckline),
      1, DASHED);
    if (D.qm.level !== null){
      L(D.qm.level, '#8e24aa', 'QM LEVEL ' + fmt(D.qm.level), 1,
        LARGE_DASHED); }
  }
  if (ov('ov-levels')){
    if (D.meta.entry !== null){
      L(D.meta.entry, GOLD(), 'ENTRY ' + fmt(D.meta.entry), 2, SOLID); }
    if (D.meta.stop !== null){
      L(D.meta.stop, '#d32f2f',
        'STOP ' + fmt(D.meta.stop) + ' (structural)', 2, SOLID); }
    if (D.meta.broker_stop !== null){
      L(D.meta.broker_stop, '#ff7043',
        'BROKER SL ' + fmt(D.meta.broker_stop), 2, SOLID); }
    D.meta.targets.forEach(function(tgt, j){
      const rank = (D.meta.target_ranks || [])[j] || (j + 1);
      L(tgt, '#2e7d32', 'T' + rank + ' ' + fmt(tgt) + ' (planned)',
        1, DASHED); });
    if (D.meta.fill !== null){
      L(D.meta.fill, '#7e57c2', 'FILL ' + fmt(D.meta.fill), 2,
        DASHED); }
  }
  return {bars: data.bars, volume: data.volume, lines: lines,
          lineSeries: [], bands: bands, timeBands: timeBands,
          markers: [], edgeTags: [], priceRange: yRange(data.bars)};
}

function defaultRange(){
  const n = D.tfs[tf].bars.length;
  return {from: Math.max(0, n - 120), to: n + 2};
}

function rebuild(keepRange){
  const el = document.getElementById('chart');
  let prev = null;
  if (built){
    try { prev = built.chart.timeScale().getVisibleLogicalRange(); }
    catch (e) { prev = null; }
    built.chart.remove();
    built = null;
  }
  built = window.GsChart.build(el, tfCfg(tf), {
    interactive: true, autoSize: true, fontSize: 13,
    dark: document.body.dataset.theme === 'dark'});
  const ts = built.chart.timeScale();
  ts.setVisibleLogicalRange(
    keepRange && prev ? prev : defaultRange());
  built.chart.subscribeCrosshairMove(function(param){
    const ro = document.getElementById('readout');
    if (!param || !param.time || !built){
      ro.textContent = 'Hover a candle for its values. Scroll to ' +
        'zoom, drag to pan, double-click to reset.';
      return; }
    const bar = param.seriesData.get(built.candle);
    if (!bar){ return; }
    const iso = new Date(param.time * 1000).toISOString();
    ro.textContent = iso.slice(0, 16).replace('T', ' ') +
      '  O ' + fmt(bar.open) + '  H ' + fmt(bar.high) +
      '  L ' + fmt(bar.low) + '  C ' + fmt(bar.close);
  });
}

function showTF(t){
  tf = t;
  document.querySelectorAll('button.tf').forEach(function(b){
    b.classList.toggle('on', b.dataset.tf === t); });
  const an = document.getElementById('analysis');
  an.innerHTML = '';
  D.tfs[t].analysis.forEach(function(l){
    const d = document.createElement('div');
    d.textContent = l; an.appendChild(d); });
  rebuild(false);
}

function setTheme(name){
  document.body.dataset.theme = name;
  document.getElementById('theme-btn').textContent =
    name === 'dark' ? 'Light theme' : 'Dark theme';
  rebuild(true);
}

document.querySelectorAll('button.tf').forEach(function(b){
  b.addEventListener('click', function(){ showTF(b.dataset.tf); });
});
['ov-zone', 'ov-nearby', 'ov-fib', 'ov-prem', 'ov-sess', 'ov-levels',
 'ov-qm'].forEach(function(id){
  document.getElementById(id).addEventListener('change',
    function(){ rebuild(true); });
});
document.getElementById('theme-btn').addEventListener('click',
  function(){
    setTheme(document.body.dataset.theme === 'dark'
      ? 'light' : 'dark'); });
document.getElementById('chart').addEventListener('dblclick',
  function(){
    if (built){
      built.chart.timeScale().setVisibleLogicalRange(
        defaultRange()); } });

(function(){
  const m = D.meta;
  const arrow = m.direction === 1 ? '▲ LONG'
    : m.direction === -1 ? '▼ SHORT' : 'FLAT';
  document.getElementById('title').textContent =
    m.instrument + ' · Signal view · ' + m.playbook + ' · ' + arrow;
  document.body.dataset.dir =
    m.direction === 1 ? 'long' : m.direction === -1 ? 'short' : 'flat';
  document.getElementById('k-entry').textContent = fmt(m.entry);
  document.getElementById('k-stop').textContent =
    fmt(m.broker_stop === null ? m.structural_stop : m.broker_stop);
  document.getElementById('k-stop-sub').textContent =
    m.broker_stop === null
      ? 'structural · broker SL pending at placement'
      : 'broker SL · structural ' + fmt(m.structural_stop);
  document.getElementById('k-t1').textContent =
    m.targets.length ? fmt(m.targets[0]) : '—';
  document.getElementById('k-t1-sub').textContent =
    m.effective_r === null ? '' : fmtR(m.effective_r) + 'R effective';
  document.getElementById('k-score').textContent =
    m.score === null ? 'unavailable' : m.score;
  document.getElementById('k-risk').textContent =
    (m.entry === null || m.structural_stop === null)
      ? '—' : fmt(Math.abs(m.entry - m.structural_stop));
  document.getElementById('meta').textContent =
    m.score_text + ' · Entry ' + fmt(m.entry) +
    ' · Structural stop ' + fmt(m.structural_stop) +
    (m.broker_stop === null
      ? ' · Broker SL pending at placement'
      : ' · Broker SL ' + fmt(m.broker_stop) +
        (m.effective_r === null
          ? '' : ' (effective R ' + fmtR(m.effective_r) + ')')) +
    (m.targets.length
      ? ' · Targets ' + m.targets.map(fmt).join(', ') : '') +
    (m.alert_id ? ' · ' + m.alert_id : '') +
    (m.verdict_lines.length
      ? ' · ' + m.verdict_lines.join(' · ') : '');
  showTF(tf);
})();
})();
"""


# --- Vocab freeze (web12b): callback rebinding/clearing
# module vocabularies/regexes/helpers mid-render cannot
# forge a clean plan or fill.
def _make_vocab_restore():
    _names = (
        "_PHRASES14", "_CAESAR14", "_ENTITY14", "_MORSE14", "_AUTHORITY14", "_RELAY14", "_SECRET_KEYS14", "_ASSIGN14_RE", "_SECRET14_RE", "_SECRET_WORDS14", "_CAESAR_SECRET14", "_Decimal14", "_Fraction14", "_num14", "_canon_raw14", "_decoded14", "_dissent14", "_secret14", "_cha17_bad", "_cha18_bad", "_object_record14", "_json_for_html", "_fmt", "_lc_events", "_lc_unreadable", "_epoch_or_none", "_ticket_or_none", "_sorted_events", "_snapshot_partials", "_lc_window", "_analysis_for_tf", "_qm_payload", "_session_spans", "_hhmm", "_bars_for_json", "_price_list", "_pair", "_get", "_plain_seq", "_is_np_bool", 
        "_CONFUSE13", "_CONFUSE13_ALT", "_SQUASH13",
        "_SQUASH_PREFIX13", "_REFUSAL13",
              "_DISSENT_BY_FIRST13",
        "_ENCODED_REFUSAL13", "_ASSIGN13_RE",
        "_SECRET13_RE", "_fold13", "_words13",
        "_phrase13", "_assignment13", "_encoded13",
        "_dissent_text13", "_secret13", "_num13",
        "_authority_soft13", "_record_fingerprint",
        "TF_ORDER", "_SECRET_TEXT", "_DRESSED_FORGED",
        "_DRESSED_SHAPE", "_DRESSED_HOMOGLYPHS", "_MORSE",
        "_ROUND10_CLAIM", "_ROUND10_PHRASES",
        "_DISSENT_PHRASES", "_NEGATORS", "_SECRET_PLAIN",
        "_SECRET_COMPOUNDS", "_CLAIM_PAIRS", "_SECRET_PARTS",
        "_PINNED_IDENTS", "_AFFIX_TOKENS", "_TWIN_CANON",
        "_REFUSAL_WORDS", "_safe_text", "_dressed_forged",
        "_round10_forged", "_dressed_decoded",
        "_dressed_fold", "_num", "_price", "_direction",
        "_text", "_verdict_dissent", "_lifecycle_payload",
        "_lifecycle_lines", "_lifecycle_dissent",
        "_snapshot_lifecycle",
        "_phrase_dissent", "_plain_secret",
        "_honest_ident_token", "_mask_honest_idents",
        "_canon_key", "_twin_dissent", "_scan_dissent",
        "_fmt", "sessions", "clean_bar_rows",
        "dumps_for_html", "chart_targets", "effective_r",
        "_forged15_base", "_pass15_entry",
        "container15_dissent", "dissent15_text",
        "forged15_twin_dissent",
        "panel_role", "score_text", "score_value",
        "_re", "_base64", "math", "unicodedata", "_time",
        "pairwise")
    _frozen = {}
    for _name in _names:
        _value = globals()[_name]
        _frozen[_name] = dict(_value) if isinstance(
            _value, dict) else _value
    _cap = globals()["_BARS_CAP"]
    # Callback tamper (charts15c): builtins/sys.modules
    # rebinding is repaired too.
    import builtins as _builtins15
    import sys as _sys15
    _builtins15_snap = dict(vars(_builtins15))
    _modules15_snap = {
        k: v for k, v in _sys15.modules.items()
        if k.startswith("goldenswing") or k in (
            "builtins", "sys", "re", "json", "math",
            "time", "unicodedata", "collections",
            "base64", "datetime")}

    _funcs13 = {}
    for _name in _names + ('build_signal_view_html',):
        _value = globals().get(_name)
        if callable(_value) and hasattr(
                _value, "__code__"):
            _funcs13[_name] = (
                _value, _value.__code__,
                _value.__defaults__,
                _value.__kwdefaults__)
    _classes13 = {}
    for _name in ("_TradeDedup",):
        _cls = globals().get(_name)
        if isinstance(_cls, type):
            _classes13[_name] = (
                _cls, dict(vars(_cls)))
    _orig13 = tuple(globals().get(_n) for _n in _names)
    _dicts13 = tuple(
        (_n, _frozen[_n],
         tuple(list(_frozen[_n].items())[::max(
             1, len(_frozen[_n]) // 3)][:3]))
        for _n in _names
        if isinstance(_frozen[_n], dict))
    _func_objs13 = tuple(
        _v[0] for _v in _funcs13.values())
    _func_codes13 = tuple(
        _v[1] for _v in _funcs13.values())

    from operator import attrgetter as _ag
    def _fast13(_g, _full=True):
        return (
            tuple(map(_g.get, _names)) == _orig13
            and all(
                _g.get(_n) == _v if _full else (
                    isinstance(_g.get(_n), dict)
                    and len(_g[_n]) == len(_v)
                    and all(_g[_n].get(_k) == _val
                            for _k, _val in _sent))
                for _n, _v, _sent in _dicts13)
            and tuple(map(_ag("__code__"),
                          _func_objs13)) == _func_codes13
            and tuple(map(_ag("__defaults__"),
                          _func_objs13)) == _func_defs13
            and tuple(map(_ag("__kwdefaults__"),
                          _func_objs13)) == _func_kws13)
    def _restore(_full=True):
        nonlocal _orig13
        _g = globals()
        if _g.get("_restore_vocab") is _restore \
                and _fast13(_g, _full) and all(
                    vars(_builtins15).get(k) is v
                    for k, v in _builtins15_snap.items()) \
                and all(
                    _sys15.modules.get(k) is v
                    for k, v in _modules15_snap.items()) \
                and isinstance(
                    _g.get("_BARS_CAP"), (int, float)) \
                and not isinstance(_g.get("_BARS_CAP"), bool) \
                and _g.get("_BARS_CAP") <= _cap:
            return
        # Callback rebinding (web13b): defaults/code/
        # class methods and the restore binding itself
        # are restored, not only vocabularies.
        _g["_restore_vocab"] = _restore
        for _name, (_func, _code, _defs, _kw) in \
                _funcs13.items():
            if _g.get(_name) is not _func:
                _g[_name] = _func
            if _func.__code__ is not _code:
                _func.__code__ = _code
            _want_defs = _defaults13.get(_name, _defs)
            if _func.__defaults__ != _want_defs:
                _func.__defaults__ = _want_defs
            _want_kw = _kwdefaults13.get(_name, _kw)
            if _func.__kwdefaults__ != _want_kw:
                _func.__kwdefaults__ = _want_kw
        for _name, (_cls, _attrs) in \
                _classes13.items():
            if _g.get(_name) is not _cls:
                _g[_name] = _cls
            for _attr, _value in _attrs.items():
                if vars(_cls).get(_attr) is not _value:
                    setattr(_cls, _attr, _value)
        for _name, _value in _frozen.items():
            _g[_name] = dict(_value) if isinstance(
                _value, dict) else _value
        for _name, _value in _builtins15_snap.items():
            if vars(_builtins15).get(_name) is not _value:
                vars(_builtins15)[_name] = _value
        for _name, _value in _modules15_snap.items():
            if _sys15.modules.get(_name) is not _value:
                _sys15.modules[_name] = _value
        _cur = _g.get("_BARS_CAP")
        if not isinstance(_cur, (int, float)) or \
                isinstance(_cur, bool) or _cur > _cap:
            _g["_BARS_CAP"] = _cap
        _orig13 = tuple(map(_g.get, _names))

    _defaults13 = {"_safe_text": (256, _restore), "_phrase_dissent": (_restore, ()), "_verdict_dissent": (0, _restore), "_lifecycle_payload": (_restore,), "_lifecycle_lines": (_restore,), "_lifecycle_dissent": (_restore,)}
    _kwdefaults13 = {"build_signal_view_html": {**(build_signal_view_html.__kwdefaults__ or {}), "_restore": _restore}}

    _func_defs13 = tuple(
        _defaults13.get(_n, _v[2])
        for _n, _v in _funcs13.items())
    _func_kws13 = tuple(
        _kwdefaults13.get(_n, _v[3])
        for _n, _v in _funcs13.items())
    return _restore


_restore_vocab = _make_vocab_restore()
_safe_text.__defaults__ = (256, _restore_vocab)
_phrase_dissent.__defaults__ = (_restore_vocab, ())
_verdict_dissent.__defaults__ = (0, _restore_vocab)
_lifecycle_payload.__defaults__ = (_restore_vocab,)
_lifecycle_lines.__defaults__ = (_restore_vocab,)
_lifecycle_dissent.__defaults__ = (_restore_vocab,)
build_signal_view_html.__kwdefaults__ = {
    **(build_signal_view_html.__kwdefaults__ or {}),
    "_restore": _restore_vocab}
