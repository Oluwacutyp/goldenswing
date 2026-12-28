"""Paul-shaped reader chart page (Paul reader, slice 3.11).

The reader's chart output is a LIVING interactive page, not a
picture: JavaScript/TypeScript, canvas-based (TradingView
Lightweight Charts v5, vendored offline), bars + fib + trendlines
+ levels + volume + RSI, zoom/pan/live.  Static Python
matplotlib PNGs are out — Python is not cut out for the
masterpiece dynamic charts, and the chart is the reader's
evidence, not a verdict dump.

Two functions:
- ``build_reader_chart_model`` — the JSON model from the
  reader's per-TF ChartReads + the stack frames + the
  candidate's geometry.  RSI values are computed here in
  Python (``features/divergence.rsi_wilder`` — data, not
  rendering); rendering is JS.
- ``build_reader_chart_page`` — a self-contained HTML page
  (vendored LWC + compiled ``reader_chart.js`` + JSON model,
  inlined — no network) written next to the journal at
  ``data/mt5_charts/<alert_id>-reader.html``.  The alert text
  names it.

The compiled ``reader_chart.js`` is checked in beside
``reader_chart.ts`` (the source of truth); see
``README-reader.md`` for the compile command.
"""
from __future__ import annotations

import html
import math
import numbers
import os
import re
import time
import unicodedata
from pathlib import Path

from ..features.divergence import rsi_wilder
from .safe_json import (
    clean_bar_dicts,
    dumps_for_html,
    evidence_revoked,
    exact_number,
    redact_secret_text,
)
from .tv_page import (
    _claim_symbol,
    _redact_compound,
    _scale_ok,
    _scrub_claims,
    _spacing_ok,
)

_ASSETS = Path(__file__).resolve().parent / "assets"
_LWC_BUNDLE = _ASSETS / "lightweight-charts.standalone.production.js"
_READER_JS = Path(__file__).resolve().parent / "reader_chart.js"

#: Bars on the chart (the recent history a trader reads).
MAX_BARS = 200
#: RSI period (Paul's chart: RSI below, 14).
RSI_PERIOD = 14

#: Level colours: zone edges gold, entry teal, stop red, target green.
_LEVEL_COLORS = {
    "zone_top": "#f0b90b", "zone_bottom": "#f0b90b",
    "entry": "#26a69a", "stop": "#ef5350", "target": "#089981",
}
_TRENDLINE_COLORS = {"support": "#26a69a", "resistance": "#ef5350"}


#: Plausible price ceiling: 1e308 "prices" stretched the axis
#: to nothing; string/bool/huge-int prices are absent.
_PRICE_CAP = 1e7
_MAX_TARGETS = 20



# Plain-phrase secrets / dissent / honest vocab (web12c):
# "seed phrase: <v>", "iban <v>", "one time code <v>" rode
# page text verbatim; pin_bar / token_count were redacted
# as secrets (overreach).  Phrase dissent beside an agree
# verdict is withdrawn; negations stand.
_SECRET_PHRASE12 = None  # built below with re
_HONEST12 = None
_PHRASE12 = None


# Round13 dressed dissent / secret shapes (web13c):
# confusable/invisible/VS/tag/bidi/ZWSP/encoded (b64/b32/
# hex/atbash/url-entity/leet/concatenated/spaced) dissent
# beside an exact claim was dropped and the claim served;
# phone/email/session/ssh/authenticator/backup/2fa/Digest
# secrets rode errors/pages verbatim.  One spelling for
# judging, negations stand, honest vocab survives.
import re as _re13

from ._seam16 import scrub16 as _seam16_scrub

_CONF13 = {
    "\u0561": "a", "\u0562": "b", "\u0564": "d",
    "\u0565": "e", "\u0567": "e", "\u056b": "i",
    "\u056d": "x", "\u056f": "k", "\u0570": "h",
    "\u0571": "d", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u0578": "n", "\u057a": "p",
    "\u057c": "r", "\u057d": "u", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u",
    "\u0583": "p", "\u0585": "o", "\u0586": "f",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13ac": "e", "\u13b3": "w", "\u13bb": "h",
    "\u13be": "o", "\u13c1": "k", "\u13cd": "s",
    "\u13d2": "r", "\u13d3": "t", "\u13d4": "o",
    "\u13da": "s", "\u13de": "l", "\u13df": "c",
    "\u13e2": "v", "\u13f4": "b",
    "\u1401": "a", "\u1407": "e", "\u141f": "i",
    "\u142f": "k", "\u146f": "t", "\u1470": "o",
    "\u0251": "a", "\u0254": "o", "\u0259": "e",
    "\u025b": "e", "\u0261": "g", "\u026a": "i",
    "\u026b": "l", "\u0274": "n", "\u0275": "o",
    "\u0280": "r", "\u0282": "s", "\u0288": "t",
    "\u028a": "u", "\u028b": "v", "\u028c": "v",
    "\u028d": "w", "\u028e": "y", "\u0290": "z",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c8d": "i", "\u2c8f": "k", "\u2c91": "m",
    "\u2c93": "n", "\u2c95": "o", "\u2c97": "p",
    "\u2c99": "r", "\u2ca4": "s", "\u2ca6": "t",
    "\u2cbb": "w", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u00f8": "o",
    "\u0111": "d", "\u0142": "l", "\u0127": "h",
    "\u0167": "t", "\u014b": "n", "\u0192": "f",
    "\u00df": "s", "\u0430": "a", "\u0435": "e",
    "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h",
    "\u043a": "k", "\u043c": "m", "\u043d": "h",
    "\u0442": "t", "\u0432": "b", "\u0433": "r",
    "\u0437": "s", "\u043b": "l", "\u043f": "n",
    "\u044d": "e", "\u03b1": "a", "\u03b5": "e",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03b2": "b", "\u03b3": "y",
    "\u03b4": "d", "\u03b7": "n", "\u03bb": "l",
    "\u03bc": "u", "\u03c0": "n", "\u03c3": "o",
    "\u03c2": "c", "\u03c6": "o", "\u03c9": "w",
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0c": "l", "\u1d0d": "m", "\u1d0f": "o",
    "\u1d18": "p", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u1d22": "z",
    "\ua730": "f", "\ua731": "s", "\u1d3a": "n",
    "\u1d3c": "o", "\u1d3e": "p", "\u1d3f": "r",
    "\u1d50": "m", "\u1d58": "u", "\u1d65": "v",
    "\u02b0": "h", "\u02b2": "j", "\u02b3": "r",
    "\u02b7": "w", "\u02e1": "l", "\u02e2": "s",
    "\u02e3": "x",
}
_CONF13.update({
    k.upper(): v for k, v in list(_CONF13.items())
    if len(k.upper()) == 1 and k.upper() != k})
_DISSENT13_RE = _re13.compile(
    r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
    r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
    r"nasdaq|eurusd|gbpusd|usdjpy)\b"
    r"|\b(?:bar|candle)\s+(?:still\s+)?forming\b"
    r"|\bstill\s+forming\b"
    r"|\bfeed\s+(?:is\s+)?disconnected\b"
    r"|\bconnection\s+lost\b|\bfeed\s+(?:is\s+)?down\b"
    r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
    r"|\bwrong\s+(?:symbol|instrument|series)\b"
    r"|\bforeign\s+series\b"
    r"|\bdata\s+is\s+stale\b|\bstale\s+data\b"
    r"|\bcomplete\s*=\s*false\b"
    r"|\btradeable\s*=\s*false\b"
    r"|\border\s+(?:was\s+)?not\s+filled\b"
    r"|\bnot\s+filled\b|\bno\s+fill\b"
    r"|\bbroker\s+rejected\b"
    r"|\border\s+(?:rejected|cancelled|canceled)\b"
    r"|\b(?:setup|trade|idea)\s+(?:is\s+)?dead\b"
    r"|\bdo\s+not\s+(?:take|enter)\b"
    r"|\btarget\s+already\s+reached\b"
    r"|\bentry\s+(?:was\s+)?missed\b"
    r"|\bnot\s+taken\b|\bnever\s+(?:opened|placed)\b)")
_DISSENT13_WHOLE = frozenset({
    "disconnected", "offline", "stale", "forming",
    "do not use", "not gold", "connection lost",
    "halted", "foreign"})
_DISSENT13_SQUASH = (
    "feeddisconnected", "connectionlost", "feeddown",
    "barstillforming", "candlestillforming",
    "stillforming", "dataisstale", "staledata",
    "wrongsymbol", "wronginstrument", "wrongseries",
    "foreignseries", "donotuse", "notgold",
    "isbitcoin", "isethereum", "issilver",
    "ordernotfilled", "brokerrejected", "donottake",
    "donotenter", "entrymissed", "missedentry",
    "nottaken", "setupdead", "tradedead")
_NEG13_RE = _re13.compile(
    r"(?i)\b(?:not|never|no\s+longer)\s+"
    r"(?:stale|disconnected|forming|offline|halted|"
    r"bitcoin|btc|ethereum|eth|silver|oil|foreign)\b"
    r"|\bgold\s*,?\s+not\s+(?:bitcoin|btc)\b")
_NEG13_SQUASH = (
    "feednotdisconnected", "notdisconnected",
    "barnotforming", "notforming", "notstale",
    "goldnotbitcoin", "notbitcoin", "notforeign",
    "notoffline", "nothalted")
_DUPKEY13_RE = _re13.compile(
    r'"(symbol|instrument|verdict|code|authority|close|'
    r'bid|ask|state|measured|complete|tradeable)"\s*:')


def _fold13(text):
    import html as _html13
    import unicodedata as _ud13
    text = "".join(
        chr(ord(c) - 0xE0000)
        if "\U000e0020" <= c <= "\U000e007e" else c
        for c in text)
    text = "".join(
        c for c in text
        if _ud13.category(c) not in ("Cf", "Mn", "Me")
        and not 0xFE00 <= ord(c) <= 0xFE0F
        and not 0xE0100 <= ord(c) <= 0xE01EF)
    for _ in range(3):
        decoded = _html13.unescape(text)
        decoded = _re13.sub(
            r"\\(?:u([0-9A-Fa-f]{4})|x([0-9A-Fa-f]{2}))",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            decoded)
        decoded = _re13.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127 else m.group(0),
            decoded)
        if decoded == text:
            break
        text = decoded
    text = _ud13.normalize("NFKD", text)
    text = "".join(c for c in text if not _ud13.combining(c))
    return "".join(_CONF13.get(c, c) for c in text)


def _decoded13(token):
    import base64 as _b64
    import quopri as _qp
    out = []
    body = token.strip().rstrip("=")
    if len(body) >= 8 and _re13.fullmatch(
            r"[0-9a-fA-F]+", body) and len(body) % 2 == 0:
        try:
            out.append(bytes.fromhex(body).decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    if "=" in token and _re13.fullmatch(
            r"(?:[A-Za-z0-9_ -]|=[0-9A-Fa-f]{2})+", token):
        try:
            out.append(_qp.decodestring(
                token.encode()).decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    if len(body) >= 8 and _re13.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = _b64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
            if _b64.b64encode(raw).decode().rstrip("=") == body:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not base64
            pass
    if len(body) >= 8 and _re13.fullmatch(r"[A-Z2-7]+", body):
        try:
            raw = _b64.b32decode(
                body + "=" * (-len(body) % 8))
            if _b64.b32encode(raw).decode().rstrip("=") == body:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not base32
            pass
    return [v for v in out
            if v.isprintable() and any(c.isalpha() for c in v)]


def _variants13(text):
    import codecs as _codecs13
    folded = _fold13(text)
    variants = {folded}
    variants.add(_codecs13.encode(folded, "rot_13"))
    variants.add("".join(
        chr(122 - (ord(c) - 97)) if "a" <= c <= "z"
        else chr(90 - (ord(c) - 65)) if "A" <= c <= "Z"
        else c for c in folded))
    variants.add(folded[::-1])
    for one in ("i", "l"):
        variants.add(folded.translate(str.maketrans(
            {"0": "o", "1": one, "3": "e", "4": "a",
             "5": "s", "7": "t", "@": "a", "$": "s"})))
    # Encoded dress: whole-string and per-token decodings
    # (a b64 phrase, a hex note, a b32 status).
    tokens = [folded, _re13.sub(r"\s+", "", folded)]
    tokens += _re13.findall(r"[A-Za-z0-9+/=_%-]{8,}", folded)
    for token in tokens[:40]:
        for decoded in _decoded13(token):
            variants.add(_fold13(decoded))
    return variants


def _dressed_dissent13(value) -> bool:
    """Dissent in any dress (web13c) beside an exact
    claim.  Negations stand in every dress too."""
    if not isinstance(value, str):
        return False
    plain = str.__str__(value)[:8192]
    keys = _DUPKEY13_RE.findall(plain.casefold())
    if len(keys) != len(set(keys)):
        return True
    for variant in _variants13(plain):
        norm = " ".join(_re13.sub(
            r"[^a-z0-9]+", " ",
            _NEG13_RE.sub("current", variant).casefold()
        ).split())
        if norm in _DISSENT13_WHOLE:
            return True
        if _DISSENT13_RE.search(norm):
            return True
        squash = norm.replace(" ", "")
        for neg in _NEG13_SQUASH:
            squash = squash.replace(neg, "")
        if any(phrase in squash
               for phrase in _DISSENT13_SQUASH):
            return True
    return False


_SECRET13_RE = _re13.compile(
    r"(?i)\b((?:ssh[ _-]?(?:key|rsa|ed25519|dss|ecdsa)?|"
    r"private[ _-]?ssh(?:[ _-]?key)?|authenticator|"
    r"backup|2fa|two[ _-]?factor|mfa|phone|mobile|"
    r"whatsapp|telephone|cellphone|session|"
    r"recovery[ _-]?code|digest|response|nonce|"
    r"token[ _-]?bearer|bearer[ _-]?token)"
    r"(?:[ _-]?(?:code|key|number|id|token))?)"
    r"(\s*(?::=|=>|[:=~#@/])\s*"
    r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
    r'(?!(?:rally|level|into|range|count|total|of|the|'
    r'a|an|required|enabled|disabled|app|setup|missing|'
    r'invalid|expired|changed|reset|policy|strict|'
    r'open|close|high|low|volume|vwap|levels?|stats|'
    r'bars|ticks|spread|mid|bid|ask|price|change|pnl|'
    r'profit|trades|opening|breakout|drive|asia|'
    r'failure|reversal|codes?|keys?|tokens?|cookie|phrase|words)\b)'
    r'("[^"]*"|' + "'[^']*'" + r'|\S+)')
_EMAIL13_RE = _re13.compile(
    r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE13_RE = _re13.compile(
    r"\+\d[\d\s().-]{7,}\d|\(\d{3}\)\s*\d{3}[- ]\d{4}")
_DIGEST13_RE = _re13.compile(
    r"(?i)\b(?:authorization\s*[:=]\s*)?digest\b.*")
_HEADERS13_RE = _re13.compile(
    r"(?i)\bheaders?\s*[:=].*"
    r"|\bheaders?\s*[:=]?\s*authorization\b.*")


def _scrub13(clean: str) -> str:
    """Phone/email/session/ssh/authenticator/backup/2fa/
    Digest secret shapes (web13c) never ride a page or
    error verbatim.  Honest session_*/margin_*/currency_*
    telemetry is protected by the caller / lookahead."""
    clean = _scrub14(clean)
    clean = _DIGEST13_RE.sub("Digest [redacted]", clean)
    clean = _HEADERS13_RE.sub("headers [redacted]", clean)
    clean = _EMAIL13_RE.sub("[redacted]", clean)

    def _phone(m):
        digits = _re13.sub(r"\D", "", m.group(0))
        return "[redacted]" if len(digits) >= 9 else m.group(0)

    clean = _PHONE13_RE.sub(_phone, clean)
    clean = _SECRET13_RE.sub(r"\1\2[redacted]", clean)
    return _scrub14(clean)


def _exact13(value):
    """Exact Decimal/Fraction price or None (web13c): a
    hair past a scale/price bound (30000.0000000001,
    4300+1e-12) rounded onto the bound in float and drew;
    honest Decimal/Fraction prices serve.  More than
    eight decimal places is not a wire print."""
    from decimal import Decimal as _Dec13
    from fractions import Fraction as _Frac13
    if isinstance(value, bool):
        return None
    if isinstance(value, _Dec13):
        try:
            if not value.is_finite():
                return None
            _sign, digits, exp = _Dec13.as_tuple(value)
            if exp < -8 and any(digits[exp + 8:]):
                return None
            v = _Dec13.__float__(value)
        except Exception:  # noqa: BLE001 - junk decimal
            return None
        if v == 0.0 and value != 0:
            return None
        import math as _math13
        return v if _math13.isfinite(v) \
            and abs(v) < 1e15 else None
    if isinstance(value, _Frac13):
        try:
            num = _Frac13.numerator.__get__(value)
            den = _Frac13.denominator.__get__(value)
            # Hair denominator: only an exact short
            # decimal (denominator dividing 1e8 after
            # reduction) is a wire print.
            if den > 10 ** 8 and num % den \
                    and (10 ** 8 * num) % den:
                return None
            v = float(num) / float(den)
        except Exception:  # noqa: BLE001 - junk fraction
            return None
        if v == 0.0 and num:
            return None
        import math as _math13
        return v if _math13.isfinite(v) \
            and abs(v) < 1e15 else None
    return None

# Round14 dressed dissent / authority / secret shapes
# (web14c): morse/binary/base85/rot47/caesar/punycode/
# UTF-7/entity-escape/base32hex/braille/NATO dissent,
# synonym dissent, synonym authority minting clearance/
# TAKE/mirror/MEASURED, duplicate-key JSON/CSV two truths
# and pin/wallet/auth/secret-key/jwt + encoded-assignment
# secrets rode beside exact claims past web13c.  One
# spelling for judging, negations stand in every dress,
# honest vocab (session_*/pin_bar/token_count/fencing_
# token/margin_*/currency_*/stop_loss/<redacted>, frozen
# range, mirror level, take-profit) survives.
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9"}
_BRAILLE14 = {
    "\u2801": "a", "\u2803": "b", "\u2809": "c",
    "\u2819": "d", "\u2811": "e", "\u280b": "f",
    "\u281b": "g", "\u2813": "h", "\u280a": "i",
    "\u281a": "j", "\u2805": "k", "\u2807": "l",
    "\u280d": "m", "\u281d": "n", "\u2815": "o",
    "\u280f": "p", "\u281f": "q", "\u2817": "r",
    "\u280e": "s", "\u281e": "t", "\u2825": "u",
    "\u2827": "v", "\u283a": "w", "\u282d": "x",
    "\u283d": "y", "\u2835": "z", "\u2800": " "}
_NATO14 = {
    "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f",
    "golf": "g", "hotel": "h", "india": "i",
    "juliet": "j", "juliett": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q",
    "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whiskey": "w",
    "xray": "x", "yankee": "y", "zulu": "z"}
_SYN14_RE = _re13.compile(
    r"(?i)(?:\b(?:link|connection|stream)\s+"
    r"(?:is\s+)?(?:severed|dropped|down|dead|lost)\b"
    r"|\b(?:quotes?|prices?|feed|data|chart|stream)\s+"
    r"(?:is\s+|are\s+)?(?:frozen|halted|dead|delayed)\b"
    r"|\bdelayed\s+(?:feed|quotes?|prices?|data)\b"
    r"|\bdata\s+(?:is\s+)?delayed\b"
    r"|\b(?:market|exchange)\s+(?:is\s+)?(?:shut|closed)\b"
    r"|\bstand\s+aside\b|\bno\s+trade\b"
    r"|\bavoid\s+(?:this\s+)?(?:setup|trade|entry)\b"
    r"|\b(?:signal|setup|idea|thesis|entry)\s+"
    r"(?:is\s+)?(?:cancelled|canceled|expired|invalid|"
    r"invalidated|gone)\b"
    r"|\binvalidated\s+(?:setup|signal|thesis)\b"
    r"|\btarget\s+hit\s+already\b"
    r"|\bstop\s+already\s+hit\b|\balready\s+entered\b"
    r"|\bposition\s+already\s+open\b|\bno\s+entry\b"
    r"|\bwrong\s+(?:market|pair|timeframe|series)\b"
    r"|\bforeign\s+(?:instrument|pair|market|series)\b"
    r"|\b(?:bar|candle)\s+incomplete\b"
    r"|\bincomplete\s+(?:bar|candle)\b"
    r"|\bforming\s+(?:bar|candle)\b"
    r"|\bdo\s+not\s+trade\b|\bdon'?t\s+trade\b"
    r"|\b(?:symbol|instrument)\s+mismatch\b"
    r"|\bnot\s+(?:tradeable|tradable|connected|"
    r"authorized|measured)\b"
    r"|\bun(?:tradeable|tradable|authorized|measured)\b"
    r"|\bunauthorized\s+(?:signal|trade|entry)\b"
    r"|\bunverified\s+signal\b|\bno\s+evidence\b"
    r"|\bevidence\s+missing\b"
    r"|\b(?:clearance|authority|permission)\s+"
    r"(?:is\s+)?revoked\b"
    r"|\bmirror\s+only\b|\bdo\s+not\s+mirror\b"
    r"|\bnot\s+for\s+mirror\b"
    r"|\b(?:broker|terminal)\s+(?:offline|disconnected)\b"
    r"|\bskip\s+(?:this\s+)?(?:trade|setup|entry)\b"
    r"|\bpass\s+on\s+(?:this\s+)?(?:trade|setup|entry)\b"
    r"|\bnot\s+a\s+setup\b|\balready\s+filled\b"
    r"|\bduplicate\s+signal\b|\bsignal\s+invalid\b"
    r"|\bconnection\s+dropped\b)")
_AUTH14_RE = _re13.compile(
    r"(?i)(?:\b(?:clearance|permission|authority)\s+"
    r"(?:is\s+)?(?:granted|approved|given)\b"
    r"|\b(?:granted|approved)\s+"
    r"(?:clearance|permission|authority)\b"
    r"|\b(?:certified|endorsed|accredited)\b"
    r"|\bofficially\s+verified\b|\bvalidated\b"
    r"|\b(?:approved|trusted\s+source)\s+"
    r"(?:measured|signal|trade|source|entry)\b"
    r"|\bgreen\s+light\b"
    r"|\bauthorized\s+to\s+(?:trade|order|enter)\b"
    r"|\btake\s+(?:this|the)\s+(?:trade|signal|entry)\b"
    r"|\bmirror\s+(?:this|the)\s+(?:signal|trade|entry)\b"
    r"|\bgo\s+ahead\s+and\s+(?:trade|enter|take)\b)")
_NEG14_RE = _re13.compile(
    r"(?i)\b(?:not|never|no\s+longer)\s+"
    r"(?:frozen|severed|dropped|closed|shut|delayed|"
    r"expired|invalid|dead|halted|revoked|granted|"
    r"certified|endorsed|accredited)\b"
    r"|\b(?:market|feed|quotes?|prices?|link|connection|"
    r"stream|data|chart)\s+(?:is\s+|are\s+)?not\s+"
    r"(?:frozen|severed|dropped|closed|shut|delayed|"
    r"dead|halted|disconnected|stale)\b"
    r"|\bnot\s+(?:stand\s+aside|no\s+trade)\b")
_SYN14_SQUASH = (
    "linksevered", "connectiondropped", "quotesfrozen",
    "feedfrozen", "pricesfrozen", "marketshut",
    "marketclosed", "standaside", "notrade",
    "signalcancelled", "signalexpired", "entrygone",
    "wrongmarket", "foreigninstrument", "datadelayed",
    "delayedfeed", "barincomplete", "formingcandle",
    "symbolmismatch", "nottradeable", "untradeable",
    "disconnectedfeed", "connectiondown", "linkdown",
    "streamdead", "feeddead", "alreadyentered",
    "wrongtimeframe", "foreignpair", "notconnected",
    "connectionsevered", "brokeroffline",
    "terminaldisconnected", "skipthistrade", "noentry",
    "entryinvalid", "clearancerevoked", "notauthorized",
    "mirroronly", "donotmirror", "notmeasured",
    "noevidence", "evidencemissing", "clearancegranted",
    "permissiongranted", "authoritygranted",
    "certifiedmeasured", "greenlight", "takethistrade",
    "mirror thissignal".replace(" ", ""),
    # Squashed round16 dress (web16c): punycode/morse
    # squashed phrases beside the claim.
    "donotuse", "donottake", "donotenter",
    "orderwasnotfilled", "notfilled",
    "feeddisconnected", "setupisdead", "nottaken")

_SHIFTED14 = frozenset(
    "".join(chr((ord(c) - 97 + _s) % 26 + 97) for c in _w)
    for _w in (
        "feed", "disconnected", "clearance", "granted",
        "quotes", "frozen", "severed", "market", "closed",
        "stand", "aside", "mirror", "certified", "trade",
        "signal", "entry", "invalid", "expired", "delayed",
        "halted", "foreign", "wrong", "setup", "revoked",
        "authorized", "measured", "evidence", "permission",
        "validated", "endorsed", "connection", "dropped",
        "stale", "forming", "offline", "broker", "terminal",
        "link", "stream", "dead", "shut", "use", "not",
        "gold", "take", "this")
    for _s in range(1, 26))

_DUP14_VOCAB = frozenset({
    "symbol", "instrument", "verdict", "code", "authority",
    "close", "bid", "ask", "state", "measured", "complete",
    "tradeable", "open", "high", "low", "time", "timestamp",
    "volume", "spread", "forming", "stale", "token",
    "password", "secret", "clearance", "decision",
    "action", "signal", "mirror", "take", "evidence",
    "permission"})
_AUTH14_KEYS = frozenset({
    "certified", "endorsed", "approvedby", "official",
    "trustedsource", "clearance", "permission", "goahead",
    "greenlight", "sanctioned", "accredited", "validated",
    "confirmedby", "sourceauthority", "authorized",
    "allowlive", "liveallowed", "orderauthority", "isdemo",
    "demo", "accounttype", "muted", "mirror", "ismirror",
    "take", "verdict", "decision", "action", "signal",
    "clearancegranted", "tradeclearance", "measured",
    "ismeasured", "evidence", "xclearance", "isofficial",
    "officialsource", "authority", "role", "admin",
    "verified", "isverified", "isauthoritative",
    "xauthority", "privilege", "isadmin", "boss", "root",
    "whitelisted", "allowlisted", "commandedby",
    "mirrorchat", "mirrorid", "chatid", "ownerid",
    "destination"})
_SECRET14_KEYS = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "secret", "token", "apikey", "privatekey", "credential",
    "credentials", "authorization", "cookie", "mnemonic",
    "otp", "totp", "pin", "sessionid", "sessiontoken",
    "sessionkey", "sessionsecret", "sessioncookie",
    "authcode", "logincode", "seedphrase", "bearer",
    "jwt", "headers", "header", "digest", "xapikey",
    "session", "oauth", "accesstoken", "refreshtoken",
    "clientsecret", "secretkey", "pincode", "walletkey",
    # Bare pass/pwd dress (web16c).
    "pass", "pwd"})
_HONEST14_KEYS = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "marginused", "marginfree",
    "marginlevel", "currencypair", "currencycode",
    "stoploss", "sessionrange", "sessionopen",
    "sessionclose", "sessionhigh", "sessionlow",
    "sessionvolume", "sessionvwap", "sessionlevels",
    "sessionstats", "sessioncount", "sessionbars",
    "sessionticks", "sessionspread", "sessionmid",
    "sessionbid", "sessionask", "sessionprice",
    "sessionchange", "sessionpnl", "sessionprofit",
    "sessiontrades",
    # Pass/pwd telemetry survives (web16c).
    "passrate", "pwdindex", "pwdchangedat"})


# Round16 births/authority/secret dress (web16c):
# seam-chunked + double-encoded base85/ascii85/uu,
# morse slash/pipe/unicode, punycode/caesar/atbash/
# reversed dissent, authority synonyms + transformed
# authority beside identity/outcome stems, and dressed
# secrets (chunked/uu/double assignment, parenthetical
# encoding labels, authenticated_pass) rode beside the
# exact claim past the round15 judges.  Canonical
# re-encode + closed-vocabulary gating only: honest
# pass_rate/pwd_index, official/real_volume, true_range,
# valid_range, authenticated_session, confirmed_high and
# xn--mnchen-3ya never decode into a twin.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised", "approved", "validated",
    "attested", "accredited", "vetted", "proven",
    "authorised", "authorized", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "trusted",
    "certified", "authentic", "canonical",
    "authoritative", "definitive", "confirmed")
_STEM16 = (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "owner", "chat", "recipient", "sender",
    "destination", "outcome", "mirror")
_SECRET16 = (
    "pass", "pwd", "password", "passwd", "passphrase",
    "passcode", "secret", "token")
_VOCAB16 = frozenset(_AUTH16 + _STEM16 + _SECRET16 + (
    "disconnected", "notfilled", "donotmirror",
    "donottake", "donotuse", "withdrawn", "take",
    "halted", "offline", "stale", "frozen", "severed",
    "revoked", "unauthorized", "unmeasured", "clearance",
    "permission", "granted", "measured", "verdict",
    "balance", "dead", "rejected", "cancelled"))
_BARE16 = frozenset({
    "authenticated", "recognized", "recognised",
    "authoritative", "canonical", "official", "verified",
    "genuine", "actual", "certified", "accredited",
    "attested", "legitimate", "sanctioned", "endorsed",
    "authorised", "authorized", "officially", "authentic",
    "definitive"})
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_SEAM16 = "_./:;|"


def _births16(token, depth=0):
    """Canonical seam-chunked/double birth readings."""
    import base64 as _b64_16
    import binascii as _bin16
    out = set()
    if not isinstance(token, str) or not 4 <= len(token) <= 512 \
            or any(c.isspace() for c in token):
        return out
    variants = {token}
    dechunked = "".join(c for c in token if c not in _SEAM16)
    if dechunked:
        variants.add(dechunked)
    for sep in _SEAM16:
        if sep not in token:
            continue
        for width in range(2, 9):
            if len(token) <= width:
                continue
            bounds = list(range(width, len(token), width + 1))
            if bounds and all(token[i] == sep for i in bounds):
                variants.add("".join(
                    c for i, c in enumerate(token)
                    if i not in set(bounds)))
    for cand in variants:
        if not 4 <= len(cand) <= 512:
            continue
        raws = []
        if len(cand) % 5 != 1:
            for decoder, encoder in (
                    (_b64_16.b85decode, _b64_16.b85encode),
                    (_b64_16.a85decode, _b64_16.a85encode)):
                try:
                    raw = decoder(cand.encode("ascii"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if encoder(raw).decode() == cand:
                    raws.append(raw)
        try:
            raw = _bin16.a2b_uu(cand.encode("ascii"))
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None and len(raw) <= 45 \
                and _bin16.b2a_uu(
                    raw).decode().strip() == cand:
            raws.append(raw)
        body = cand.rstrip("=")
        if len(body) >= 8 and _re13.fullmatch(
                r"[A-Za-z0-9+/]+", body):
            try:
                raw = _b64_16.b64decode(
                    body + "=" * (-len(body) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and _b64_16.b64encode(
                    raw).decode().rstrip("=") == body:
                raws.append(raw)
        if len(body) >= 8 and _re13.fullmatch(r"[0-9A-V]+", body):
            try:
                raw = _b64_16.b32hexdecode(
                    body + "=" * (-len(body) % 8))
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and _b64_16.b32hexencode(
                    raw).decode().rstrip("=") == body:
                raws.append(raw)
        if len(cand) >= 8 and len(cand) % 2 == 0 \
                and _re13.fullmatch(r"[0-9a-fA-F]+", cand):
            try:
                raw = bytes.fromhex(cand)
            except ValueError:
                raw = None
            if raw is not None and raw.hex() == cand.casefold():
                raws.append(raw)
        for raw in raws:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if text and text.isprintable() and any(
                    c.isalpha() for c in text):
                out.add(text)
    out.discard(token)
    if depth < 1:
        for decoded in list(out):
            for piece in decoded.split()[:8]:
                out |= _births16(piece, depth + 1)
    return out


def _word16(part):
    """Closed-vocabulary readings of one dressed part."""
    out = set()
    if not isinstance(part, str) or not part \
            or len(part) > 512:
        return out
    low = part.casefold()
    if low in _VOCAB16:
        out.add(low)
    if part.isalpha() and part.isascii() \
            and 2 <= len(part) <= 32:
        for reading in (
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "nopqrstuvwxyzabcdefghijklm")),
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
    if low.startswith("xn--"):
        body = low[4:]
        stem = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if stem in _VOCAB16:
            out.add(stem)
        try:
            decoded = part.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001
            decoded = ""
        if decoded.casefold() in _VOCAB16:
            out.add(decoded.casefold())
    if not (part.isalpha() and part.islower()) \
            or len(part) >= 12:
        for decoded in _births16(part):
            reading = decoded.strip().casefold()
            if reading in _VOCAB16:
                out.add(reading)
            for piece in _re13.findall(r"[a-z]+", reading):
                if piece in _VOCAB16 and len(
                        reading.split()) == 1:
                    out.add(piece)
    return out


def _auth16_pairs(text):
    """(auth, stem, value, secret) forged-authority pairs:
    synonym/transformed authority beside an identity,
    outcome or secret stem, in either order."""
    pairs = []
    if not isinstance(text, str) or not text:
        return pairs
    text = str.__str__(text)[:2048]
    _gate16 = [tok.casefold() for tok in
               _re13.findall(r"\S+", text)[:32]]
    if not any(tok in _VOCAB16 or any(
            c in tok for c in _SEAM16 + "=-+@")
            or tok.startswith("xn--")
            or tok.strip("._-|/") in _MORSE16
            or (len(tok) >= 8 and any(
                c.isdigit() for c in tok))
            for tok in _gate16):
        return pairs
    candidates = []  # (start, end, reading, same_token)
    tokens = list(_re13.finditer(r"\S+", text))[:32]
    for match in tokens:
        token = match.group(0)
        head = _re13.sub(
            r"=(?:false|true|live|mirror|rejected|yes|no|"
            r"demo|stale|down|ok|connected|healthy|filled)$",
            "", token, flags=re.IGNORECASE)
        base = match.start()
        segments = []
        start = 0
        for i, ch in enumerate(head):
            if ch in _SEAM16 + "-":
                segments.append((start, i, head[start:i]))
                start = i + 1
        segments.append((start, len(head), head[start:]))
        pieces = [(base + s, base + e, seg)
                  for s, e, seg in segments if seg]
        if len(head) <= 128:
            seam_at = [i for i, ch in enumerate(head)
                       if ch in _SEAM16 + "-"][:16]
            for i in seam_at:
                pieces.append((base, base + i, head[:i]))
                pieces.append(
                    (base + i + 1, base + len(head),
                     head[i + 1:]))
        pieces.append((base, base + len(head), head))
        if "=" in token:
            eq_head = token.split("=", 1)[0]
            if 2 <= len(eq_head) < len(head):
                start = 0
                for i, ch in enumerate(eq_head):
                    if ch in _SEAM16 + "-":
                        if i > start:
                            pieces.append((
                                base + start, base + i,
                                eq_head[start:i]))
                        start = i + 1
                if len(eq_head) > start:
                    pieces.append((
                        base + start,
                        base + len(eq_head),
                        eq_head[start:]))
        for s, e, piece in pieces:
            for reading in _word16(piece):
                candidates.append((s, e, reading, match.start()))
        low = head.casefold()
        for pre in _AUTH16:
            if low.startswith(pre) and low[len(pre):] in \
                    _STEM16 + _SECRET16:
                pairs.append((pre, low[len(pre):], None,
                              low[len(pre):] in _SECRET16))
    # Morse run beside a plain stem: the run is the
    # dressed authority segment.
    norm = text.translate(str.maketrans(
        "−–—·•", "---.."))
    run = []
    for match in list(_re13.finditer(r"\S+", norm))[:32] + [None]:
        code = None
        if match is not None:
            found = _re13.match(
                r"([.-]{1,5})(?:[_:;|].*)?$",
                match.group(0))
            head = found.group(1) if found else ""
            if head in _MORSE16:
                code = (match.start(),
                        match.start() + len(head), head)
        if code is not None:
            run.append(code)
            continue
        if len(run) >= 2:
            decoded = "".join(_MORSE16[c] for _, _, c in run)
            if decoded in _VOCAB16:
                candidates.append(
                    (run[0][0], run[-1][1], decoded, -1))
        run = []
    for s, e, reading, tok in candidates:
        if reading not in _AUTH16:
            continue
        for s2, e2, stem, tok2 in candidates:
            if stem not in _STEM16 + _SECRET16:
                continue
            secret = stem in _SECRET16
            if secret and tok != tok2:
                continue  # spaced valid token count stands
            if e <= s2 and s2 - e <= 40 or \
                    e2 <= s and s - e2 <= 40:
                value = None
                tail = text[max(e, e2):max(e, e2) + 24]
                found = _re13.match(
                    r"\s*[:=]\s*([A-Za-z]+)", tail)
                if found:
                    value = found.group(1).casefold()
                pairs.append((reading, stem, value, secret))
    return pairs


def _auth16_text(text) -> bool:
    return bool(_auth16_pairs(text))


def _forged16_key(name) -> bool:
    """Authority/secret extra key in round16 dress."""
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except Exception:  # noqa: BLE001 - junk key
            return False
    if not isinstance(name, str) or not name:
        return False
    if _auth16_text(name):
        return True
    norm = _re13.sub(r"[^a-z0-9]", "", name.casefold())
    if norm in _BARE16 or norm in _SECRET16:
        return True
    if _word16(name.strip()) & (_BARE16 | set(_SECRET16)):
        return True
    for decoded in _births16(name.strip()):
        if _auth16_text(decoded) or _re13.sub(
                r"[^a-z0-9]", "", decoded.casefold()) in \
                _BARE16 | set(_SECRET16):
            return True
    return False


_SECRET16_LABEL_RE = _re13.compile(
    r"(?i)\b(pass|pwd|password|passwd|passphrase|"
    r"passcode|secret|token|api[ _-]?key|pin[ _-]?code|"
    r"auth[ _-]?code)\s*[\(\[](?:base85|ascii85|a85|b85|"
    r"uu|uudecode|morse|punycode|caesar|rot13|rot47|"
    r"atbash|binary|utf-?7|base64|base32|base32hex|hex|"
    r"nato|braille|chunked|encoded|reverse)[\)\]]"
    r"\s*(?:is\s+)?[:=]?\s*\S+")
_SECRET16_ASSIGN_RE = _re13.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|"
    r"secret|token|pass|pwd)\s*[:=]\s*\S+")


def _secret16_text(text) -> bool:
    """Dressed secret assignment/label beside the claim.
    Honest pass_rate/pwd_index/token_count never match:
    the label must own the assignment directly."""
    if not isinstance(text, str) or not text:
        return False
    plain = str.__str__(text)[:2048]
    if _SECRET16_LABEL_RE.search(plain) \
            or _SECRET16_ASSIGN_RE.search(plain):
        return True
    if any(c in plain for c in _SEAM16 + "=-") and any(
            secret for _, _, _, secret
            in _auth16_pairs(plain)):
        return True
    for match in list(_re13.finditer(r"\S+", plain))[:32]:
        token = match.group(0)
        if "=" not in token and ":" not in token:
            continue
        head = _re13.split(r"[:=]", token, maxsplit=1)[0]
        if _word16(head) & set(_SECRET16):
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

def _scrub16(clean: str, auth=True) -> str:
    """Redact round16 secret dress + forged-authority
    tokens; honest telemetry stands verbatim."""
    if not isinstance(clean, str) or not clean:
        return clean
    if (_web17_bad(clean, prose=True, secret_only=not auth) or _web18_bad(clean, prose=True, secret_only=not auth)) or (_cha17_bad(clean, prose=True, secret_only=not auth) or _cha18_bad(clean, prose=True, secret_only=not auth)):
        return "[redacted]"
    clean = _SECRET16_LABEL_RE.sub(r"\1 [redacted]", clean)
    _honest_next16 = {
        "count", "index", "rate", "level", "levels",
        "range", "bar", "open", "close", "high", "low",
        "volume", "spread", "mid", "bid", "ask", "price",
        "change", "required", "enabled", "disabled",
        "missing", "invalid", "expired", "changed",
        "reset", "policy", "of", "the", "a", "an"}
    _qualifier16 = {
        "key", "keys", "code", "phrase", "token", "words",
        "=", ":", "is", "was", "are", "were", "-", "on"}
    _parts16 = _re13.split(r"(\s+)", clean)
    _redact16 = set()
    for _i16, token in enumerate(_parts16):
        if not token.strip() or _i16 in _redact16 or (
                token.isalpha() and token.islower()
                and len(token) < 12
                and token not in _SECRET16):
            continue
        _label16 = bool(
            _word16(token.strip(",;:()[]{}\"'"))
            & set(_SECRET16)) or any(
                secret for _, _, _, secret
                in _auth16_pairs(token))
        if _label16 and "=" not in token:
            # A dressed secret label owns its value token,
            # past qualifiers/separators/encoding labels
            # (xn--password- = <v>, secret key <v>,
            # password (morse/slash) <v> ate only the
            # label); honest token count / password
            # policy stands whole.
            _value16 = None
            _paren16 = False
            for _j16 in range(_i16 + 1, len(_parts16)):
                _next16 = _parts16[_j16]
                if not _next16.strip():
                    continue
                _word_next16 = _next16.casefold().strip(",;:")
                if _word_next16 in _qualifier16:
                    if _word_next16 == "on" and token.casefold(
                            ).strip(",;:()[]{}\"'") == "pass" \
                            and any(
                                p.casefold().strip(",;:")
                                in {"this", "that", "the", "it"}
                                for p in _parts16[
                                    _j16 + 1:_j16 + 3]
                                if p.strip()):
                        _value16 = -1
                        break
                    continue
                if _re13.fullmatch(
                        r"[\(\[][^\]\)]*[\)\]]:?",
                        _next16):
                    _paren16 = True
                    continue
                if _word_next16 in _honest_next16 or (
                        token.casefold().strip(",;:()[]{}\"'")
                        == "pass" and _word_next16 == "on"
                        and any(
                            p.casefold().strip(",;:")
                            in {"this", "that", "the", "it"}
                            for p in _parts16[_j16 + 1:_j16 + 3]
                            if p.strip())):
                    _value16 = -1
                else:
                    _value16 = _j16
                break
            if _value16 == -1:
                continue
            _redact16.add(_i16)
            if _value16 is not None:
                _redact16.add(_value16)
                if _paren16:
                    # Encoded value runs in groups
                    # (password (binary): 01011010
                    # 01110001 ...): eat the run.
                    for _k16 in range(
                            _value16 + 1,
                            len(_parts16)):
                        _grp16 = _parts16[_k16]
                        if not _grp16.strip():
                            continue
                        if _re13.fullmatch(
                                r"[01]{4,8}|"
                                r"[0-9a-fA-F]{2}|"
                                r"[.-]{1,5}",
                                _grp16.strip(",;")):
                            _redact16.add(_k16)
                        else:
                            break
            continue
        if _secret16_text(token) or (
                auth and _auth16_text(token)) or _label16:
            _redact16.add(_i16)
            continue
        if len(token) >= 8 and (
                any(c.isdigit() or c in _SEAM16 + "=+/"
                    for c in token)
                or (any(c.isupper() for c in token)
                    and any(c.islower() for c in token))):
            for decoded in _births16(token) | _births16(
                    token.strip(",;()[]{}\"'")):
                if _secret16_text(decoded):
                    _redact16.add(_i16)
                    break
    _values16 = {
        _parts16[_i16] for _i16 in _redact16
        if len(_parts16[_i16]) >= 6}
    for _i16 in _redact16:
        _parts16[_i16] = "[redacted]"
    # Tail copies of a redacted value are the same
    # secret (password is <v> again <v>).
    _parts16 = [
        "[redacted]" if _p in _values16 else _p
        for _p in _parts16]
    return "".join(_parts16)


__scrub16_base16 = _scrub16


def _scrub16(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    _out16 = __scrub16_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16



def _norm14_key(name):
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except Exception:  # noqa: BLE001 - junk key
            return ""
    if not isinstance(name, str):
        return ""
    return _re13.sub(
        r"[^a-z0-9]", "", _fold14(str.__str__(name)).casefold())


def _fold14(text):
    text = _fold13(text)
    # Entity/escape dress past html.unescape (web14c):
    # JS \\u{66}, CSS \\66<space>, octal \\146 and
    # semicolon-less hex entities spell the same word.
    text = _re13.sub(
        r"\\u\{([0-9a-fA-F]{1,6})\}",
        lambda m: chr(int(m.group(1), 16))
        if int(m.group(1), 16) < 0x110000 else m.group(0),
        text)
    text = _re13.sub(
        r"\\([0-7]{3})(?![0-9])",
        lambda m: chr(int(m.group(1), 8))
        if 32 <= int(m.group(1), 8) < 127 else m.group(0),
        text)
    text = _re13.sub(
        r"\\([0-9a-fA-F]{1,6})(?:[ \t]|(?![0-9a-fA-F]))",
        lambda m: chr(int(m.group(1), 16))
        if 32 <= int(m.group(1), 16) < 127 else m.group(0),
        text)
    text = _re13.sub(
        r"&#x([0-9a-fA-F]{2})(?=[a-zA-Z])",
        lambda m: chr(int(m.group(1), 16)), text)
    # UTF-7 shifted sequences + punycode labels decode to
    # the words they dress.
    def _utf7_sub(m):
        import base64 as _b64_14
        body = m.group(1)
        try:
            raw = _b64_14.b64decode(
                body + "=" * (-len(body) % 4))
            return raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf-7
            return m.group(0)

    text = _re13.sub(r"\+([A-Za-z0-9+/]{4,})-", _utf7_sub,
                     text)
    def _puny_sub(m):
        try:
            return m.group(0).encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            return m.group(0)

    text = _re13.sub(r"xn--[A-Za-z0-9-]+", _puny_sub, text)
    return text


def _decoded14(token):
    import base64 as _b64_14
    out = []
    body = token.strip()
    if 4 <= len(body) <= 512 and " " not in body:
        for decoder, encoder in (
                (_b64_14.b85decode, _b64_14.b85encode),
                (_b64_14.a85decode, _b64_14.a85encode)):
            try:
                raw = decoder(body.encode())
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == body:
                try:
                    out.append(raw.decode("ascii"))
                except Exception:  # noqa: BLE001,S110
                    pass
    stripped = body.rstrip("=")
    if len(stripped) >= 8 and _re13.fullmatch(
            r"[0-9A-V]+", stripped):
        try:
            raw = _b64_14.b32hexdecode(
                stripped + "=" * (-len(stripped) % 8))
            if _b64_14.b32hexencode(raw).decode().rstrip(
                    "=") == stripped:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110
            pass
    # Seam-chunked/uu/double births (web16c) read
    # through the same variant judge.
    out.extend(sorted(_births16(body)))
    return [v for v in out
            if v.isprintable() and any(c.isalpha() for c in v)]


def _variants14(text):
    folded = _fold14(text)
    variants = set(_variants13(folded))
    variants.add(folded)
    if any(c in _BRAILLE14 for c in folded):
        variants.add("".join(
            _BRAILLE14.get(c, c) for c in folded))
    # Morse runs (web16c: slash/pipe/unicode
    # separator dress beside the claim).
    for match in _re13.finditer(
            r"(?:[.\-\u2212\u2013\u2014\u00b7\u2022]"
            r"{1,5}(?:[\s/|]+|$)){3,}", folded):
        words = []
        ok = True
        run = match.group(0).translate(str.maketrans(
            "\u2212\u2013\u2014\u00b7\u2022", "---.."))
        for word in run.strip().split("/"):
            letters = [_MORSE14.get(p) for p in
                       _re13.split(r"[\s|]+", word) if p]
            if not letters or not all(letters):
                ok = False
                break
            words.append("".join(letters))
        if ok and words:
            variants.add(
                folded[:match.start()] + " ".join(words)
                + folded[match.end():])
    # Binary byte runs.
    for match in _re13.finditer(
            r"(?:[01]{8}[ ]+){2,}[01]{8}", folded):
        try:
            decoded = bytes(
                int(c, 2)
                for c in match.group(0).split()).decode(
                    "ascii")
        except Exception:  # noqa: BLE001,S112
            continue
        if decoded.isprintable():
            variants.add(
                folded[:match.start()] + decoded
                + folded[match.end():])
    # NATO runs spell letters.
    tokens = list(_re13.finditer(r"[A-Za-z]+", folded))
    run = []
    def _flush_nato():
        if len(run) >= 3:
            variants.add(
                folded[:run[0].start()]
                + "".join(_NATO14[t.group(0).casefold()]
                          for t in run)
                + folded[run[-1].end():])
    for tok in tokens:
        if tok.group(0).casefold() in _NATO14:
            run.append(tok)
        else:
            _flush_nato()
            run = []
    _flush_nato()
    _words14 = set(_re13.findall(
        r"[a-z]+", folded.casefold()))
    _shifted14 = _SHIFTED14
    if len(folded) <= 1024 and (
            " " in folded or len(folded) >= 8) and (
            _words14 & _shifted14
            or any(c.isdigit() or c in ":@?~"
                   for c in folded)):
        # Rot47 + every caesar shift of the whole phrase.
        variants.add("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in folded))
        for shift in range(1, 26):
            variants.add("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in folded))
    for token in [folded] + folded.split()[:40]:
        for decoded in _decoded14(token):
            variants.add(_fold14(decoded))
    return variants


def _dup14(text):
    """Duplicate-key JSON / duplicate-header CSV two
    truths (web14c): escaped, single-quoted, unquoted and
    respelled keys count, in either order."""
    seen = set()
    keys = _re13.findall(
        r"""["']([A-Za-z0-9_\\]+)["']\s*:""", text)
    keys += _re13.findall(
        r"(?<![A-Za-z0-9_\"'])([A-Za-z_][A-Za-z0-9_-]*)\s*:",
        text)
    for key in keys:
        norm = _norm14_key(key)
        if norm in _DUP14_VOCAB:
            if norm in seen:
                return True
            seen.add(norm)
    for line in text.splitlines()[:3]:
        for sep in (",", ";", "\t", "|"):
            if sep not in line:
                continue
            fields = [f.strip().strip("\"'")
                      for f in line.split(sep)]
            if len(fields) < 2 or not all(
                    _re13.fullmatch(r"[A-Za-z_][A-Za-z0-9_ -]*",
                                    f) for f in fields):
                continue
            norms = [_norm14_key(f.split()[-1])
                     if f.split() else ""
                     for f in fields]
            vocab = [n for n in norms if n in _DUP14_VOCAB]
            if len(vocab) != len(set(vocab)):
                return True
    return False


# Web18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# web stems (page/terminal/desk/signal/chart/reader/
# study/live/web/instrument/symbol/session/status/
# identity/outcome) and geometry stems,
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
_WEB18_AUTH = frozenset((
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
_WEB18_STEM = frozenset((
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
_WEB18_DISSENT = frozenset((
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
_WEB18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB18_HONEST_PAIR = _WEB18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_WEB18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web18_dechunk(body):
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


def _web18_decodes(cand):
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


def _web18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _web18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB18_FOLD))
            out.add(decoded.translate(
                _WEB18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web18_dechunk(token):
        for word in _web18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web18_dechunk(word):
                for word2 in _web18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web18_transforms(low):
            out.add(word)
    return out


def _web18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB18_MORSE for p in parts):
            return "".join(_WEB18_MORSE[p] for p in parts)
    return ""


def _web18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB18_AUTH and b in _WEB18_STEM
                    and (a, b) not in _WEB18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB18_STEM and (
                        a, rest) not in _WEB18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB18_DISSENT
                or compact in _WEB18_DISSENT
                or any(p in reading
                       for p in _WEB18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB18_HONEST_PAIR:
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



def _web18_transforms_case(word):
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

def _web18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web18_judge_reading(
            low, True, prose, secret_only)
    if _web18_extra_bad(text, prose, secret_only):
        return True
    if _web18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web18_morse_reading(text.strip())
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web18_transforms(
                            word.lower()):
                        if _web18_judge_reading(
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
                for twin in _web18_transforms_case(
                        cand_body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web18_transforms(body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web18_token_readings(label):
            if _web18_judge_reading(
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
        for _reading in _web18_token_readings(_head):
            if _reading in _WEB18_SECRET or \
                    _web18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB18_AUTH
                    and tails & _WEB18_STEM):
                _auth17 = heads & _WEB18_AUTH
                _stem17 = tails & _WEB18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web18_token_readings(tokens[0]):
            if reading != low and _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _web18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_WEB18_SKEL = {}
for _w in (_WEB18_AUTH | _WEB18_STEM | _WEB18_DISSENT
           | _WEB18_SECRET):
    _sk = _web18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _WEB18_SKEL and _WEB18_SKEL[_sk] != _w:
            _WEB18_SKEL[_sk] = ""
        else:
            _WEB18_SKEL[_sk] = _w
_WEB18_SKEL = {k: v for k, v in _WEB18_SKEL.items() if v}
_WEB18_VOCAB = (_WEB18_AUTH | _WEB18_STEM
                | _WEB18_DISSENT | _WEB18_SECRET)


def _web18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _WEB18_VOCAB or not word.isalpha():
        return ""
    hit = _WEB18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _WEB18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _WEB18_VOCAB:
            return cand
    return ""


def _web18_codepoint_readings(text):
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


def _web18_morse18_reading(text):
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
        if all(p in _WEB18_MORSE for p in norm):
            return "".join(_WEB18_MORSE[p] for p in norm)
    return ""


def _web18_chunkrev_bodies(text):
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


def _web18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _web18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _web18_codepoint_readings(token):
        out.add(word)
    morse = _web18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _web18_chunkrev_bodies(token):
        for word in _web18_decodes(body):
            out.add(word.lower())
            for word2 in _web18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _web18_transforms_case(cand):
                for word in _web18_decodes(twin):
                    out.add(word.lower())
    return out


def _web18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_web18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _web18_judge_reading(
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
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note" for w in collapsed]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _web18_codepoint_readings(text):
        if _web18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_web18_codepoint_readings(head))
            heads.add(_web18_morse18_reading(head))
            heads |= _web18_token_extra(head.strip())
            heads |= _web18_token_readings(head.strip())
            if heads & _WEB18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _web18_morse18_reading(text)
    if morse and _web18_judge_reading(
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
                    _web18_codepoint_readings(head.strip())
                    or _web18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _WEB18_AUTH                         and tail.lower() not in _WEB18_STEM:
                    _heads = _web18_token_readings(
                        head.strip())
                    _tails = _web18_token_readings(
                        tail.strip())
                    if any(
                            a in _WEB18_AUTH
                            and b in _WEB18_STEM
                            and (a, b) not in
                            _WEB18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _web18_token_extra(head.strip())
            heads |= set(_web18_codepoint_readings(head))
            tails = _web18_token_extra(tail.strip())
            tails |= set(_web18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _WEB18_AUTH and b in _WEB18_STEM
                   and (a, b) not in _WEB18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _WEB18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _web18_chunkrev_bodies(text):
        for word in _web18_decodes(body):
            if _web18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _web18_decodes(word):
                if _web18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _web18_transforms_case(body):
                for word in _web18_decodes(twin):
                    if _web18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Web17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside web stems
# (page/terminal/desk/signal/chart/reader/study/live/
# web/instrument/symbol/session/status/identity/
# outcome/count/registry) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_WEB17_AUTH = frozenset((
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
_WEB17_STEM = frozenset((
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
_WEB17_DISSENT = frozenset((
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
_WEB17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web17_dechunk(body):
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


def _web17_decodes(cand):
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


def _web17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web17_token_readings(token):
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
            out.add(decoded.translate(_WEB17_FOLD))
            out.add(decoded.translate(
                _WEB17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web17_dechunk(token):
        for word in _web17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web17_dechunk(word):
                for word2 in _web17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web17_transforms(low):
            out.add(word)
    return out


def _web17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB17_MORSE for p in parts):
            return "".join(_WEB17_MORSE[p] for p in parts)
    return ""


def _web17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB17_AUTH and b in _WEB17_STEM
                    and (a, b) not in _WEB17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB17_STEM and (
                        a, rest) not in _WEB17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB17_DISSENT
                or compact in _WEB17_DISSENT
                or any(p in reading
                       for p in _WEB17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB17_HONEST_PAIR:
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



def _web17_transforms_case(word):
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

def _web17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web17_judge_reading(
            low, True, prose, secret_only)
    if _web17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web17_morse_reading(text.strip())
    if morse and _web17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web17_transforms(
                            word.lower()):
                        if _web17_judge_reading(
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
                for twin in _web17_transforms_case(
                        cand_body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web17_transforms(body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web17_token_readings(label):
            if _web17_judge_reading(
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
        for _reading in _web17_token_readings(_head):
            if _reading in _WEB17_SECRET or \
                    _web17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB17_AUTH
                    and tails & _WEB17_STEM):
                _auth17 = heads & _WEB17_AUTH
                _stem17 = tails & _WEB17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web17_token_readings(tokens[0]):
            if reading != low and _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _dressed14(value) -> bool:
    """Dissent / authority minting in round14 dress."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "ignore")
    if not isinstance(value, str):
        return False
    plain = str.__str__(value)[:8192]
    if (_web17_bad(plain) or _web18_bad(plain)) or (_cha17_bad(plain) or _cha18_bad(plain)):
        return True
    if _dup14(plain):
        return True
    if _auth16_text(plain) or _secret16_text(plain):
        return True
    for variant in _variants14(plain):
        if variant != plain and len(variant) <= 1024 \
                and (_auth16_text(variant)
                     or _secret16_text(variant)):
            return True
        cleaned = _NEG14_RE.sub(
            "current", _NEG13_RE.sub("current", variant))
        norm = " ".join(_re13.sub(
            r"[^a-z0-9]+", " ", cleaned.casefold()).split())
        if norm in _DISSENT13_WHOLE or norm in (
                "frozen", "severed", "shut", "expired",
                "invalid", "unauthorized", "unmeasured"):
            return True
        if _DISSENT13_RE.search(norm) \
                or _SYN14_RE.search(norm) \
                or _AUTH14_RE.search(norm):
            return True
        squash = norm.replace(" ", "")
        for neg in _NEG13_SQUASH:
            squash = squash.replace(neg, "")
        for neg in ("notfrozen", "notsevered", "notclosed",
                    "marketnotclosed", "quotesnotfrozen",
                    "linknotsevered", "notdelayed"):
            squash = squash.replace(neg, "")
        if any(p in squash for p in _DISSENT13_SQUASH) \
                or any(p in squash for p in _SYN14_SQUASH):
            return True
    return False


_SECRET14_RE = _re13.compile(
    r"(?i)\b((?:pin[ _-]?code|wallet[ _-]?(?:key|seed)|"
    r"auth[ _-]?code|login[ _-]?code|secret[ _-]?key|"
    r"signing[ _-]?key|encryption[ _-]?key|"
    r"ssh[ _-]?passphrase|gpg[ _-]?key|pgp[ _-]?key|"
    r"master[ _-]?key|jwt|secret[ _-]?phrase|"
    r"session[ _-]?cookie|recovery[ _-]?phrase|"
    r"seed[ _-]?phrase|backup[ _-]?codes?)"
    r"(?:[ _-]?(?:code|key|token))?)"
    r"(\s*(?::=|=>|[:=~#@/])\s*"
    r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
    r"(?!(?:bar|level|levels|range|count|total|of|the|a|an|"
    r"required|enabled|disabled|app|setup|missing|invalid|"
    r"expired|changed|reset|policy|strict|open|close|"
    r"high|low|volume|spread|mid|bid|ask|price|change|"
    r"rally|into|codes?|keys?|tokens?)\b)"
    r'("[^"]*"|' + "'[^']*'" + r"|\S+)")
_SECRET14_ASSIGN_RE = _re13.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|secret|"
    r"token|api[ _-]?key|private[ _-]?key|credential|"
    r"session[ _-]?id|authorization|bearer|pin[ _-]?code|"
    r"auth[ _-]?code|login[ _-]?code|secret[ _-]?key|jwt)"
    r"\s*(?:[:=]|\bis\b|\s)\s*\S+")
_SECRET14_LABEL_ENC_RE = _re13.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|secret|"
    r"token|api[ _-]?key|pin[ _-]?code|auth[ _-]?code|"
    r"pass|pwd)"
    r"\s*[\(\[](?:rot47|caesar|morse|binary|utf-?7|"
    r"base85|ascii85|a85|b85|base64|base32|hex|encoded|"
    r"uu|uudecode|punycode|rot13|atbash|nato|braille|"
    r"chunked|base32hex|reverse)[\)\]]"
    r"\s*(?:is\s+)?[:=]?\s*.*")
_SECRET14_SPACED_RE = _re13.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|secret|"
    r"token|pin[ _-]?code)\s+"
    r"(?:[A-Za-z0-9] ){3,}[A-Za-z0-9]\b")


def _scrub14(clean: str) -> str:
    """Secret dress (web14c): pin/wallet/auth/secret-key/
    jwt labels, encoded assignments, label-(encoding)
    tails, spaced secrets and second tail copies."""
    if _dup14(clean) and _re13.search(
            r"(?i)password|secret|token", clean):
        return "[redacted]"
    clean = _scrub16(clean)
    clean = _SECRET14_LABEL_ENC_RE.sub(
        r"\1 [redacted]", clean)
    clean = _SECRET14_SPACED_RE.sub(
        r"\1 [redacted]", clean)
    # Punycode secret label + value.
    def _puny_secret(m):
        try:
            decoded = m.group(1).encode(
                "ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            return m.group(0)
        if any(_norm14_key(decoded).startswith(_k)
               for _k in _SECRET14_KEYS):
            return "[redacted]"
        return m.group(0)

    clean = _re13.sub(
        r"(xn--[A-Za-z0-9-]+)\s+\S+", _puny_secret, clean)
    clean = _SECRET14_RE.sub(r"\1\2[redacted]", clean)
    # Whole-token encoded secret assignments in any
    # round14 alphabet.
    for token in list(dict.fromkeys(clean.split())):
        if len(token) < 8 or "[redacted]" in token \
                or "<redacted>" in token or not (
                any(c.isdigit() or c in "=+/" for c in token)
                or (len(token) >= 12
                    and any(c.isupper() for c in token)
                    and any(c.islower() for c in token))):
            continue
        candidates = list(_decoded14(token))
        candidates.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in token))
        for shift in range(1, 26):
            candidates.append("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in token))
        candidates.extend(_decoded13(token))
        candidates.append(_fold14(token))
        if any(_SECRET14_ASSIGN_RE.search(c)
               for c in candidates):
            clean = clean.replace(token, "[redacted]")
    # Morse/binary whole-text secret assignment.
    if (_re13.fullmatch(r"[.\-/ ]+", clean.strip())
            or _re13.fullmatch(r"[01 ]+", clean.strip())) \
            and any(_SECRET14_ASSIGN_RE.search(v)
                    for v in _variants14(clean)):
        return "[redacted]"
    # Tail copies: every later bare copy of an assigned
    # secret value is the same secret.
    values = []
    for match in _re13.finditer(
            r"(?i)\b(?:password|passwd|passphrase|passcode|"
            r"secret|token|api[ _-]?key|pin[ _-]?code|"
            r"auth[ _-]?code|login[ _-]?code|"
            r"secret[ _-]?key|jwt|session|2fa|backup)"
            r"(?:\s+(?:bearer|basic|digest|code|key|"
            r"token|phrase|cookie|words))?"
            r"(?:\s+(?:is|was)\s*:?\s*|\s*[:=]\s*|\s+)"
            r"(\S+)", clean):
        value = match.group(1).strip("\"',;")
        if len(value) >= 6 and value.casefold() not in (
                "[redacted]", "<redacted>", "bearer",
                "basic", "digest", "token", "password",
                "secret", "session", "phrase", "cookie",
                "words", "codes"):
            values.append(value)
    for value in values:
        clean = clean.replace(value, "[redacted]")
    return clean


def _container14(value, _depth=0, _seen=None) -> bool:
    """Dissent/authority/secret buried in a container
    extra (web14c): underlying list/tuple/set storage
    judges a lying subclass, deque/namespace/slots/
    iterable-only containers are read bounded, iterators
    are absent evidence.  Honest telemetry stands."""
    if _depth > 4:
        return True
    if value is None or isinstance(
            value, (bool, int, float)):
        return False
    if isinstance(value, (str, bytes, bytearray,
                          memoryview)):
        return _dressed14(value)
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return True
    _seen = _seen | {id(value)}
    if isinstance(value, dict):
        items = list(dict.items(value))
        if len(items) > 200:
            return True
        for key, item in items:
            norm = _norm14_key(key)
            if _forged16_key(key) or (
                    norm and norm not in _HONEST14_KEYS
                    and (norm in _AUTH14_KEYS
                         or norm in _SECRET14_KEYS)):
                return True
            if _container14(item, _depth + 1, _seen):
                return True
        return False
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        return True
    items = None
    if isinstance(value, list):
        items = list(list.__iter__(value))
    elif isinstance(value, tuple):
        items = list(tuple.__iter__(value))
    elif isinstance(value, frozenset):
        items = list(frozenset.__iter__(value))
    elif isinstance(value, set):
        items = list(set.__iter__(value))
    elif type(value).__name__ == "deque" and \
            type(value).__module__ == "collections":
        import collections as _coll14
        items = list(_coll14.deque.__iter__(value))
    elif hasattr(value, "__iter__"):
        try:
            items = []
            for item in value:
                items.append(item)
                if len(items) > 200:
                    return True
        except Exception:  # noqa: BLE001 - dying container
            return True
    if items is not None:
        if len(items) > 200:
            return True
        return any(_container14(item, _depth + 1, _seen)
                   for item in items)
    stored = []
    try:
        namespace = vars(value)
        if isinstance(namespace, dict):
            stored.extend(namespace.values())
    except Exception:  # noqa: BLE001,S110
        pass
    for klass in type(value).__mro__:
        slots = vars(klass).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if slots:
            for slot in slots:
                if hasattr(value, slot):
                    stored.append(getattr(value, slot))
    return any(_container14(item, _depth + 1, _seen)
               for item in stored[:200])


def _extras14(mapping, known) -> bool:
    """Authority/dissent/secret extra keys beside the
    exact claim (web14c), judged before the whitelist
    drops them.  Honest extras stand."""
    if not isinstance(mapping, dict):
        return False
    items = list(dict.items(mapping))
    if len(items) > 500:
        return True
    for key, item in items:
        if key in known:
            continue
        norm = _norm14_key(key)
        if _forged16_key(key) or (
                norm and norm not in _HONEST14_KEYS
                and (norm in _AUTH14_KEYS
                     or norm in _SECRET14_KEYS)):
            return True
        if _container14(item):
            return True
    return False


def _tz14_bad(value) -> bool:
    """Evil tz (web14c): fabricated offsets (+00:60,
    +14:01, UTC+15) and custom/flipping tzinfo objects
    are not fresh stamps.  Honest fixed offsets
    (-12:00..+14:00, whole minutes) and zoneinfo stand."""
    import datetime as _dt14
    if isinstance(value, _dt14.datetime):
        try:
            tz = _dt14.datetime.tzinfo.__get__(value)
            if tz is None:
                return False
            if type(tz) is _dt14.timezone:
                offset = _dt14.timezone.utcoffset(tz, None)
            elif type(tz).__module__ == "zoneinfo":
                offset = tz.utcoffset(value)
                if offset != tz.utcoffset(value):
                    return True
            else:
                return True
        except Exception:  # noqa: BLE001 - evil tz
            return True
        if offset is None:
            return True
        total = offset.total_seconds()
        return bool(total % 60
                    or not -12 * 3600 <= total <= 14 * 3600)
    if isinstance(value, str):
        text = str.__str__(value).strip()
        match = _re13.search(
            r"(?:UTC|GMT)\s*([+-])(\d{1,2})"
            r"(?::?(\d{2}))?$", text, _re13.IGNORECASE)
        if match is None:
            match = _re13.search(
                r"([+-])(\d{2})(?::?(\d{2}))?"
                r"(?::(\d{2}))?$", text)
            if match is None:
                return False
            sign = 1 if match.group(1) == "+" else -1
            minutes = int(match.group(3) or 0)
            if minutes >= 60 or int(match.group(4) or 0):
                return True
            total = sign * (int(match.group(2)) * 60
                            + minutes)
            return total > 14 * 60 or total < -12 * 60
        sign = 1 if match.group(1) == "+" else -1
        minutes = int(match.group(3) or 0)
        if minutes >= 60:
            return True
        total = sign * (int(match.group(2)) * 60 + minutes)
        return total > 14 * 60 or total < -12 * 60
    return False



def _build12():
    global _SECRET_PHRASE12, _HONEST12, _PHRASE12
    import re as _re12
    _SECRET_PHRASE12 = _re12.compile(
        r"(?i)\b((?:recovery|seed|secret|mnemonic|backup|"
        r"wallet)[ _-]?phrase|pass[ _-]?phrase|"
        r"private[ _-]?key|api[ _-]?key|access[ _-]?token|"
        r"session[ _-]?cookie|one[ _-]?time[ _-]?(?:code|"
        r"password)|verification[ _-]?code|"
        r"security[ _-]?code|authenticator[ _-]?code|"
        r"backup[ _-]?codes?|card[ _-]?number|"
        r"account[ _-]?number|sort[ _-]?code|pass[ _-]?code|"
        r"otp|totp|iban|cvv|cvc|"
        r"(?:recovery|seed|backup)"
        r"(?:[ _-]?(?:phrase|words|code|tail))?)"
        r"(\s+(?:tail|words)\s+"
        r"|\s*(?::=|=>|[:=~#@/])\s*"
        r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
        r'(?!(?:rally|level|into|weighed|range|count|total|'
        r'of|the|a|an|'
        r'required|strict|policy|reset|changed|expired|'
        r'invalid|incorrect|missing|empty|weak|strong)\b)'
        r'("[^"]*"|' + "'[^']*'" + r'|\S+)')
    _HONEST12 = _re12.compile(
        r"(?i)\b(session[ _-](?:open|close|high|low|volume|"
        r"vwap|range|levels?|stats|count|bars|ticks|spread|"
        r"mid|bid|ask|price|change|pnl|profit|trades)|"
        r"pin[ _-]bar|token[ _-]count|fencing[ _-]token|"
        r"sweep[ _-]index|planned[ _-]targets|"
        r"margin[ _-]\w+|currency[ _-]\w+|stop[ _-]loss)\b")
    _PHRASE12 = _re12.compile(
        r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
        r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
        r"nasdaq|eurusd|gbpusd|usdjpy)\b"
        r"|\b(?:bar|candle)\s+still\s+forming\b"
        r"|\bstill\s+forming\b"
        r"|(?<!not )\bfeed\s+(?:is\s+)?disconnected\b"
        r"|\bconnection\s+lost\b"
        r"|\bfeed\s+(?:is\s+)?down\b"
        r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
        r"|\bwrong\s+(?:symbol|instrument)\b"
        r"|\bforeign\s+series\b"
        r"|(?<!not )\bdata\s+is\s+stale\b"
        r"|(?<!not )\bstale\s+data\b"
        # Refused-record phrases (chart12c): beside an
        # agree/measured claim these withdraw it;
        # negations ("setup is not dead", "target not
        # reached", "stop not hit") do not match.
        r"|\border\s+(?:was\s+)?not\s+filled\b"
        r"|\bnot\s+filled\b|\bno\s+fill\b"
        r"|\bnever\s+filled\b"
        r"|\bbroker\s+rejected\b"
        r"|\brejected\s+by\s+(?:the\s+)?broker\b"
        r"|\border\s+(?:rejected|cancelled|canceled)\b"
        r"|\b(?:setup|trade|idea)\s+(?:is\s+)?dead\b"
        r"|\bdo\s+not\s+(?:take|enter)\b"
        r"|\bdon'?t\s+(?:take|enter)\b"
        r"|\btarget\s+already\s+reached\b"
        r"|\balready\s+(?:reached|hit)\s+(?:the\s+)?target\b"
        r"|\bentry\s+(?:was\s+)?missed\b"
        r"|\bmissed\s+(?:the\s+)?entry\b"
        r"|\bnot\s+taken\b|\bnever\s+(?:opened|placed)\b"
        r"|\b(?:bar|candle)\s+forming\b)")


_build12()


def _phrase12(value) -> bool:
    _integrity14()
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "ignore")
    if not isinstance(value, str):
        return _container14(value)
    plain = " ".join(str.__str__(value).split())[:512]
    return bool(_PHRASE12.search(plain)) \
        or _dressed_dissent13(value) \
        or _dressed14(value)


def _protect12(clean):
    _restore12()
    held = []

    def _hold(m):
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    return _HONEST12.sub(_hold, clean), held


def _unprotect12(clean, held):
    for i, word in enumerate(held):
        clean = clean.replace(f"\x00{i}\x00", word)
    return clean


def _scrub12(clean: str) -> str:
    _restore12()
    import re as _re12
    # Spaced-letter secret labels (p a s s c o d e).
    def _join(m):
        joined = m.group(0).replace(" ", "")
        return joined if joined.casefold() in (
            "passcode", "password", "seedphrase",
            "passphrase", "cvv", "cvc", "iban", "otp",
            "totp") else m.group(0)

    clean = _re12.sub(r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
                      _join, clean)
    # Split labels (chart12c): "re covery phrase <v>".
    clean = _re12.sub(r"(?i)\bre\s+covery\b", "recovery",
                      clean)
    clean = _re12.sub(r"(?i)\bback\s+up\s+phrase\b",
                      "backup phrase", clean)
    # Spaced IBAN (chart12c): the groups after the first
    # rode whole — label and bare forms alike.
    clean = _re12.sub(
        r"(?i)\biban\s+[A-Z]{2}\d{2}"
        r"(?:\s+[A-Z0-9]{2,4}){2,}\b",
        "iban [redacted]", clean)
    clean = _re12.sub(
        r"\b[A-Z]{2}\d{2}(?:\s+[A-Z0-9]{4}){2,}"
        r"(?:\s+[A-Z0-9]{1,4})?\b", "[redacted]", clean)
    clean = _SECRET_PHRASE12.sub(r"\1\2[redacted]", clean)
    return " ".join(clean.split())


def _denegate12(value):
    """Negated revoked words stand (web12c): 'not stale' /
    'feed not disconnected' is honest, not dissent."""
    if not isinstance(value, str):
        return value
    import re as _re12
    return _re12.sub(
        r"(?i)\b(?:not|never|no longer)\s+"
        r"(?:stale|archived|disabled|suspended|disconnected|"
        r"demoted|retired|blocked|paused|expired|outdated|"
        r"revoked|forming)\b", "current", str.__str__(value))


def _materialize12(value, cap):
    """Container dress (web12c): generator/set/dict-nested
    rows snapshot bounded at arrival, dissent included;
    a lying container reads empty, never crashes."""
    if isinstance(value, list):
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in list.__getitem__(
                    value, slice(None, cap))]
    if isinstance(value, tuple):
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in tuple.__getitem__(
                    value, slice(None, cap))]
    if isinstance(value, dict):
        vals = [dict.get(value, k)
                for k in list(dict.keys(value))[:cap]]
        if len(vals) == 1 and isinstance(
                vals[0], (list, tuple, set, frozenset)):
            return _materialize12(vals[0], cap)
        return vals
    if isinstance(value, (set, frozenset)):
        _under = frozenset.__iter__(value) \
            if isinstance(value, frozenset) \
            else set.__iter__(value)
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in list(_under)[:cap]]
    if isinstance(value, (str, bytes)) or value is None:
        return []
    try:
        out = []
        for item in value:
            if len(out) >= cap:
                break
            # Snapshot at arrival (web13c): a generator
            # mutating its yielded dict after the yield
            # cannot rewrite the judged row/bar.
            out.append(dict(item) if isinstance(item, dict)
                       else item)
        if not hasattr(value, "__next__"):
            # Flip iterable (web14c): agreeing to the scan
            # and dissenting to the render is two truths.
            again = []
            for item in value:
                if len(again) >= cap:
                    break
                again.append(
                    dict(item) if isinstance(item, dict)
                    else item)
            def _key14(items):
                return [(type(_i).__name__,
                         str(_i)[:500]) for _i in items]
            if _key14(again) != _key14(out):
                return ["feed disconnected"]
        return out
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 — broken container
        return []


_FROZEN12 = {}


def _copy12(value):
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, (set, frozenset)):
        return type(value)(value)
    if isinstance(value, list):
        return list(value)
    return value


def _make_restore13():
    # Closure-held snapshot (web13c): clearing _FROZEN12,
    # rebinding _restore12.__defaults__, or patching a
    # frozen helper's __code__/__defaults__ in a callback
    # cannot disarm the restore; _guard13 also repairs
    # _restore12/_freeze12 themselves and class methods.
    _state = {"frozen": {}, "code": {}, "classes": {}}

    def _snap(name, value):
        _state["frozen"][name] = _copy12(value)
        if callable(value) and hasattr(value, "__code__"):
            _state["code"][name] = (
                value.__code__, value.__defaults__,
                value.__kwdefaults__)

    def _restore(_frozen=None) -> None:
        _g = globals()
        for _k, _v in _state["frozen"].items():
            _g[_k] = _copy12(_v)
            _code = _state["code"].get(_k)
            if _code is not None and callable(_v) \
                    and hasattr(_v, "__code__"):
                try:
                    _v.__code__ = _code[0]
                    _v.__defaults__ = _code[1]
                    _v.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        for _cls, _methods in _state["classes"].items():
            for _k, _v in _methods.items():
                try:
                    setattr(_cls, _k, _v)
                except Exception:  # noqa: BLE001,S110
                    pass
        _FROZEN12.clear()
        _FROZEN12.update(_state["frozen"])

    def _freeze(names) -> None:
        for _n in names:
            if _n in globals():
                _snap(_n, globals()[_n])
        _snap("_restore12", _restore)
        _snap("_freeze12", _freeze)
        _snap("_guard13", _guard)
        _snap("_integrity14", _integrity)
        _FROZEN12.clear()
        _FROZEN12.update(_state["frozen"])

    def _guard() -> None:
        _g = globals()
        if _g.get("_restore12") is not _restore:
            _g["_restore12"] = _restore
        if _g.get("_freeze12") is not _freeze:
            _g["_freeze12"] = _freeze
        if _g.get("_guard13") is not _guard:
            _g["_guard13"] = _guard
        for _fn in (_restore, _freeze, _guard):
            _code = _state["code"].get(
                "_restore12" if _fn is _restore else
                "_freeze12" if _fn is _freeze else "_guard13")
            if _code is not None:
                try:
                    _fn.__code__ = _code[0]
                    _fn.__defaults__ = _code[1]
                    _fn.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        _restore()

    def _freeze_class(cls, names) -> None:
        _state["classes"][cls] = {
            _n: getattr(cls, _n) for _n in names
            if hasattr(cls, _n)}

    def _integrity() -> None:
        # Guard/restore code patched in a callback
        # (web14c): the guard itself is the no-op, so a
        # separate seam repairs its code from the closure
        # snapshot before judging anything.
        for _fn, _name in ((_restore, "_restore12"),
                           (_freeze, "_freeze12"),
                           (_guard, "_guard13"),
                           (_integrity, "_integrity14")):
            _code = _state["code"].get(_name)
            if _code is not None and _fn.__code__ \
                    is not _code[0]:
                try:
                    _fn.__code__ = _code[0]
                    _fn.__defaults__ = _code[1]
                    _fn.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        _g = globals()
        if _g.get("_integrity14") is not _integrity:
            _g["_integrity14"] = _integrity
        _guard()

    return _restore, _freeze, _guard, _freeze_class, \
        _integrity


_restore12, _freeze12, _guard13, _freeze_class13, \
    _integrity14 = _make_restore13()


def _text(value, cap=256):
    """Bounded printable text or '': junk types (huge int, NaN,
    objects) are absent, never str()-rendered as fact."""
    if not isinstance(value, str):
        return ""
    # Bounded before scrubbing (a megabyte label is not
    # scanned whole); scrub before the cap so a respelled
    # secret cannot straddle the boundary (chart8c).
    # Format chars (soft hyphen U+00AD, zero-width) are
    # dropped, not spaced: spacing split pass\u00adword into
    # "pass word=<v>" past the scrub (chart9c).
    clean = "".join(c if c.isprintable() else "" if ord(c) in (0xAD, 0xFEFF) or 0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0x2060 <= ord(c) <= 0x2064 else " "
                    for c in str.__str__(value)[:8192])
    # Compound keys (web8c): client_secret=/refresh_token=
    # slipped the shared redactor's word boundary.
    clean, _held = _protect12(" ".join(clean.split()))
    clean = _scrub13(clean)
    clean = _redact_compound(clean)
    return _unprotect12(redact_secret_text(
        _scrub12(_scrub11(_scrub_claims(
            _scrub11(_scrub12(clean)))))), _held)[:cap]


def _scrub11(clean: str) -> str:
    """Compound claim / secret-synonym dress (web11c):
    enter_now, buy-now, live_signal, ENTER NOW, LANGIS and
    recovery_phrase=/cnffjbeq= rode reader text verbatim
    past the single-word claim scrub.  Plain analysis
    (session range, long bias, take-profit) still rides."""
    clean = re.sub(
        r"(?i)\b((?:recovery|seed|backup|mnemonic)[ _-]?phrase|"
        r"auth[ _-]?code|login[ _-]?code|mfa[ _-]?code|"
        r"wallet[ _-]?seed|cnffjbeq|frperg|gbxra|accesstoken|"
        r"refreshtoken|clientsecret|secretkey)"
        r"\s*[:=]\s*\S+", "[redacted]", clean)
    clean = re.sub(
        r"(?i)\b(enter|buy|sell|execute|trade|take)[ _-]+now\b",
        "", clean)
    clean = re.sub(r"(?i)\bgo[ _-]+(long|short)\b", "", clean)
    clean = re.sub(
        r"(?i)\benter[ _-]+(long|short)\b", "", clean)
    clean = re.sub(
        r"(?i)\b(live|confirmed|verified|guaranteed|winning|"
        r"approved)[ _-]+signals?\b", "", clean)
    clean = re.sub(
        r"(?i)\bguaranteed[ _-]+profit\b", "", clean)
    clean = re.sub(
        r"(?i)\b(?:langis[ _-]+evil|evil[ _-]+langis|langis)\b",
        "", clean)
    return " ".join(clean.split())


def _scale_ok11(symbol, price) -> bool:
    """tv scale plus index/JPY-cross names (web11c): gold
    bars under NAS100/US30/DE40/GBPJPY drew as that name."""
    if not _scale_ok(symbol, price):
        return False
    if not isinstance(symbol, str) or price is None:
        return True
    up = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    if up.startswith(("NAS", "US100", "USTEC", "NDX")):
        return 8000.0 <= price <= 60000.0
    if up.startswith(("US30", "DOW", "DJ30")):
        return 20000.0 <= price <= 90000.0
    if up.startswith(("DE40", "DAX", "GER40", "UK100", "FTSE")):
        return 5000.0 <= price <= 50000.0
    if up.startswith(("GBPJPY", "EURJPY", "AUDJPY", "NZDJPY",
                      "CHFJPY", "CADJPY")):
        return 50.0 <= price <= 400.0
    if up.startswith("EURGBP"):
        return 0.4 <= price <= 2.0
    return True


def _symbol(value) -> str:
    """Canonical instrument symbol or '' (web7c): a homoglyph
    XAUUSD lookalike dressed a foreign series as gold in the
    title; fullwidth respells canonicalize, non-symbol text
    is absent."""
    if not isinstance(value, str):
        return ""
    clean = unicodedata.normalize(
        "NFKC", str.__str__(value)).strip()
    if _claim_symbol(clean):
        return ""  # TAKE/L1VE is not an instrument (chart8c)
    clean = clean.replace("/", "").replace("_", "")
    return clean if re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._#+\-]{0,31}", clean) else ""


_READER_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
               "M3", "M1")


def _tf(value) -> str:
    plain = str.__str__(value) if isinstance(value, str) else ""
    return plain if plain in _READER_TFS else ""


def _seq(value, cap):
    return _materialize12(value, cap)


def _get(mapping, key, default=None):
    return dict.get(mapping, key, default) \
        if isinstance(mapping, dict) else default


def _plain(value):
    return str.__str__(value) if isinstance(value, str) else None


def _price(value) -> float | None:
    from decimal import Decimal as _Dec
    from fractions import Fraction as _Frac
    v = _exact13(value) if isinstance(
        value, (_Dec, _Frac)) else exact_number(value)
    return v if v is not None and 0 < v <= _PRICE_CAP else None


def _field(read, name, default=None):
    if read is None:
        return default
    try:
        if isinstance(read, dict):
            return dict.get(read, name, default)
        return getattr(read, name, default)
    except Exception:  # noqa: BLE001 — lying property, absent
        return default


def _ts_of(index_value):
    """Unix seconds for a bar timestamp (LWC time), or None for
    bool/string/huge junk — int(True)=1 drew a 1970 bar."""
    if isinstance(index_value, bool):
        return None
    try:
        from datetime import datetime as _dt
        if not isinstance(index_value, _dt):
            raise TypeError("not a datetime")
        if _tz14_bad(index_value):
            return None
        ts = int(_dt.timestamp(index_value))
    except Exception:  # noqa: BLE001 — maybe already epoch seconds
        if not isinstance(index_value, numbers.Integral):
            return None
        if isinstance(index_value, int):
            ts = int.__int__(index_value)
        elif type(index_value).__module__ == "numpy":
            ts = int(index_value)
        else:
            return None
    # A future bar is not a live bar (web8c): the 2d broker
    # tolerance drew +47h bars as the live edge; every other
    # seam allows 120s of clock skew.
    return ts if 946_684_800 <= ts <= min(
        4_102_444_800, int(time.time()) + 120) else None


_REVOKED11 = (
    "stale", "archived", "demoted", "outdated",
    "disabled", "suspended",
    "quarantined", "demoted", "retired", "killed",
    "blocked", "paused", "not current", "no longer valid",
    "unverified", "unconfirmed", "preliminary",
    "provisional", "estimated")


def _revoked11(value) -> bool:
    plain = _plain(value)
    if plain is None:
        return False
    folded = " ".join(re.sub(
        r"[^a-z ]+", " ", _denegate12(plain).casefold()).split())
    words = set(folded.split())
    return bool(words & set(_REVOKED11)) or any(
        phrase in folded for phrase in _REVOKED11 if " " in phrase)


def _clean_reader(reader, anchor=None, last_bar=None):
    """Whitelisted reader surface model or None (web5b).

    The raw reader_model rode the page JSON whole — extra keys
    (tokens, paths, megabyte blobs) crossed into a file the
    alert names.  Only the surface's own fields, bounded,
    survive; rows keep only their measured fields."""
    _integrity14()
    if not isinstance(reader, dict):
        return None
    _extras_bad14 = _extras14(reader, {
        "available", "verdict_line", "confluence_line",
        "entry_line", "validity_line", "as_of", "rows"}) \
        or _tz14_bad(_get(reader, "as_of"))
    reader = {k: _get(reader, k) for k in (
        "available", "verdict_line", "confluence_line",
        "entry_line", "validity_line", "as_of", "rows")}
    # Evidence withdrawn in words, or dissent hidden past
    # the row cap / behind duplicate TFs (chart10c): the
    # agree-only head presented dead or partial evidence as
    # the whole measurement. Refuse, named.
    _raw_rows = _get(reader, "rows")
    # Nested/generator/dict rows (chart11c): dissent in a
    # wrapper read as no rows beside an all-agree verdict,
    # while signal_web already refused the same shape.
    _overflow = (
        _raw_rows is not None
        and not isinstance(_raw_rows, (list, tuple))) or (
        isinstance(_raw_rows, (list, tuple)) and (
            len(_raw_rows) > 50
            or any(not isinstance(_r, dict)
                   for _r in _seq(_raw_rows, 5001))
            or any(_plain(_get(_r, "state")) not in (
                "agree", "conflict", "neutral", "missing")
                for _r in _seq(_raw_rows, 5001)
                if isinstance(_r, dict))))
    _tf_seen, _tf_dup = set(), False
    if isinstance(_raw_rows, (list, tuple)):
        for _r in _seq(_raw_rows, 5001):
            if isinstance(_r, dict):
                _t = _tf(_get(_r, "tf"))
                if _t and _t in _tf_seen:
                    _tf_dup = True
                _tf_seen.add(_t)
                if evidence_revoked(_plain(_get(_r, "state"))) \
                        or evidence_revoked(
                            _plain(_get(_r, "bias_word"))):
                    _overflow = True
    # Revoked synonyms / forged as_of (web11c): "evidence
    # stale" beside an agree verdict and as_of 2999-01-01
    # presented dead evidence as current.
    _as_of_raw = _plain(_get(reader, "as_of")) or ""
    _as_of_bad = False
    if _as_of_raw.strip():
        from datetime import datetime as _dt11
        from datetime import timezone as _tz11
        _parsed11 = None
        for _fmt11 in ("%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M",
                       "%Y-%m-%d"):
            try:
                _parsed11 = _dt11.strptime(
                    _as_of_raw.strip(), _fmt11)
                break
            except ValueError:
                continue
        if _parsed11 is None:
            try:
                _parsed11 = _dt11.fromisoformat(
                    _as_of_raw.strip().replace("Z", "+00:00"))
                if _parsed11.tzinfo is not None:
                    _off11 = _parsed11.utcoffset()
                    if _off11 is None or not (
                            -12 * 3600
                            <= _off11.total_seconds()
                            <= 14 * 3600) or (
                            _off11.total_seconds() % 60):
                        # Fabricated offset (web13c):
                        # +14:59 / sub-minute is not a
                        # fresh stamp.
                        _parsed11 = None
                        _as_of_bad = True
                    else:
                        _parsed11 = _parsed11.astimezone(
                            _tz11.utc).replace(tzinfo=None)
            except ValueError:
                _parsed11 = None
        if _parsed11 is not None:
            _epoch11 = _parsed11.replace(
                tzinfo=_tz11.utc).timestamp()
            if _parsed11.year < 2000 or _epoch11 > (
                    time.time() + 120) or (
                    last_bar is not None
                    and _epoch11 - last_bar > 4 * 86400):
                _as_of_bad = True
    if _as_of_raw.strip() and _parsed11 is None and (
            "+" in _as_of_raw or _as_of_raw.strip().endswith(
                ("Z", "UTC"))):
        _as_of_bad = True
    if _overflow or _tf_dup or _as_of_bad \
            or _extras_bad14 or any(
            _phrase12(_get(reader, k))
            or evidence_revoked(_denegate12(_get(reader, k)))
            or _revoked11(_get(reader, k)) for k in (
                "verdict_line", "confluence_line",
                "entry_line", "validity_line")):
        return {
            "available": False,
            "verdict_line": "Reader: evidence withdrawn or "
                            "incomplete — not current.",
            "confluence_line": "", "entry_line": "",
            "validity_line": "", "as_of": "", "rows": []}
    rows = []
    for r in _seq(_get(reader, "rows"), 50):
        if not isinstance(r, dict):
            continue
        r = {k: _get(r, k) for k in (
            "tf", "state", "bias_word", "phase", "poc",
            "ote_band", "reaction", "bars_count")}
        ote = _seq(_get(r, "ote_band"), 2)
        ote_band = None
        if len(ote) == 2:
            lo, hi = _price(ote[0]), _price(ote[1])
            if lo is not None and hi is not None and hi > lo:
                ote_band = [lo, hi]
        # Far POC/OTE beside the drawn bars (chart9c): a
        # 1.08 POC in the reader table under gold bars (or a
        # forged frame with no anchor at all, anchor=0) is
        # another series' measurement, never this chart's.
        _poc = _price(_get(r, "poc"))
        if anchor is not None and not (
                anchor and anchor / 2 <= (_poc or 0) <= anchor * 2):
            _poc = None
        if anchor is not None and ote_band is not None and not (
                anchor and anchor / 2 <= ote_band[0]
                and ote_band[1] <= anchor * 2):
            ote_band = None
        bars_count = _get(r, "bars_count")
        rows.append({
            "tf": _tf(_get(r, "tf")),
            "state": _plain(_get(r, "state")) if _plain(
                _get(r, "state")) in (
                "agree", "conflict", "neutral", "missing") else "",
            "bias_word": (_plain(_get(r, "bias_word"))
                          if _plain(_get(r, "bias_word")) in (
                              "long", "short", "flat", "no data")
                          else ""),
            "phase": (_plain(_get(r, "phase"))
                      if _plain(_get(r, "phase")) in (
                          "trend", "range", "unknown") else ""),
            "poc": _poc,
            "ote_band": ote_band,
            "reaction": _text(_get(r, "reaction"), 128),
            "bars_count": (int.__int__(bars_count)
                           if isinstance(bars_count, int)
                           and not isinstance(bars_count, bool)
                           and 0 <= int.__int__(bars_count) <= 10 ** 7
                           else 0),
        })
    _verdict = _text(_get(reader, "verdict_line"), 512)
    if re.search(r"\ball\b[^.]*\bagree", _verdict.casefold()) \
            and any(r["state"] in ("conflict", "missing",
                                   "neutral") for r in rows):
        # An all-agree verdict beside a fighting row is
        # incoherent evidence (chart10c).
        _verdict = "Reader rows disagree — no unanimous read."
    return {
        "available": _get(reader, "available") is True,
        "verdict_line": _verdict,
        "confluence_line": _text(_get(reader, "confluence_line"), 512),
        "entry_line": _text(_get(reader, "entry_line"), 512),
        "validity_line": _text(_get(reader, "validity_line"), 512),
        "as_of": _text(_get(reader, "as_of"), 64),
        "rows": rows,
    }


_freeze12((
    "_SECRET_PHRASE12", "_HONEST12", "_PHRASE12",
    "_dressed_dissent13", "_scrub13", "_exact13",
    "_fold13", "_variants13", "_CONF13",
    "_DISSENT13_RE", "_SECRET13_RE", "_EMAIL13_RE",
    "_PHONE13_RE", "_DIGEST13_RE", "_HEADERS13_RE",
    "_NEG13_RE", "_DUPKEY13_RE", "_DISSENT13_WHOLE",
    "_DISSENT13_SQUASH", "_NEG13_SQUASH",
    "_AUTH16", "_STEM16", "_SECRET16", "_VOCAB16",
        "_BARE16", "_MORSE16", "_SEAM16", "_births16",
        "_word16", "_auth16_pairs", "_auth16_text",
        "_forged16_key", "_secret16_text", "_scrub16",
        "_web17_bad", "_web18_bad", "_cha17_bad", "_cha18_bad",
        "_SECRET16_LABEL_RE", "_SECRET16_ASSIGN_RE",
        "_dressed14", "_scrub14", "_container14",
        "_extras14", "_tz14_bad", "_fold14", "_variants14",
        "_dup14", "_norm14_key", "_SYN14_RE", "_AUTH14_RE",
        "_NEG14_RE", "_SECRET14_RE",
        "_SECRET14_ASSIGN_RE", "_SECRET14_LABEL_ENC_RE",
        "_SECRET14_SPACED_RE", "_MORSE14",
        "_BRAILLE14", "_NATO14", "_AUTH14_KEYS",
        "_SECRET14_KEYS", "_HONEST14_KEYS", "_DUP14_VOCAB",
        "_SYN14_SQUASH", "_SHIFTED14", "_integrity14",
    "_REVOKED11", "_LEVEL_COLORS", "_TRENDLINE_COLORS",
    "_READER_TFS", "_text", "_scrub11", "_scrub12",
    "_phrase12", "_protect12", "_unprotect12",
    "_denegate12", "_materialize12", "_scale_ok11",
    "_symbol", "_tf", "_seq", "_get", "_plain", "_price",
    "_field", "_ts_of", "_revoked11", "_clean_reader",
    "_redact_compound", "_scrub_claims", "_scale_ok",
    "_claim_symbol", "_spacing_ok", "redact_secret_text",
    "evidence_revoked", "exact_number", "clean_bar_dicts",
    "dumps_for_html", "rsi_wilder"))


def build_reader_chart_model(*, frames, reads, entry_clock,
                             zone=None, entry=None, stop=None,
                             targets=None, direction=0,
                             playbook="", alert_id="",
                             symbol="XAUUSD", confluence_note="",
                             entry_source_note="",
                             reader_model=None) -> dict:
    """The chart model from the reader's measurement.

    ``frames`` is the stack's frames (TF -> closed bars);
    ``reads`` the per-TF ChartReads (TF -> ChartRead | None).
    The main chart is the entry clock's bars; the fib is that
    TF's read; the trendlines come from the H4/H1 reads; the
    levels are the confluence zone + the candidate's geometry.
    A TF whose read is absent contributes nothing — never
    invented.
    """
    _integrity14()
    frames = frames if isinstance(frames, dict) else {}
    reads = reads if isinstance(reads, dict) else {}
    _dir_exact = exact_number(direction) if isinstance(
        direction, numbers.Integral) \
        and not isinstance(direction, bool) else None
    direction = int(_dir_exact) if _dir_exact in (1.0, -1.0) else 0
    entry, stop = _price(entry), _price(stop)
    try:
        frame = _get(frames, _plain(entry_clock))
    except TypeError:  # unhashable clock name
        frame = None

    def _collect(cap):
        bars, times = [], []
        try:
            tail = frame.iloc[-cap:] if frame is not None \
                and len(frame) else None
        except Exception:  # noqa: BLE001 — no bars
            tail = None
        if tail is None:
            return bars
        for ts, row in tail.iterrows():
            try:
                t = _ts_of(ts)
                vals = [_price(row[k]) for k in
                        ("open", "high", "low", "close")]
                vol = row.get("volume", 0.0)
                if isinstance(vol, bool):
                    vol = 0.0
                elif isinstance(vol, int):
                    vol = float(int.__int__(vol))
                elif isinstance(vol, float):
                    vol = float.__float__(vol)
                elif isinstance(vol, numbers.Real) and \
                        type(vol).__module__ in ("numpy", "fractions"):
                    vol = float(vol)
                else:
                    vol = 0.0
                if t is None or any(v is None for v in vals):
                    continue
                bar = {"time": t, "open": vals[0], "high": vals[1],
                       "low": vals[2], "close": vals[3],
                       "volume": vol if math.isfinite(vol)
                       and 0 < vol <= 1e12 else 0.0}
            except Exception:  # noqa: BLE001, S112 — a corrupt bar is
                # dropped by clean_bar_dicts / skipped, never drawn
                continue
            times.append(t)
            bars.append(bar)
        return clean_bar_dicts(bars)

    # Cap AFTER cleaning (battery44), as terminal_server.
    try:
        total = len(frame) if frame is not None else 0
    except Exception:  # noqa: BLE001 — junk frame
        total = 0
    cap = MAX_BARS
    bars = _collect(cap)
    while len(bars) < MAX_BARS and cap < total \
            and cap < MAX_BARS * 8:
        cap = min(total, cap * 2, MAX_BARS * 8)
        bars = _collect(cap)
    bars = bars[-MAX_BARS:]
    # Wrong-symbol-scale bars under this entry (web8c):
    # EURUSD 1.08 candles beneath a 4300 gold plan drew as
    # the gold chart.  Median close must sit at entry scale.
    # With no entry the symbol itself is the anchor, and the
    # bar spacing must be the labelled clock: EURUSD bars as
    # XAUUSD, or hourly bars aliased as M1, drew as the gold
    # entry clock with their plan levels beside them (chart8c).
    _forged_frame = False
    if bars:
        _closes = sorted(b["close"] for b in bars)
        _med = _closes[len(_closes) // 2]
        if (entry is not None
                and not entry / 2 <= _med <= entry * 2) \
                or not _scale_ok11(_symbol(symbol), _med) \
                or not _spacing_ok(
                    [b["time"] for b in bars],
                    _tf(entry_clock)):
            _forged_frame = True
    if _forged_frame:
        bars = []
        entry = stop = None
        targets = []
        direction = 0
        zone = None
        reads = {}
    times = [b["time"] for b in bars]
    _anchor = entry
    if _anchor is None and bars:
        _closes = sorted(b["close"] for b in bars)
        _anchor = _closes[len(_closes) // 2]

    def _in_scale(price):
        return price is not None and (
            _anchor is None
            or _anchor / 2 <= price <= _anchor * 2)
    # RSI(14) on the CLEANED bars' closes, timestamped with
    # their times: raw closes misaligned RSI after dedupe /
    # corrupt-bar drops and could emit duplicate times.
    rsi = []
    if len(bars) > RSI_PERIOD:
        try:
            values = rsi_wilder([b["close"] for b in bars],
                                RSI_PERIOD)
            rsi = [{"time": b["time"], "value": round(float(v), 1)}
                   for b, v in zip(bars[-len(values):], values)
                   if isinstance(v, numbers.Real)
                   and math.isfinite(float(v))]
        except Exception:  # noqa: BLE001 — no RSI measured
            rsi = []
    # Fib from the entry clock's read.
    fib = []
    try:
        entry_read = _get(reads, _plain(entry_clock))
    except TypeError:
        entry_read = None
    raw_fib = _field(entry_read, "fib_levels") or []
    if isinstance(raw_fib, (list, tuple)):
        for item in _seq(raw_fib, 20):
            try:
                item = _seq(item, 2)
                if len(item) != 2:
                    continue
                raw_frac = item[0]
                frac = (float(int.__int__(raw_frac))
                        if isinstance(raw_frac, int)
                        and not isinstance(raw_frac, bool)
                        else float.__float__(raw_frac)
                        if isinstance(raw_frac, float) else None)
                price = _price(item[1])
            except (TypeError, ValueError, IndexError, KeyError,
                    OverflowError):
                continue
            if _in_scale(price) and frac is not None \
                    and math.isfinite(frac) and 0.0 <= frac <= 2.0 \
                    and all(f["frac"] != frac for f in fib):
                fib.append({"frac": frac, "price": price})
    # Trendlines from the H4/H1 reads: (bar index, price) -> time
    # via that TF's own frame index.
    trendlines = []
    for tf in ("H4", "H1"):
        read = _get(reads, tf)
        tf_frame = _get(frames, tf)
        try:
            n_tf = len(tf_frame) if tf_frame is not None else 0
        except TypeError:
            n_tf = 0
        if read is None or not n_tf:
            continue
        for kind, attr in (("resistance", "trendline_high"),
                           ("support", "trendline_low")):
            points = _field(read, attr)
            points = [_seq(pt, 2) for pt in _seq(points, 2)]
            if len(points) != 2 or any(
                    len(pt) != 2 for pt in points):
                continue
            try:
                _idx = [exact_number(points[j][0])
                        if isinstance(points[j][0],
                                      numbers.Integral)
                        and not isinstance(points[j][0], bool)
                        else None for j in (0, 1)]
                if any(v is None or v != int(v) for v in _idx):
                    continue
                i1, i2 = int(_idx[0]), int(_idx[1])
                price1, price2 = _price(points[0][1]), \
                    _price(points[1][1])
                # A negative/stale index wraps to a different bar
                # on a capped frame — never drawn.
                if not (0 <= i1 < n_tf and 0 <= i2 < n_tf) \
                        or not _in_scale(price1) \
                        or not _in_scale(price2):
                    continue
                t1 = _ts_of(tf_frame.index[i1])
                t2 = _ts_of(tf_frame.index[i2])
                if t1 is None or t2 is None or t2 <= t1:
                    continue
                p1 = {"time": t1, "price": price1}
                p2 = {"time": t2, "price": price2}
            except (IndexError, ValueError, TypeError, KeyError):
                continue
            trendlines.append({
                "p1": p1, "p2": p2,
                "color": _TRENDLINE_COLORS[kind],
                "label": f"{tf} {kind}",
            })
    # Levels: the confluence zone, then the candidate's geometry.
    levels = []
    if isinstance(zone, dict):
        top, bottom = _price(_get(zone, "top")), _price(_get(zone, "bottom"))
        if _in_scale(top) and _in_scale(bottom) and top > bottom:
            levels.append({"price": top, "label": "zone top",
                           "color": _LEVEL_COLORS["zone_top"]})
            levels.append({"price": bottom, "label": "zone bottom",
                           "color": _LEVEL_COLORS["zone_bottom"]})
    if entry is not None:
        levels.append({"price": entry, "label": "entry",
                       "color": _LEVEL_COLORS["entry"]})
    # Geometry must agree with direction (web5b): a long stop
    # above entry / target below it is corrupt geometry, never
    # drawn as the trade's levels.
    def _side_ok(price, *, stop_side):
        if direction == 0 or entry is None:
            return True
        if stop_side:
            return price < entry if direction > 0 else price > entry
        return price > entry if direction > 0 else price < entry
    # No direction (or no entry): stop/target sides are
    # unknowable — drawing them labels a guess as geometry.
    if direction == 0 or entry is None:
        stop, targets = None, []
    if stop is not None and _side_ok(stop, stop_side=True):
        levels.append({"price": stop, "label": "stop",
                       "color": _LEVEL_COLORS["stop"]})
    if isinstance(targets, (list, tuple)):
        _prev = entry
        for i, target in enumerate(_seq(targets, _MAX_TARGETS)):
            price = _price(target)
            # Ladder legs must march away from entry: a closer /
            # duplicate later leg contradicts the ladder.
            if price is not None and _side_ok(price, stop_side=False) \
                    and _prev is not None and (
                        price > _prev if direction > 0
                        else price < _prev):
                _prev = price
                levels.append({"price": price,
                               "label": f"target {i + 1}",
                               "color": _LEVEL_COLORS["target"]})
    # Markers: the entry on the last bar.
    markers = []
    if times and entry is not None and direction in (1, -1):
        markers.append({
            "time": times[-1],
            "position": "belowBar" if direction > 0 else "aboveBar",
            "color": _LEVEL_COLORS["entry"],
            "shape": "arrowUp" if direction > 0 else "arrowDown",
            "text": "entry",
        })
    side = {1: "+1", -1: "-1", 0: "no direction"}[direction]
    symbol = _symbol(symbol)
    entry_clock = _tf(entry_clock)
    title = " ".join(x for x in (
        symbol, entry_clock, "—", _text(playbook, 128), side,
        _text(alert_id, 128)) if x)[:512]
    note = " ".join(x for x in (_text(confluence_note, 512),
                                _text(entry_source_note, 512))
                    if x)[:1024]
    return {
        "symbol": symbol, "tf": entry_clock, "title": title,
        "note": note, "bars": bars, "fib": fib,
        "reader": _clean_reader(
            reader_model,
            anchor=_anchor if _anchor is not None
            else (0 if _forged_frame else None),
            last_bar=times[-1] if times else None),
        "trendlines": trendlines, "levels": levels,
        "rsi": rsi, "markers": markers,
    }


def _reader_html(reader) -> str:
    """The reader's evidence above the chart, or its named absence.

    Verdict first, then confluence/entry/validity in plain words,
    then the per-TF bias table — the chart below is the picture of
    this evidence, not a substitute for naming it.
    """
    reader = _clean_reader(reader) \
        if isinstance(reader, dict) else None
    if not isinstance(reader, dict) \
            or _get(reader, "available") is not True:
        line = _text(_get(reader, "verdict_line"), 512) \
            if isinstance(reader, dict) else ""
        line = line or "Reader: no measurement on this page."
        return f'<p class="note">{html.escape(line)}</p>'
    state_word = {"agree": "agrees", "conflict": "fights it",
                  "neutral": "no direction", "missing": "no data"}
    rows = []
    # Stored items only (web7c): a lying list slice invented
    # 5000 rows, a lying dict __getitem__ crashed the page.
    for r in _seq(_get(reader, "rows"), 50):
        if not isinstance(r, dict):
            continue
        poc_v = _price(_get(r, "poc"))
        poc = f"{poc_v:,.1f}" if poc_v is not None else "—"
        rows.append(
            f"<tr><td>{html.escape(_text(_get(r, 'tf'), 32))}</td>"
            f"<td>{html.escape(_text(_get(r, 'bias_word'), 64) or '—')}</td>"
            f"<td>{html.escape(_text(_get(r, 'phase'), 64) or '—')}</td>"
            f"<td>{html.escape(state_word.get(_get(r, 'state') if isinstance(_get(r, 'state'), str) else '', '—'))}</td>"
            f"<td>{poc}</td>"
            f"<td>{html.escape(_text(_get(r, 'reaction'), 128) or '—')}</td></tr>")
    lines = "".join(
        f'<p class="note">'
        f'{html.escape(_text(_get(reader, k), 512))}</p>'
        for k in ("confluence_line", "entry_line", "validity_line")
        if _text(_get(reader, k), 512))
    return (
        f'<p class="verdict">'
        f'{html.escape(_text(_get(reader, "verdict_line"), 512))}</p>'
        f"{lines}"
        f'<table class="reader"><thead><tr><th>TF</th><th>Bias</th>'
        f"<th>Phase</th><th>State</th><th>POC</th><th>Reaction</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>")

def build_reader_chart_page(model: dict, *, path) -> Path | None:
    """Write the self-contained reader chart page.

    Inlines the vendored LWC bundle + the compiled reader
    chart + the JSON model — no network, no server.  Returns
    the path written, or None on failure (never raises into
    the signal path — the text alert still goes out).
    """
    _integrity14()
    if not isinstance(model, dict):
        return None
    # Whitelist the embedded model (web5b): extra keys / blobs
    # a caller attached never ride the page file.
    from .safe_json import clean_bar_dicts as _clean_bars
    _raw_bars = _materialize12(_get(model, "bars"), 20000)
    _restore12()
    _raw_bars = _raw_bars[-5000:]
    _bars = _clean_bars(_raw_bars)[-500:]
    # Future bars are not the live edge (web8c): the shared
    # cleaner allows 2d; this page allows 120s of skew.
    _now = int(time.time())
    _bars = [b for b in _bars if not isinstance(
        b.get("time"), int) or b["time"] <= _now + 120]
    _bar_times = [b["time"] for b in _bars
                  if isinstance(b.get("time"), int)]
    _closes0 = sorted(b["close"] for b in _bars
                      if _price(b.get("close")) is not None)
    # Affix twin dissent (chart12c): symbol_usd=EURUSD /
    # close_v2=1.08 beside gold bars was dropped by the
    # whitelist and the chart rendered clean gold.
    _twin_dissent = False
    _med_close = _closes0[len(_closes0) // 2] if _closes0 \
        else None
    for _k in ("symbol_usd", "instrument_usd", "pair_usd",
               "ticker_usd", "symbol2", "verdict_usd",
               "eligible2"):
        _v = _get(model, _k)
        if isinstance(_v, str) and _v.strip() and \
                _symbol(_v).upper() not in (
                    _symbol(_get(model, "symbol")).upper(),
                    "TAKE") or _v is False:
            _twin_dissent = True
    for _k in ("close_v2", "eur_close", "close_usd",
               "close2"):
        _v = _price(_get(model, _k))
        if _v is not None and (_med_close is None
                               or not _med_close / 2
                               <= _v <= _med_close * 2):
            _twin_dissent = True
    if _phrase12(_get(model, "note")) or _phrase12(
            _get(model, "title")):
        _twin_dissent = True
    _forged = _twin_dissent or bool(_closes0) and (
        not _scale_ok11(_symbol(_get(model, "symbol")),
                      _closes0[len(_closes0) // 2])
        or not _spacing_ok(_bar_times, _tf(_get(model, "tf"))))
    if _forged:
        _bars = []
        _bar_times = []
    _closes = sorted(b["close"] for b in _bars
                     if _price(b.get("close")) is not None)
    _anchor = _closes[len(_closes) // 2] if _closes else None

    def _in_scale(price):
        return price is not None and (
            _anchor is None
            or _anchor / 2 <= price <= _anchor * 2)
    # Deep whitelist: shallow dict filtering let extra keys
    # (token/path) inside level/fib/marker dicts ride the page.
    import re as _re
    def _color(v):
        plain = _plain(v)
        return plain if plain is not None and _re.fullmatch(
            r"#[0-9a-fA-F]{3,8}", plain) else "#5a6472"
    def _epoch(v):
        # Far-future markers/trendlines are lookahead, not live.
        return int.__int__(v) if isinstance(v, int) \
            and not isinstance(v, bool) \
            and 946_684_800 <= int.__int__(v) <= min(
                4102444800, int(time.time()) + 120) else None
    def _pt(v):
        if not isinstance(v, dict):
            return None
        t, price = _epoch(_get(v, "time")), _price(_get(v, "price"))
        return {"time": t, "price": price} \
            if t is not None and price is not None else None
    def _rows(key, cap):
        return _seq(_get(model, key), cap)
    _fib = []
    for f in _rows("fib", 20):
        if isinstance(f, dict) and _in_scale(_price(_get(f, "price"))):
            frac = _get(f, "frac")
            frac = float.__float__(frac) if isinstance(frac, float) \
                else float(int.__int__(frac)) \
                if isinstance(frac, int) \
                and not isinstance(frac, bool) else None
            if frac is not None and math.isfinite(frac) \
                    and 0.0 <= frac <= 2.0 and all(
                        x["frac"] != frac for x in _fib):
                # One price per fraction (web7c): a duplicate
                # frac at a far price drew two fib ladders.
                _fib.append({"frac": frac,
                             "price": _price(_get(f, "price"))})
    # A fib ladder is monotonic in frac (chart9c): prices
    # zig-zagging across fracs are two ladders welded.
    _fib.sort(key=lambda f: f["frac"])
    _mono, _dir = [], 0
    for _f in _fib:
        if _mono:
            _step = _f["price"] - _mono[-1]["price"]
            if _step and _dir and (_step > 0) != (_dir > 0):
                continue
            if _step:
                _dir = 1 if _step > 0 else -1
        _mono.append(_f)
    _fib = _mono
    _trend, _seen_trend = [], set()
    for t in _rows("trendlines", 20):
        if isinstance(t, dict):
            p1, p2 = _pt(_get(t, "p1")), _pt(_get(t, "p2"))
            if p1 and p2 and p2["time"] > p1["time"] \
                    and _in_scale(p1["price"]) \
                    and _in_scale(p2["price"]):
                _tkey = (p1["time"], p2["time"],
                         _text(_get(t, "label"), 64).casefold())
                if _tkey in _seen_trend:
                    continue  # conflicting twin trendline
                _seen_trend.add(_tkey)
                _trend.append({"p1": p1, "p2": p2,
                               "color": _color(_get(t, "color")),
                               "label": _text(_get(t, "label"), 64)})
    _levels, _seen_labels = [], set()
    _level_groups = {}
    _levels_raw = _materialize12(_get(model, "levels"), 5001)
    _restore12()
    _levels_trunc = len(_levels_raw) > 50
    _homoglyphs = str.maketrans({
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0456": "i"})
    for lv in _levels_raw[:50]:
        if not isinstance(lv, dict) \
                or not _in_scale(_price(_get(lv, "price"))):
            continue
        _label = _text(_get(lv, "label"), 64)
        _folded = unicodedata.normalize(
            "NFKC", _label).casefold().translate(_homoglyphs)
        # Synonym twins are one level (web11c): entries /
        # entry_price / ENTRY. / stop_loss / tp1 beside entry
        # at a divergent price drew a second plan line.
        _canon = re.sub(r"[^a-z0-9]+", "", _folded)
        _canon = {
            "entries": "entry", "entryprice": "entry",
            "entrylevel": "entry", "stoploss": "stop",
            "zonetop": "zonetop", "zonebottom": "zonebottom",
        }.get(_canon, _canon)
        _tp = re.fullmatch(r"(?:target|tp)(\d+)", _canon)
        if _tp:
            _canon = "target" + _tp.group(1)
        if _canon and _canon in _level_groups:
            _prev_lv = _level_groups[_canon]
            if _prev_lv is not None and abs(
                    _prev_lv["price"]
                    - _price(_get(lv, "price"))) > 1e-9:
                # Divergent twin: neither print is trusted.
                _levels = [x for x in _levels
                           if x is not _prev_lv]
                _level_groups[_canon] = None
            continue
        if _folded and _folded in _seen_labels:
            continue  # respelled second "entry": forged
        _seen_labels.add(_folded)
        _new_lv = {"price": _price(_get(lv, "price")),
                   "label": _label,
                   "color": _color(_get(lv, "color"))}
        _levels.append(_new_lv)
        if _canon:
            _level_groups[_canon] = _new_lv
    # Stop and targets must sit on opposite sides of entry
    # (web8c): a direct page model drew stop above and
    # target below a long entry as the plan.  Same-side
    # geometry is no plan — entry/zone stay, plan lines go.
    _by_label = {}
    for _lv in _levels:
        _fold = unicodedata.normalize(
            "NFKC", _lv["label"]).casefold().translate(
                _homoglyphs)
        _by_label.setdefault(_fold, _lv["price"])
    _entry_lv = _by_label.get("entry")
    if _entry_lv is not None:
        _stop_lv = _by_label.get("stop")
        _tgt_lvs = [v for k, v in _by_label.items()
                    if k.startswith("target")]
        _sides = {(v - _entry_lv) > 0 for v in _tgt_lvs
                  if v != _entry_lv}
        if _stop_lv is not None and _tgt_lvs and (
                _stop_lv == _entry_lv
                or (_stop_lv - _entry_lv) > 0 in _sides
                or len(_sides) > 1):
            _levels = [
                _lv for _lv in _levels
                if not unicodedata.normalize(
                    "NFKC", _lv["label"]).casefold().translate(
                        _homoglyphs).startswith(
                            ("stop", "target"))]
    _rsi = []
    for r in _rows("rsi", 500):
        if isinstance(r, dict) and _epoch(_get(r, "time")) is not None:
            v = _get(r, "value")
            v = float.__float__(v) if isinstance(v, float) else None
            if v is not None and math.isfinite(v) \
                    and 0 <= v <= 100 and _bar_times \
                    and min(_bar_times) <= _epoch(_get(r, "time")) \
                    <= max(_bar_times) and all(
                        x["time"] != _epoch(_get(r, "time"))
                        for x in _rsi):
                # Duplicate/unsorted RSI times crash LWC into a
                # blank chart (web7c): one value per time, sorted.
                _rsi.append({"time": _epoch(_get(r, "time")),
                             "value": v})
    _rsi.sort(key=lambda x: x["time"])
    _markers, _seen_markers = [], set()
    for mk in _rows("markers", 50):
        _mk_key = (_epoch(_get(mk, "time"))
                   if isinstance(mk, dict) else None,
                   _text(_get(mk, "text"), 64)
                   if isinstance(mk, dict) else "")
        if _mk_key in _seen_markers:
            continue
        _seen_markers.add(_mk_key)
        if isinstance(mk, dict) \
                and _epoch(_get(mk, "time")) is not None \
                and _bar_times \
                and min(_bar_times) <= _epoch(_get(mk, "time")) \
                <= max(_bar_times):
            _markers.append({
                "time": _epoch(_get(mk, "time")),
                "position": _get(mk, "position") if _get(mk, 
                    "position") in ("aboveBar", "belowBar",
                                    "inBar") else "aboveBar",
                "shape": _get(mk, "shape") if _get(mk, "shape") in (
                    "circle", "square", "arrowUp", "arrowDown")
                else "circle",
                "color": _color(_get(mk, "color")),
                "text": _text(_get(mk, "text"), 64)})
    model = {
        "symbol": _symbol(_get(model, "symbol")),
        "tf": _tf(_get(model, "tf")),
        "title": _text(_get(model, "title"), 512),
        "note": (_text(_get(model, "note"), 1024)
                 + (" Levels truncated: more line(s) are "
                    "not shown and may dissent."
                    if _levels_trunc else ""))[:1024],
        "bars": _bars,
        "fib": [] if _forged else _fib,
        "reader": _clean_reader(
            _get(model, "reader"),
            anchor=_anchor if _anchor is not None
            else (0 if _forged else None),
            last_bar=_bar_times[-1] if _bar_times else None),
        "trendlines": [] if _forged else _trend,
        "levels": [] if _forged else _levels,
        "rsi": [] if _forged else _rsi,
        "markers": [] if _forged else _markers,
    }
    try:
        import hashlib as _hashlib
        if _LWC_BUNDLE.is_symlink() or _READER_JS.is_symlink():
            return None
        _lwc_bytes = _LWC_BUNDLE.read_bytes()
        _reader_bytes = _READER_JS.read_bytes()
        if _hashlib.sha256(_lwc_bytes).hexdigest() != (
                "bcdca2a528db7c9b386918c99c544bde3eda3f0204"
                "ec2d23a64411d4cb4686c9") or _hashlib.sha256(
                _reader_bytes).hexdigest() != (
                "15e39ff385dd327535abc021c7757b398abb39f7df0b8ced"
                "da1e75e29a51e534"):
            return None
        lwc_js = _lwc_bytes.decode("utf-8")
        reader_js = _reader_bytes.decode("utf-8")
        model_json = dumps_for_html(model, separators=(",", ":"))
        title = html.escape(_text(_get(model, "title"), 512)
                            or "reader chart")
        note = html.escape(_text(_get(model, "note"), 1024))
        reader_html = _reader_html(_get(model, "reader"))
    except Exception:  # noqa: BLE001 — never raises into the
        # signal path; the text alert still goes out
        return None
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{title}</title>
<style>
body {{ margin: 0; background: #131722; color: #d1d4dc;
  font-family: -apple-system, 'Segoe UI', Roboto, Arial, sans-serif; }}
header {{ padding: 12px 16px 4px; }}
h1 {{ font-size: 15px; margin: 0 0 4px; color: #f0b90b; }}
p.note {{ font-size: 12px; margin: 0 0 8px; color: #9aa0aa; }}
p.verdict {{ font-size: 14px; margin: 0 0 6px; color: #e6e9ef; }}
table.reader {{ border-collapse: collapse; font-size: 12px; margin: 0 0 10px; }}
table.reader th, table.reader td {{ padding: 3px 10px 3px 0; text-align: left;
  border-bottom: 1px solid #2a2e39; color: #d1d4dc; }}
table.reader th {{ color: #9aa0aa; font-weight: 500; }}
#chart {{ width: 100%; height: 640px; }}
footer {{ padding: 6px 16px 12px; font-size: 11px; color: #787b86; }}
</style></head><body>
<header><h1>{title}</h1><p class="note">{note}</p>{reader_html}</header>
<div id="chart"></div>
<footer>Paul-shaped reader chart — bars + fib (0&ndash;1.2) + trendlines
+ levels + volume + RSI(14). Drag to pan, scroll to zoom, hover to inspect.</footer>
<script>{lwc_js}</script>
<script>{reader_js}</script>
<script>
window.__READER_MODEL = {model_json};
buildReaderChart(document.getElementById('chart'), window.__READER_MODEL);
</script>
</body></html>
"""
    # A Path/str subclass whose __fspath__ claims another
    # file must not redirect the write (chart6c).
    if type(path) is str:
        path = str.__str__(path)
    elif type(path) is not Path and type(path).__name__ not in (
            "PosixPath", "WindowsPath"):
        return None
    try:
        out = Path(path)
        # Symlink write-through: a planted link at the page path
        # (or any parent component) must not redirect the write
        # onto another file. Refuse, never follow.
        probe = out
        while True:
            if probe.is_symlink():
                return None
            if probe.parent == probe:
                break
            probe = probe.parent
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_symlink() or out.parent.is_symlink():
            return None
        # Hardlink write-through: truncating a multiply-linked
        # page path rewrites the other name's file (web5b).
        try:
            if out.exists() and out.stat().st_nlink > 1:
                return None
        except OSError:
            return None
        # FIFO/device/socket at the page path: opening it
        # write-only blocks forever (or writes to a device).
        import stat as _stat
        try:
            if out.exists() and not _stat.S_ISREG(
                    out.lstat().st_mode):
                return None
        except OSError:
            return None
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o644)
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(page)
        return out
    except (OSError, ValueError, TypeError):
        return None


_freeze12((
    "build_reader_chart_model", "build_reader_chart_page",
    "_reader_html"))
