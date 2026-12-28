"""JS-canvas chart pages for the surfaces that were matplotlib-only.

CHARTS lane r2 (2026-12-12). The audit found the role trio, the
signal view, the terminal, the reader page, the intelligence
bundle and the signal web already on TradingView Lightweight
Charts, while four outputs still rendered ONLY as Python
matplotlib PNGs:

- ``engine.render`` (classic / heikin_ashi / line / blueprint /
  signal — the AlertService alert chart),
- ``engine.render_mt5_signal`` (the classic/blueprint named
  study trio),
- ``desk.render_desk_card`` and ``recap.render_daily_recap``
  (the bento cards).

This module is their JS rung: pure model builders (plain JSON —
the exact bars, lines, bands and markers the page will draw, so
a test can prove the payload against the source frame) plus
self-contained pages built on the ONE shared chart builder
(``tv_page.CHART_BUILDER_JS`` + the vendored Lightweight Charts
bundle, inlined, no network). The PNG is a headless screenshot
of the same page (``screenshot`` ladder); when no browser rung
exists the caller falls back to the matplotlib renderer and the
PNG is stamped ``matplotlib-fallback`` — an alert never fails
because the pretty rung is missing, and a fallback is never
mistaken for the JS render. ``GS_CHART_RENDERER=matplotlib``
forces the fallback rung (owner/operator override).

Design provenance (design-first; names + links collected before
implementing, patterns adapted to vanilla JS/CSS because these
pages run no React runtime):

- TradingView Lightweight Charts — Getting started / Series
  types (https://tradingview.github.io/lightweight-charts/docs
  and .../docs/4.1/series-types): candlestick + volume histogram
  on one time scale, right price axis with last-value chips,
  price lines with axis labels, series markers. This is the
  chart grammar every page here follows.
- Candlestick Chart, @panelui, 21st.dev
  (https://21st.dev/@panelui/components/panel-candlestick-chart)
  — panel composition: grid, candles, Y/X axes, tooltip as
  separate composed parts; here: header band + chart + ledger
  strip composed the same way.
- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — the workspace shell language already used by signal_web:
  header with route/status pills, bordered rounded frame, KPI
  cards. The bento cards and study headers speak it.
- Quantum – Web3 Crypto AI Dashboard, Phenomenon Studio,
  Dribbble (https://dribbble.com/shots/25844190-Quantum-Web3-Crypto-AI-Dashboard)
  and Zeex Trading Dashboard, U1CORE, Dribbble
  (http://dribbble.com/shots/25782096-Zeex-Trading-Dashboard-Design-Crypto-Finance)
  — dark trading surfaces: near-black ground, one accent,
  tabular numerals, dense-but-readable hierarchy. The blueprint
  style's dark theme follows it.
- Magic UI Bento Grid + Number Ticker (already absorbed by
  desk/recap): hero number largest, one accent (the P&L sign),
  supporting tiles stepping down. The bento page keeps the
  exact tile set and honesty strings of the matplotlib cards;
  only the medium changes.

Truth contracts are the matplotlib renderers', unchanged: every
level drawn comes from the caller/state, a missing frame is a
labeled unavailable panel (bars never invented), the price crop
is ``signal_model.admit_level_bounds`` against the original
candle bounds (levels outside become edge tags, never an axis
stretch), and an unread value is a dash + its reason, never 0.
"""
from __future__ import annotations

import html as _html
import math
import numbers
import os
from datetime import date as _date
from datetime import timedelta as _td

import numpy as np

from ..heikin_ashi import heikin_ashi_frame
from ..reader import session_timeframes as sessions
from . import screenshot, tv_page
from ._seam16 import scrub16 as _seam16_scrub
from .safe_json import exact_number, redact_secret_text
from .signal_model import admit_level_bounds, chart_targets, panel_role, score_text

_SOLID, _DOTTED, _DASHED, _LARGE_DASHED = 0, 1, 2, 3
_UP, _DOWN = "#26a69a", "#ef5350"


def forced_matplotlib() -> bool:
    """Operator override: GS_CHART_RENDERER=matplotlib pins every
    ladder in this module to its matplotlib fallback rung."""
    return os.environ.get("GS_CHART_RENDERER", "").strip().lower() \
        == "matplotlib"


def _seq(value, cap):
    """First ``cap`` items, container dress included
    (web12c): generator/set/dict-nested rows snapshot at
    arrival; stored list/tuple slices never invent rows."""
    return _materialize12(value, cap)


def _get(mapping, key, default=None):
    """Stored dict value, read once (flipping get() refused)."""
    return dict.get(mapping, key, default) \
        if isinstance(mapping, dict) else default


def _plain(value):
    return str.__str__(value) if isinstance(value, str) else None


def _exact(x):
    """Exact finite float or None: stored value only — a lying
    __float__ / numpy-module spoof is unavailable.
    Decimal/Fraction hairs past a bound are absent
    (web13c); honest Decimal/Fraction values serve."""
    from decimal import Decimal as _Dec
    from fractions import Fraction as _Frac
    if isinstance(x, (_Dec, _Frac)):
        return _exact13(x)
    return exact_number(x)


def _price(x):
    """A plausible positive price or None (reader cap)."""
    v = _exact(x)
    return v if v is not None and 0 < v <= 1e7 else None


def _redact_compound(clean: str) -> str:
    # One compound/encoded secret redactor (web9c): the tv
    # seam's, so study/reader/tv cannot drift apart.
    return tv_page._redact_compound(clean)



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
            "", token, flags=_re13.IGNORECASE)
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


def _text(x, cap=128) -> str:
    if not isinstance(x, str):
        return ""
    clean = "".join(c if c.isprintable() else "" if ord(c) in (0xAD, 0xFEFF) or 0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0x2060 <= ord(c) <= 0x2064 else " "
                    for c in str.__str__(x)[:8192])
    clean, _held = _protect12(" ".join(clean.split()))
    clean = _scrub13(clean)
    return _unprotect12(redact_secret_text(_scrub12(
        _scrub11(tv_page._scrub_claims(_scrub11(
            _scrub12(_redact_compound(clean))))))), _held)[:cap]


def _scrub11(clean: str) -> str:
    """Compound claim / secret-synonym dress (web11c):
    enter_now, buy-now, live_signal, ENTER NOW, LANGIS and
    recovery_phrase=/cnffjbeq= rode study text verbatim past
    the single-word claim scrub.  Plain analysis (session
    range, long bias, take-profit) still rides."""
    import re as _re11
    clean = _re11.sub(
        r"(?i)\b((?:recovery|seed|backup|mnemonic)[ _-]?phrase|"
        r"auth[ _-]?code|login[ _-]?code|mfa[ _-]?code|"
        r"wallet[ _-]?seed|cnffjbeq|frperg|gbxra|accesstoken|"
        r"refreshtoken|clientsecret|secretkey)"
        r"\s*[:=]\s*\S+", "[redacted]", clean)
    clean = _re11.sub(
        r"(?i)\b(enter|buy|sell|execute|trade|take)[ _-]+now\b",
        "", clean)
    clean = _re11.sub(r"(?i)\bgo[ _-]+(long|short)\b", "", clean)
    clean = _re11.sub(
        r"(?i)\benter[ _-]+(long|short)\b", "", clean)
    clean = _re11.sub(
        r"(?i)\b(live|confirmed|verified|guaranteed|winning|"
        r"approved)[ _-]+signals?\b", "", clean)
    clean = _re11.sub(
        r"(?i)\bguaranteed[ _-]+profit\b", "", clean)
    clean = _re11.sub(
        r"(?i)\b(?:langis[ _-]+evil|evil[ _-]+langis|langis)\b",
        "", clean)
    return " ".join(clean.split())


def _scale_ok11(symbol, price) -> bool:
    """tv scale plus index/JPY-cross names (web11c): gold
    bars under NAS100/US30/DE40/GBPJPY drew as that name."""
    import re as _re11
    if not tv_page._scale_ok(symbol, price):
        return False
    if not isinstance(symbol, str) or price is None:
        return True
    up = _re11.sub(r"[^A-Z0-9]", "", symbol.upper())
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


_TF_VOCAB = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
             "M3", "M1")


def _symbol(x) -> str:
    import re as _re
    import unicodedata as _ud
    if not isinstance(x, str):
        return ""
    clean = _ud.normalize("NFKC", str.__str__(x)).strip()
    if tv_page._claim_symbol(clean):
        return ""  # TAKE/L1VE is not an instrument (chart8c)
    clean = clean.replace("/", "").replace("_", "")
    return clean if _re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._#+\-]{0,31}", clean) else ""


def _tf(x) -> str:
    plain = _plain(x)
    return plain if plain in _TF_VOCAB else ""


def _fmt(x) -> str:
    v = _exact(x)
    return f"{v:,.1f}" if v is not None else "—"


def _direction(value) -> int:
    if isinstance(value, bool) or not isinstance(
            value, numbers.Integral):
        return 0
    exact = exact_number(value)
    return int(exact) if exact in (1.0, -1.0) else 0


def _dim(value, default, lo, hi) -> int:
    v = _exact(value)
    if v is None:
        return default
    return max(lo, min(hi, int(v)))


def _epoch(ts) -> int:
    return tv_page._epoch(ts)


def _line(price, color, title, *, width=2, style=_SOLID):
    return {"price": _price(price), "color": color, "width": width,
            "style": style, "title": _text(title, 200)}


def _finish_cfg(cfg: dict, candidates) -> dict:
    """Crop + edge tags, the shared truth contract: admitted
    levels set the price range; lines outside it become edge
    tags carrying their value, never an axis stretch."""
    bars = [b for b in (cfg.get("bars") or [])
            if isinstance(b, dict) and _exact(b.get("low")) is not None
            and _exact(b.get("high")) is not None] \
        if isinstance(cfg.get("bars"), (list, tuple)) else []
    if bars:
        # Far-scale overlays (web8c): pools/FVG/range/plan at
        # 999931 or 1.08 beside gold bars rode lines, bands
        # and edge tags.  Median-close anchor, generous band.
        _closes = sorted(
            _exact(b.get("close")) for b in bars
            if _exact(b.get("close")) is not None)
        _anchor = _closes[len(_closes) // 2] if _closes else None
        if _anchor is not None:
            def _in(v):
                v = _exact(v)
                return v is not None and \
                    _anchor / 2 <= v <= _anchor * 2
            cfg["lines"] = [
                ln for ln in (cfg.get("lines") or [])
                if isinstance(ln, dict) and _in(ln.get("price"))]
            cfg["bands"] = [
                bd for bd in (cfg.get("bands") or [])
                if isinstance(bd, dict) and _in(bd.get("top"))
                and _in(bd.get("bottom"))]
            cfg["edgeTags"] = [
                tg for tg in (cfg.get("edgeTags") or [])
                if isinstance(tg, dict) and _in(tg.get("price"))]
            _series = []
            for _sr in (cfg.get("lineSeries") or []):
                if not isinstance(_sr, dict):
                    continue
                _pts = [pt for pt in (_sr.get("points") or [])
                        if isinstance(pt, dict)
                        and _in(pt.get("value"))]
                if len(_pts) > 1:
                    _series.append({**_sr, "points": _pts})
            cfg["lineSeries"] = _series
            candidates = [c for c in candidates if _in(c)]
            _hdr = cfg.get("header")
            if isinstance(_hdr, dict):
                for _k in ("entry", "stop"):
                    if _hdr.get(_k) is not None and not _in(
                            _hdr.get(_k)):
                        _hdr[_k] = None
                if isinstance(_hdr.get("targets"), (list, tuple)):
                    _hdr["targets"] = [
                        t for t in _hdr["targets"] if _in(t)]
                _zone = _hdr.get("zone")
                if isinstance(_zone, (list, tuple)) and not all(
                        _in(z) for z in _zone if z is not None):
                    _hdr["zone"] = [None, None]
        lo = min(b["low"] for b in bars)
        hi = max(b["high"] for b in bars)
        lo, hi = admit_level_bounds(lo, hi, list(candidates),
                                    mult=cfg.pop("_crop_mult", 1.6))
        pad = 0.06 * max(hi - lo, 1e-9)
        cfg["priceRange"] = [lo - pad, hi + pad]
        inside, tags = tv_page._split_lines(cfg.get("lines") or [],
                                            cfg["priceRange"])
        cfg["lines"] = inside
        cfg["edgeTags"] = (cfg.get("edgeTags") or []) + tags
    return cfg


def _killzone_bands(view) -> list:
    """Killzone session shading as time bands, from the view's
    own bar timestamps (the matplotlib rule).

    A band is one killzone on one occasion (geo5c): runs split on
    killzone identity (London KZ never merges into NY KZ across
    the gap bars), on a time gap over 90 minutes (a Friday band
    never shades the weekend into Monday), and on invalid /
    non-increasing stamps (NaT ends, reversed clocks).  Junk
    views are absent bands, never a crash."""
    try:
        ts = view.index
        n = len(view)
    except Exception:  # noqa: BLE001 — junk view, no bands
        return []
    bands: list = []
    run_kz = None
    run_from = None
    prev_epoch = None
    prev_kz_epoch = None
    run_spacing = None

    def _close(end_epoch):
        if run_kz is not None and run_from is not None \
                and end_epoch is not None and end_epoch > run_from:
            bands.append({"from": run_from, "to": end_epoch,
                          "fill": "rgba(247,185,36,0.07)"})

    for i in range(n):
        try:
            _name, kz = sessions.session_of(ts[i])
            epoch = _epoch(ts[i])
        except (ValueError, TypeError, KeyError, AttributeError):
            kz, epoch = None, None
        if not isinstance(epoch, (int, float)) \
                or not math.isfinite(epoch):
            epoch = None
        if epoch is None or (prev_epoch is not None
                             and epoch <= prev_epoch):
            # Invalid / duplicated / reversed stamp breaks the
            # run; close it one bar spacing past its last bar.
            _close(prev_kz_epoch + (run_spacing or 3600)
                   if prev_kz_epoch is not None else None)
            run_kz = run_from = prev_kz_epoch = run_spacing = None
            prev_epoch = epoch if epoch is not None else prev_epoch
            continue
        gap = epoch - prev_epoch if prev_epoch is not None else 0
        if kz and run_kz == kz and gap <= 5400:
            run_spacing = gap or run_spacing
            prev_kz_epoch = epoch
        elif kz:
            _close(prev_kz_epoch + (run_spacing or 3600)
                   if prev_kz_epoch is not None else None)
            run_kz, run_from, prev_kz_epoch = kz, epoch, epoch
            run_spacing = None
        else:
            _close(epoch)
            run_kz = run_from = prev_kz_epoch = run_spacing = None
        prev_epoch = epoch
    # Run reaching the view end: extend one bar spacing past the
    # last killzone bar when a spacing is known, else no width.
    if run_kz is not None and prev_kz_epoch is not None:
        _close(prev_kz_epoch + (run_spacing or 3600))
    return bands


def _swing_markers(state, view, start: int) -> list:
    """HH/HL/LH/LL swing markers at their own bars.

    Junk points (string index, NaN price, lying attrs, floods)
    are absent markers, never a crash (web5b)."""
    out = []
    try:
        times = [_epoch(t) for t in view.index]
    except Exception:  # noqa: BLE001
        return []
    for attr, kind in (("recent_swing_highs", "high"),
                       ("recent_swing_lows", "low")):
        try:
            pts = getattr(state, attr, None)
        except Exception:  # noqa: BLE001
            pts = None
        clean = []
        if isinstance(pts, (list, tuple)):
            for q in _seq(pts, 500):
                try:
                    idx, price = q.index, _price(q.price)
                except Exception:  # noqa: BLE001, S112 — junk point absent
                    continue
                if isinstance(idx, bool) \
                        or not isinstance(idx, numbers.Integral) \
                        or price is None:
                    continue
                plain = int.__int__(idx) if isinstance(idx, int) \
                    else None
                if plain is not None:
                    clean.append((plain, price))
        # Far-scale swing prints (web8c) are not this chart's
        # swings, whatever bar they claim.
        try:
            _closes = sorted(
                float(c) for c in view["close"]
                if _price(c) is not None)
        except Exception:  # noqa: BLE001
            _closes = []
        if _closes:
            _med = _closes[len(_closes) // 2]
            clean = [(i, pr) for i, pr in clean
                     if _med / 2 <= pr <= _med * 2]
        prev = None
        for idx, price in sorted(clean):
            if kind == "high":
                lab = "H" if prev is None else \
                    ("HH" if price > prev else
                     "EH" if price == prev else "LH")
            else:
                lab = "L" if prev is None else \
                    ("HL" if price > prev else
                     "EL" if price == prev else "LL")
            prev = price
            pos = idx - start
            if 0 <= pos < len(times) and times[pos] is not None:
                out.append({
                    "time": times[pos],
                    "position": "aboveBar" if kind == "high"
                    else "belowBar",
                    "color": "#6e7686",
                    "shape": "arrowDown" if kind == "high"
                    else "arrowUp",
                    "text": lab})
    return out[:500]


def _heikin_ashi(view):
    return heikin_ashi_frame(view)


# ------------------------------------------------------------ render()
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
    "_TF_VOCAB", "_text", "_scrub11", "_scrub12",
    "_phrase12", "_protect12", "_unprotect12",
    "_denegate12", "_materialize12", "_scale_ok11",
    "_symbol", "_tf", "_seq", "_get", "_plain", "_exact",
    "_price", "_redact_compound", "_fmt", "_direction",
    "_dim", "_epoch", "_line", "redact_secret_text",
    "exact_number"))


def build_render_model(df, state, signal=None, *, style="classic",
                       window=120, margin=12, features=None,
                       annotation_lines=(), instrument="XAUUSD",
                       timeframe="H1") -> dict:
    """The JSON model for one ``engine.render`` chart.

    Mirrors the matplotlib renderer's drawing rules exactly
    (window, zone relevance caps, premium/discount, pools,
    trendlines, fib relevance, trade levels + 2R, crop) — the
    medium changes, the read does not.
    """
    # Degenerate inputs fail closed: junk style/window/margin/
    # text are defaults/absent, a junk state index anchors at
    # the last real bar, never a crash or invented geometry.
    _integrity14()
    style = _plain(style)
    if style not in ("classic", "heikin_ashi", "line",
                     "blueprint", "signal"):
        style = "classic"
    window = _dim(window, 120, 1, 2000)
    margin = _dim(margin, 12, 0, 100)
    instrument = _symbol(instrument)
    timeframe = _tf(timeframe)
    _raw_ann = _materialize12(annotation_lines, 5001)
    _restore12()
    annotation_lines = [_text(x, 500)
                        for x in _raw_ann[:50]
                        if isinstance(x, str)]
    if len(_raw_ann) > 50:
        annotation_lines = annotation_lines[:49] + [
            (f"Ledger truncated: {len(_raw_ann) - 49} "
             "line(s) not shown and may dissent.")]
    try:
        n_df = len(df)
    except Exception:  # noqa: BLE001
        n_df = 0
    try:
        raw_i = getattr(state, "index", None)
    except Exception:  # noqa: BLE001 — lying state
        raw_i = None
    if isinstance(raw_i, int) and not isinstance(raw_i, bool) \
            and n_df:
        sig_i = int.__int__(raw_i)
    elif type(raw_i).__module__ == "numpy" and n_df:
        sig_i = int(raw_i)
    else:
        sig_i = max(n_df - 1, 0)
    sig_i = max(0, min(sig_i, n_df - 1)) if n_df else 0
    if style == "signal" and window == 120:
        window = 64
    start = max(0, sig_i - window + 1)
    try:
        view = df.iloc[start:sig_i + 1]
    except Exception:  # noqa: BLE001
        import pandas as _pd
        view = _pd.DataFrame(
            columns=["open", "high", "low", "close"])
    dark = style == "blueprint"
    cfg: dict = {
        "style": style, "dark": dark,
        "width": 1200 if style == "signal" else 1600,
        "height": 1500 if style == "signal" else 1000,
        "rightOffset": margin,
        "fontSize": 17 if style == "signal" else 15,
        "volumePane": True, "topMargin": 0.09,
        "bars": tv_page._bars_json(
            _heikin_ashi(view) if style == "heikin_ashi" else view),
        "volume": None if style == "signal"
        else tv_page._volume_json(view),
        "lines": [], "bands": [], "timeBands": [],
        "markers": [], "lineSeries": [], "ledger": list(
            annotation_lines),
        # timestamp present from construction: the foreign-
        # scale early return skipped the stamp assignment and
        # shipped a header with no timestamp key (battery59).
        "header": {"instrument": instrument, "timeframe": timeframe,
                   "style": style, "timestamp": ""},
    }
    if style == "line":
        cfg["seriesType"] = "area"
    if dark:
        cfg["candleColors"] = {
            "up": "rgba(38,166,154,0.55)",
            "down": "rgba(239,83,80,0.55)"}
    if style == "signal":
        cfg["candleColors"] = {"up": "#1b7f75", "down": "#d43d3a"}
        cfg["_crop_mult"] = 1.2
    candidates: list[float] = []
    times = [_epoch(t) for t in view.index]
    _closes = sorted(
        v for v in (_price(b.get("close"))
                    for b in cfg["bars"]
                    if isinstance(b, dict)) if v is not None)
    if _closes and not _scale_ok11(
            instrument, _closes[len(_closes) // 2]):
        # Foreign-scale bars under this instrument: no series,
        # no plan lines beside them (chart8c).
        cfg["bars"] = []
        cfg["volume"] = None
        cfg["timeBands"] = []
        return _finish_cfg(cfg, candidates)
    _actual = tv_page._actual_tf(
        [x for x in times if x is not None])
    if _actual is not None and timeframe \
            and _actual != timeframe:
        # Aliased clock: the proven spacing names the panel.
        cfg["header"]["timeframe"] = _actual
        timeframe = _actual

    if style != "signal":
        cfg["timeBands"] = _killzone_bands(view)
        rh = _price(getattr(state, "range_high", None))
        rl = _price(getattr(state, "range_low", None))
        if rh is not None and rl is not None and rh > rl > 0:
            eq = 0.5 * (rh + rl)
            cfg["bands"] += [
                {"top": float(rh), "bottom": float(eq),
                 "fill": "rgba(239,83,80,0.05)"},
                {"top": float(eq), "bottom": float(rl),
                 "fill": "rgba(38,166,154,0.05)"}]
            cfg["lines"].append(_line(eq, "#6e7686", "EQ",
                                      width=1, style=_DASHED))
        if features is not None:
            # Junk features degrade (web7c): a dict/str/feature
            # row without ichimoku crashed the whole render.
            # Stored items only: a lying list slice invented
            # feature rows the frame never measured.
            if isinstance(features, list):
                fwin = list.__getitem__(
                    features, slice(start, sig_i + 1))
            elif isinstance(features, tuple):
                fwin = list(tuple.__getitem__(
                    features, slice(start, sig_i + 1)))
            else:
                fwin = []
            _feat = []
            for f in fwin:
                try:
                    _feat.append((
                        _price(f.ichimoku.cloud_top),
                        _price(f.ichimoku.cloud_bottom),
                        _price(f.bollinger.upper),
                        _price(f.bollinger.mid),
                        _price(f.bollinger.lower)))
                except Exception:  # noqa: BLE001
                    _feat.append((None,) * 5)

            def _series(idx, color, width=1):
                pts = []
                for t, vals in zip(times, _feat):
                    # Incoherent bands (upper below mid, cloud
                    # inverted) are corrupt, never drawn.
                    if vals[0] is not None and vals[1] is not None \
                            and vals[0] < vals[1]:
                        continue
                    if None not in vals[2:] and not (
                            vals[2] >= vals[3] >= vals[4]):
                        continue
                    v = vals[idx]
                    if t is not None and v is not None:
                        pts.append({"time": t, "value": v})
                if len(pts) > 1:
                    cfg["lineSeries"].append(
                        {"color": color, "width": width,
                         "points": pts})
            _series(0, "rgba(38,166,154,0.55)")
            _series(1, "rgba(239,83,80,0.55)")
            _series(2, "#5b8def")
            _series(3, "#5b8def")
            _series(4, "#5b8def")
        # Zones: nearest-first relevance caps (the drawing
        # rule).  Junk zones/pools (NaN top, negative OB, flood
        # lists, lying attrs) are absent, never drawn (web5b).
        _close = _price(getattr(state, "close", None))

        def _zone_rows(attr, cap):
            try:
                raw = getattr(state, attr, None)
            except Exception:  # noqa: BLE001
                return []
            rows = []
            if isinstance(raw, (list, tuple)):
                for z in _seq(raw, 500):
                    try:
                        top, bottom = _price(z.top), _price(z.bottom)
                        created = z.created_at
                        direction = _direction(z.direction)
                    except Exception:  # noqa: BLE001, S112 — junk zone absent
                        continue
                    if top is None or bottom is None \
                            or top <= bottom or not direction:
                        continue
                    if isinstance(created, bool) or not isinstance(
                            created, numbers.Integral) \
                            or not isinstance(created, int):
                        continue  # undated zone: no honest span
                    created = int.__int__(created)
                    if created > sig_i:
                        continue  # future zone is lookahead
                    rows.append((top, bottom, created, direction))
            if _close is not None:
                rows.sort(key=lambda r: abs(
                    0.5 * (r[0] + r[1]) - _close))
            return rows[:cap]

        for top, bottom, created, direction in _zone_rows(
                "active_fvgs", 6):
            col = _UP if direction == 1 else _DOWN
            pos = max(created, start) - start
            cfg["bands"].append({
                "top": top, "bottom": bottom,
                "from": times[pos] if 0 <= pos < len(times) else None,
                "fill": ("rgba(38,166,154,0.16)" if direction == 1
                         else "rgba(239,83,80,0.16)"),
                "stroke": col})
            cfg["lines"].append(_line(
                0.5 * (top + bottom), col, "",
                width=1, style=_DOTTED))
        for top, bottom, created, direction in _zone_rows(
                "active_obs", 4):
            col = _UP if direction == 1 else _DOWN
            pos = max(created, start) - start
            cfg["bands"].append({
                "top": top, "bottom": bottom,
                "from": times[pos] if 0 <= pos < len(times) else None,
                "fill": ("rgba(38,166,154,0.07)" if direction == 1
                         else "rgba(239,83,80,0.07)"),
                "stroke": col})
        cfg["markers"] += _swing_markers(state, view, start)
        for attr, lab, col in (("pools_above", "BSL", "#e08a00"),
                               ("pools_below", "SSL", "#00838f")):
            try:
                pools = getattr(state, attr, None)
            except Exception:  # noqa: BLE001
                pools = None
            if isinstance(pools, (list, tuple)):
                for pool in _seq(pools, 50):
                    try:
                        price = _price(pool.price)
                        strength = pool.strength
                    except Exception:  # noqa: BLE001, S112 — junk zone absent
                        continue
                    if price is None:
                        continue
                    if _close is not None and (
                            (lab == "BSL" and price <= _close)
                            or (lab == "SSL" and price >= _close)):
                        continue  # pool on the wrong side
                    s_ok = isinstance(strength, int) and not \
                        isinstance(strength, bool) and \
                        0 <= int.__int__(strength) <= 10 ** 6
                    cfg["lines"].append(_line(
                        price, col,
                        f"{lab} {_fmt(price)}"
                        + (f" x{int.__int__(strength)}"
                           if s_ok else ""),
                        width=1, style=_DASHED))
        try:
            fs = getattr(state, "features", None)
        except Exception:  # noqa: BLE001
            fs = None
        if fs is not None:
            try:
                active = fs.trendlines.active
            except Exception:  # noqa: BLE001
                active = []
            if isinstance(active, (list, tuple)) and times:
                for line in _seq(active, 50):
                    try:
                        anchor = line.anchor1_index
                        if isinstance(anchor, bool) or not \
                                isinstance(anchor, int):
                            continue
                        xa = max(start, min(
                            int.__int__(anchor), sig_i))
                        v1 = _price(line.price_at(xa))
                        v2 = _price(line.price_at(sig_i))
                        direction = _direction(line.direction)
                    except Exception:  # noqa: BLE001, S112 — junk zone absent
                        continue
                    if v1 is None or v2 is None or not direction \
                            or times[xa - start] is None \
                            or times[-1] is None:
                        continue
                    cfg["lineSeries"].append({
                        "color": "#7e57c2" if direction == 1
                        else "#5c6bc0", "width": 2,
                        "points": [
                            {"time": times[xa - start],
                             "value": v1},
                            {"time": times[-1], "value": v2}]})
            try:
                fib = fs.fib
                relevant = fib.at_fib is True or \
                    fib.in_ote_long is True or \
                    fib.in_ote_short is True
                levels = fib.levels
            except Exception:  # noqa: BLE001
                relevant, levels = False, []
            if isinstance(levels, (list, tuple)) and (
                    relevant or style == "blueprint"):
                _seen_frac = set()
                for item in _seq(levels, 20):
                    if not isinstance(item, (list, tuple)) \
                            or len(item) < 2:
                        continue
                    frac, price = _exact(item[0]), _price(item[1])
                    if frac is None or price is None \
                            or not 0.0 <= frac <= 2.0 \
                            or frac in _seen_frac:
                        continue
                    _seen_frac.add(frac)
                    cfg["lines"].append(_line(
                        price, "#8d6e00", f"Fib {frac:.3f}",
                        width=1, style=_DOTTED))

    if signal is not None:
        d = _direction(getattr(signal, "direction", None))
        entry_ref = _price(getattr(signal, "entry_ref", None))
        invalidation = _price(getattr(signal, "invalidation", None))
        zone = getattr(signal, "entry_zone", None)
        zlo = _price(zone[0]) if isinstance(
            zone, (list, tuple)) and len(zone) >= 2 else None
        zhi = _price(zone[1]) if isinstance(
            zone, (list, tuple)) and len(zone) >= 2 else None
        # Wrong-side geometry is corrupt, never drawn as the
        # plan (web7c): a long stop above entry / target below
        # it rode the chart as STOP/T lines (signal_view and
        # the verdict lines already refuse this shape).
        if d and entry_ref is not None \
                and invalidation is not None and (
                    invalidation - entry_ref) * d >= 0:
            invalidation = None
        if zlo is not None and zhi is not None and zhi > zlo > 0 \
                and times and (entry_ref is None or (
                    entry_ref / 2 <= zlo
                    and zhi <= entry_ref * 2)):
            cfg["bands"].append({
                "top": zhi, "bottom": zlo,
                "from": times[-1], "fill": "rgba(247,185,36,0.28)",
                "stroke": "#f7b924"})
        if entry_ref is not None and entry_ref > 0:
            cfg["lines"].append(_line(
                entry_ref, "#c99700", f"ENTRY {_fmt(entry_ref)}",
                width=3))
        if invalidation is not None and invalidation > 0 and d:
            cfg["lines"].append(_line(
                invalidation, "#d32f2f",
                f"STOP {_fmt(invalidation)}", width=3))
        risk = abs(entry_ref - invalidation) \
            if entry_ref is not None and invalidation is not None \
            else 0.0
        raw_targets = getattr(signal, "targets", None)
        targets = [t for t in (_price(t) for t in _seq(raw_targets, 100))
                   if t is not None][:20] \
            if isinstance(raw_targets, (list, tuple)) else []
        if d and entry_ref is not None:
            targets = [t for t in targets
                       if (t - entry_ref) * d > 0]
            _ladder = []
            for t in targets:
                _prev = _ladder[-1] if _ladder else entry_ref
                if (t - _prev) * d > 0:
                    _ladder.append(t)
            targets = _ladder
        for j, t in enumerate(targets if d else []):
            cfg["lines"].append(_line(t, "#2e7d32",
                                      f"T{j + 1} {_fmt(t)}",
                                      width=2, style=_DASHED))
        if risk > 0 and d:
            t2r = entry_ref + d * 2.0 * risk
            if style != "signal" or not any(
                    abs(t2r - t) < 0.25 * risk
                    for t in targets):
                cfg["lines"].append(_line(t2r, "#2e7d32", "2R",
                                          width=1, style=_DOTTED))
        if times and d:
            cfg["markers"].append({
            "time": times[-1],
            "position": "belowBar" if d == 1 else "aboveBar",
            "color": "#f7b924",
            "shape": "arrowUp" if d == 1 else "arrowDown",
            "text": ""})
        candidates += [v for v in (invalidation, entry_ref)
                       if v is not None] + targets
        kind = getattr(signal, "kind", None)
        cfg["header"].update({
            "direction": d,
            "score_value": (
                _sv if (_sv := _exact(
                    getattr(signal, "score", None))) is not None
                and 0 <= _sv <= 100 else None),
            "kind": _text(kind, 128),
            # GOLDEN is earned by score+direction, never claimed
            # beside a flat/low-score signal (chart8c).
            "is_golden": (
                getattr(signal, "is_golden", False) is True
                and d != 0
                and (_sv := _exact(getattr(
                    signal, "score", None))) is not None
                and 60 <= _sv <= 100),
            "entry": entry_ref,
            "zone": [zlo, zhi],
            "stop": invalidation,
            "targets": targets,
            "atr": (
                _av if (_av := _exact(
                    getattr(signal, "atr", None))) is not None
                and 0 < _av <= 1e6 else None)})
    try:
        ts = getattr(state, "timestamp", None)
    except Exception:  # noqa: BLE001
        ts = None
    _stamp = ""
    if isinstance(ts, str):
        _candidate = _text(ts, 64)
        # A real, non-future stamp only (web8c): year+1 and
        # 2026-99-99 dressed stale bars as live.
        from datetime import datetime as _dt_now
        from datetime import timezone as _tz_now
        _parsed = None
        for _stamp_fmt in ("%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M",
                     "%Y-%m-%d"):
            try:
                _parsed = _dt_now.strptime(_candidate, _stamp_fmt)
                break
            except ValueError:
                continue
        if _parsed is None:
            try:
                _parsed = _dt_now.fromisoformat(
                    _candidate.replace("Z", "+00:00"))
                if _parsed.tzinfo is not None:
                    _parsed = _parsed.astimezone(
                        _tz_now.utc).replace(tzinfo=None)
            except ValueError:
                _parsed = None
        if _parsed is not None and _parsed.year >= 2000 and (
                _parsed - _dt_now.now(_tz_now.utc).replace(
                    tzinfo=None)).total_seconds() <= 120:
            _stamp = _candidate
    elif hasattr(ts, "strftime"):
        try:
            _out = ts.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:  # noqa: BLE001
            _out = ""
        _stamp = _text(_out, 64) if isinstance(_out, str) else ""
    cfg["header"]["timestamp"] = _stamp
    return _finish_cfg(cfg, candidates)


# ------------------------------------------------------- render_mt5_signal
def mt5_verdict_lines(*, direction, instrument, playbook, shown_score,
                      verdict, bias_d1, bias_h4, trigger, clock,
                      entry, stop, broker_stop, fill_price,
                      targets) -> list:
    """The verdict box lines — ONE builder for both rungs, so the
    JS page and the matplotlib fallback can never disagree.

    Every field is bounded single-line text / exact price
    (web5b): a forged verdict dict cannot print megabyte lines,
    fake line breaks, or a wrong-side stop as fact."""
    direction = _direction(direction)
    arrow = "▲ LONG" if direction == 1 else \
        "▼ SHORT" if direction == -1 else "FLAT"
    score = _text(shown_score, 64)
    # The score line is a score, not free text: "TAKE NOW"
    # dressed as a shown score minted a verdict (chart6c).
    import re as _re_score
    if not _re_score.fullmatch(
            r"(Score )?\d{1,3}(\.\d+)?|Score unavailable", score) \
            or (score not in ("Score unavailable",)
                and float(score.replace("Score ", "")) > 100):
        score = "Score unavailable"
    lines = [_text(
        f"{arrow} {_symbol(instrument)} — "
        f"{_text(playbook, 128)} · {score}", 512)]
    if isinstance(verdict, dict):
        verdict = {k: _get(verdict, k) for k in (
            "amd_phase", "qm", "volume")}

        def _bias(v):
            if isinstance(v, bool) or not isinstance(v, int):
                return 0
            plain = int.__int__(v)
            return plain if -10 <= plain <= 10 else 0
        def _vocab(v, allow=()):
            # AMD/QM/trigger are snake_case identifiers from
            # the hierarchy; free text there ("TAKE NOW",
            # a respelled secret) minted a verdict (chart8c).
            # The hierarchy's own QM statuses are exact honest
            # vocab (battery65): "qm_confirmed" carries the
            # claim component "confirmed" and was scrubbed
            # whole, so the confirmed leg never printed.
            import re as _re_vocab
            word = _text(v, 64)
            if not _re_vocab.fullmatch(r"[a-z][a-z0-9_]{0,63}",
                                      word):
                return ""
            if word in allow:
                return word
            if set(word.split("_")) & tv_page._CLAIM_WORDS:
                return ""
            # Compound claim vocab (web11c): enter_now /
            # live_signal as trigger/AMD/QM status minted a
            # verdict; honest sweep_disp_bull still rides.
            if set(word.split("_")) & {
                    "enter", "now", "live", "signal", "signals",
                    "buy", "sell", "execute", "guaranteed"}:
                return ""
            return word
        trig = _vocab(trigger)
        lines.append(_text(
            f"D1 {_bias(bias_d1):+d} / H4 {_bias(bias_h4):+d}"
            + (f" / {trig}" if trig and trig != "?" else "")
            + f" / {_tf(clock)}", 512))
        parts = []
        amd = _vocab(_get(verdict, "amd_phase"))
        if amd and amd != "?":
            parts.append(f"AMD: {amd}")
        qm = _get(verdict, "qm")
        qm_status = _vocab(
            _get(qm, "status"),
            allow=("qm_absent", "qm_against_bias", "qm_stale",
                   "qm_confirmed")) \
            if isinstance(qm, dict) else ""
        if qm_status and qm_status != "?":
            parts.append(f"QM: {qm_status}")
        vol_d = _get(verdict, "volume")
        vol = _exact(_get(vol_d, "volume_ratio")) \
            if isinstance(vol_d, dict) else None
        if vol is not None and 0 <= vol <= 1e6:
            parts.append(f"vol: {vol:.2f}")
        if parts:
            lines.append(_text(" · ".join(parts), 512))
    entry_p, stop_p = _price(entry), _price(stop)
    broker_p, fill_p = _price(broker_stop), _price(fill_price)
    stop_line = (f"Entry {_fmt(entry_p)} · Stop {_fmt(stop_p)} "
                 f"(structural)") if direction else \
        f"Entry {_fmt(entry_p)} (no direction — no plan)"
    if direction:
        stop_line += (f" · Broker SL {_fmt(broker_p)}"
                      if broker_p is not None
                      else " · Broker SL pending at placement")
    if fill_p is not None:
        stop_line += f" · Fill {_fmt(fill_p)}"
    lines.append(_text(stop_line, 512))
    if direction and entry_p is not None:
        bad = []
        if stop_p is not None and (
                stop_p >= entry_p if direction > 0
                else stop_p <= entry_p):
            bad.append("stop")
        if broker_p is not None and (
                broker_p >= entry_p if direction > 0
                else broker_p <= entry_p):
            bad.append("broker SL")
        clean_targets = [t for t in (
            _price(t) for t in _seq(targets, 100))
            if t is not None] if isinstance(
                targets, (list, tuple)) else []
        if any(t <= entry_p if direction > 0 else t >= entry_p
               for t in clean_targets):
            bad.append("target")
        if bad:
            lines.append(
                "Geometry inconsistent: " + "/".join(bad)
                + " on the wrong side of entry — not trusted")
    try:
        shown, total = chart_targets(targets, entry=entry_p,
                                     direction=direction)
    except Exception:  # noqa: BLE001 — junk targets, no ladder line
        shown, total = [], 0
    if total > len(shown):
        lines.append(f"Targets charted: first {len(shown) - 1} "
                     f"+ ladder top, of {total} planned legs")
    return lines


def build_mt5_study_models(h1, *, zone, entry, stop, targets=None,
                           direction=0, verdict=None, playbook="",
                           score=None, decision_score=None,
                           broker_stop=None, instrument="XAUUSD",
                           fill_price=None, window=120, h4=None,
                           entry_frame=None, entry_clock=None,
                           style="classic", h4_window=60,
                           entry_window=60, nearby_zones=None,
                           fib_levels=None, fib_range=None,
                           ote_band=None, qm_pattern=None,
                           clocks=None, frames=None) -> list:
    """The three study-panel models, mirroring
    ``engine.render_mt5_signal``'s panel resolution and studies."""
    targets = [t for t in (_price(t) for t in _seq(targets, 100))
               if t is not None][:20] \
        if isinstance(targets, (list, tuple)) else []
    entry, stop = _price(entry), _price(stop)
    broker_stop, fill_price = _price(broker_stop), _price(fill_price)
    instrument = _symbol(instrument)
    playbook = _text(playbook, 128)
    style = _plain(style)
    style = style if style in ("classic", "blueprint") else "classic"
    direction = _direction(direction)
    if not isinstance(verdict, dict):
        verdict = None
    else:
        verdict = {k: _get(verdict, k) for k in (
            "entry_clock", "bias_d1", "bias_h4", "trigger",
            "amd_phase", "qm", "volume")}
    window = _dim(window, 120, 1, 2000)
    h4_window = _dim(h4_window, 60, 1, 2000)
    entry_window = _dim(entry_window, 60, 1, 2000)
    risk = (abs(entry - broker_stop)
            if entry is not None and broker_stop is not None
            else abs(entry - stop)
            if entry is not None and stop is not None else 0.0)
    shown_score = score_text(decision_score, fallback=score)
    clock = _tf(entry_clock) or _tf(
        (verdict or {}).get("entry_clock")) or "M15"
    _clock_tfs = None
    if clocks is not None:
        try:
            _clock_tfs = tuple(
                _tf(getattr(clocks, a)) or "H1" for a in (
                    "management_tf", "context_tf", "entry_tf"))
        except Exception:  # noqa: BLE001 — lying clocks object
            _clock_tfs = None
        if _clock_tfs is not None:
            clock = _clock_tfs[2]
    def _bias(v):
        if isinstance(v, bool) or not isinstance(v, int):
            return 0
        plain = int.__int__(v)
        return plain if -10 <= plain <= 10 else 0
    bias_d1 = _bias((verdict or {}).get("bias_d1", 0))
    bias_h4 = _bias((verdict or {}).get("bias_h4", 0))
    trigger = _text((verdict or {}).get("trigger"), 64) or "?"
    if _clock_tfs is not None:
        all_frames = {k: _get(frames, k) for k in (
            "H1", *_clock_tfs)} if isinstance(frames, dict) else {}
        if all_frames.get("H1") is None and h1 is not None:
            all_frames["H1"] = h1
        panels = [
            [all_frames.get(_clock_tfs[0]), window,
             f"{_clock_tfs[0]} — trade", False, None,
             _clock_tfs[0] == "H1"],
            [all_frames.get(_clock_tfs[1]), h4_window,
             (f"{_clock_tfs[1]} — context · D1 bias {bias_d1:+d}"
              f" · H4 bias {bias_h4:+d}"), True, None,
             _clock_tfs[1] == "H1"],
            [all_frames.get(_clock_tfs[2]), entry_window,
             f"{_clock_tfs[2]} — entry", False, "ENTRY",
             _clock_tfs[2] == "H1"]]
        if trigger != "?":
            for p, tf in zip(panels, _clock_tfs):
                if tf == "H1":
                    p[4] = f"TRIGGER {trigger}"
                    break
        panel_tfs = list(_clock_tfs)
    else:
        h1_role = panel_role("H1", playbook=playbook, entry_clock=clock)
        h1_title = f"H1 — {h1_role}"
        if trigger != "?":
            h1_title += f": {trigger}"
        panels = [
            [h4, h4_window,
             (f"H4 — structure · D1 bias {bias_d1:+d} · "
              f"H4 bias {bias_h4:+d}"), True, None, False],
            [h1, window, h1_title, False,
             f"TRIGGER {trigger}" if trigger != "?" else None, True],
            [entry_frame, entry_window, f"{clock} — entry", False,
             "ENTRY", False]]
        panel_tfs = ["H4", "H1", clock]
    verdict_lines = mt5_verdict_lines(
        direction=direction, instrument=instrument,
        playbook=playbook, shown_score=shown_score, verdict=verdict,
        bias_d1=bias_d1, bias_h4=bias_h4, trigger=trigger,
        clock=clock, entry=entry, stop=stop, broker_stop=broker_stop,
        fill_price=fill_price, targets=targets)
    dark = style == "blueprint"
    out = []
    verdict_done = False
    for pi, (frame, win, title, show_zone, marker, is_h1) \
            in enumerate(panels):
        cfg: dict = {
            "style": style, "dark": dark, "width": 1600,
            "height": 560, "rightOffset": 12, "fontSize": 15, "volumePane": True,
            "topMargin": 0.09,
            "bars": [], "volume": None, "lines": [], "bands": [],
            "timeBands": [], "markers": [], "lineSeries": [],
            "ledger": [], "header": {
                "instrument": instrument, "title": title,
                "playbook": playbook, "score": shown_score,
                "tf": panel_tfs[pi]}}
        if dark:
            cfg["candleColors"] = {
                "up": "rgba(38,166,154,0.55)",
                "down": "rgba(239,83,80,0.55)"}
        try:
            frame_empty = frame is None or len(frame) == 0 \
                or not hasattr(frame, "iloc")
        except Exception:  # noqa: BLE001
            frame_empty = True
        if not frame_empty:
            try:
                _view0 = frame.iloc[-win:]
                _closes0 = sorted(
                    v for v in (_price(c) for c in
                                _view0["close"].iloc[-5000:])
                    if v is not None)
                _times0 = [_epoch(x) for x in _view0.index]
                if _closes0 and not _scale_ok11(
                        instrument,
                        _closes0[len(_closes0) // 2]):
                    # Foreign-scale panel is unavailable,
                    # never dressed (chart8c).
                    frame_empty = True
                else:
                    _actual = tv_page._actual_tf(
                        [x for x in _times0 if x is not None])
                    if _actual is not None \
                            and _actual != panel_tfs[pi]:
                        # Aliased clock: relabel the panel to
                        # the proven spacing (chart8c).
                        title = title.replace(
                            panel_tfs[pi], _actual, 1)
                        panel_tfs[pi] = _actual
                        cfg["header"]["tf"] = _actual
                        cfg["header"]["title"] = title
                        if _actual != "H1":
                            is_h1 = False
            except Exception:  # noqa: BLE001 — junk frame
                frame_empty = True
        if frame_empty:
            cfg["unavailable"] = (
                f"{title.split(' —')[0]} frame unavailable — "
                "panel not charted (no bars invented)")
            out.append(cfg)
            continue
        view = frame.iloc[-win:]
        times = [_epoch(t) for t in view.index]
        cfg["bars"] = tv_page._bars_json(view)
        cfg["volume"] = tv_page._volume_json(view)
        cfg["timeBands"] = _killzone_bands(view)
        def _side_ok(v, *, stop_side):
            if not direction or entry is None or v is None:
                return True
            return (v - entry) * direction < 0 if stop_side \
                else (v - entry) * direction > 0
        candidates = ([stop] if _side_ok(stop, stop_side=True)
                      and stop is not None else []) \
            + ([entry] if entry is not None else []) \
            + [t for t in targets if _side_ok(t, stop_side=False)]
        if broker_stop is not None and (
                fill_price is not None
                or _side_ok(broker_stop, stop_side=True)):
            candidates.append(broker_stop)
        if fill_price is not None:
            candidates.append(fill_price)
        if show_zone and isinstance(zone, dict):
            ztop = _price(_get(zone, "top")) or 0
            zbot = _price(_get(zone, "bottom")) or 0
            if ztop > zbot > 0:
                cfg["bands"].append({
                    "top": ztop, "bottom": zbot,
                    "fill": "rgba(247,185,36,0.25)",
                    "stroke": "#b8860b"})
                cfg["lines"].append(_line(
                    ztop, "#b8860b",
                    f"{panel_tfs[pi]} ZONE "
                    f"{_text(_get(zone, 'kind'), 32) if _plain(_get(zone, 'kind')) in ('demand', 'supply', 'support', 'resistance') else ''} "
                    f"{_fmt(zbot)}–{_fmt(ztop)}",
                    width=1, style=_DASHED))
                candidates += [ztop, zbot]
        _nearby_seen = {}
        for z in (_seq(nearby_zones, 50)
                  if isinstance(nearby_zones, (list, tuple)) else []):
            if not isinstance(z, dict):
                continue
            lvl = _price(_get(z, "level"))
            if lvl is None:
                continue
            side = _plain(_get(z, "side", ""))
            if side not in ("support", "resistance"):
                continue
            if _nearby_seen.get(lvl, side) != side:
                continue  # conflicting side claim
            _nearby_seen[lvl] = side
            tier = _plain(_get(z, "tier"))
            tier = tier if tier in ("MAJOR", "MINOR") else ""
            col = _UP if side == "support" else _DOWN
            tf = _tf(_get(z, "tf"))
            cfg["lines"].append(_line(
                lvl, col,
                f"{tf + ' ' if tf else ''}{tier} {lvl:.1f}",
                width=2 if tier == "MAJOR" else 1,
                style=_SOLID if tier == "MAJOR" else _DASHED))
        if is_h1:
            if isinstance(fib_range, (list, tuple)) \
                    and len(fib_range) >= 2 \
                    and _price(fib_range[0]) is not None \
                    and _price(fib_range[1]) is not None:
                lo_r, hi_r = _price(fib_range[0]), _price(fib_range[1])
                if hi_r > lo_r:
                    eq = 0.5 * (lo_r + hi_r)
                    cfg["bands"] += [
                        {"top": hi_r, "bottom": eq,
                         "fill": "rgba(239,83,80,0.045)"},
                        {"top": eq, "bottom": lo_r,
                         "fill": "rgba(38,166,154,0.045)"}]
                    cfg["lines"].append(_line(
                        eq, "#6e7686", "EQ", width=1, style=_DASHED))
            _seen_frac = set()
            for item in (_seq(fib_levels, 20)
                         if isinstance(fib_levels, (list, tuple))
                         else []):
                if not isinstance(item, (list, tuple)) \
                        or len(item) < 2:
                    continue
                frac, price = _exact(item[0]), _price(item[1])
                if frac is None or price is None \
                        or not 0.0 <= frac <= 2.0 \
                        or frac in _seen_frac:
                    continue
                _seen_frac.add(frac)
                cfg["lines"].append(_line(
                    price, "#8d6e00", f"Fib {frac:.3f}",
                    width=1, style=_DASHED))
            if isinstance(ote_band, (list, tuple)) \
                    and len(ote_band) >= 2 \
                    and _price(ote_band[0]) is not None \
                    and _price(ote_band[1]) is not None \
                    and _price(ote_band[1]) > _price(ote_band[0]):
                cfg["bands"].append({
                    "top": _price(ote_band[1]),
                    "bottom": _price(ote_band[0]),
                    "fill": "rgba(141,110,0,0.10)"})
                cfg["lines"].append(_line(
                    _price(ote_band[1]), "#8d6e00", "OTE",
                    width=1, style=_DASHED))
        if pi == 2 and isinstance(qm_pattern, dict):
            for key, label, style_ in (
                    ("head", "QM HEAD", _DOTTED),
                    ("neckline", "QM NECKLINE", _DASHED),
                    ("level", "QM LEVEL", _LARGE_DASHED)):
                if _price(_get(qm_pattern, key)) is not None:
                    v = _price(_get(qm_pattern, key))
                    cfg["lines"].append(_line(
                        v, "#8e24aa", f"{label} {_fmt(v)}",
                        width=2, style=style_))
                    candidates.append(v)
            touch = _get(qm_pattern, "touch_ts")
            if touch is not None:
                import pandas as pd
                try:
                    pos = view.index.get_loc(pd.Timestamp(touch))
                except (KeyError, TypeError, ValueError):
                    pos = None
                if isinstance(pos, (int, np.integer)) \
                        and 0 <= pos < len(times):
                    cfg["markers"].append({
                        "time": times[pos], "position": "aboveBar",
                        "color": "#8e24aa", "shape": "circle",
                        "text": "QM TOUCH"})
        # Shared trade levels, identical on every panel.
        # Wrong-side stop/target lines are not drawn (web7c):
        # the verdict ledger flags the inconsistency, the chart
        # must not still draw it as the plan.
        _stop_ok = direction != 0 and stop is not None and not (
            direction and entry is not None
            and (stop - entry) * direction >= 0)
        _broker_ok = direction != 0 and broker_stop is not None and not (
            direction and entry is not None
            and fill_price is None
            and (broker_stop - entry) * direction >= 0)
        _targets_ok = [t for t in (targets if direction else [])
                       if not (
            direction and entry is not None
            and (t - entry) * direction <= 0)]
        cfg["lines"].append(_line(entry, "#c99700",
                                  f"ENTRY {_fmt(entry)}", width=3))
        if _stop_ok:
            cfg["lines"].append(_line(
                stop, "#d32f2f",
                f"STOP {_fmt(stop)} (structural)", width=3))
        if _broker_ok:
            cfg["lines"].append(_line(
                broker_stop, "#ff7043",
                f"BROKER SL {_fmt(broker_stop)}", width=3))
        shown, total = chart_targets(_targets_ok, entry=entry,
                                     direction=direction)
        for rank, t in shown:
            cfg["lines"].append(_line(
                t, "#2e7d32",
                f"T{rank} {_fmt(t)}"
                + (" (ladder top)" if rank == total and total > 3
                   else ""), width=2, style=_DASHED))
        _risk = risk if (_stop_ok or _broker_ok) else 0.0
        if _risk > 0 and direction and entry is not None:
            cfg["lines"].append(_line(
                entry + direction * 2.0 * _risk, "#2e7d32", "2R",
                width=1, style=_DOTTED))
        if fill_price is not None:
            cfg["lines"].append(_line(
                fill_price, "#7e57c2", f"FILL {_fmt(fill_price)}",
                width=3, style=_DASHED))
        if marker is not None:
            cfg["markers"].append({
                "time": times[-1], "position": "aboveBar",
                "color": "#7e57c2", "shape": "arrowDown",
                "text": marker})
        if not verdict_done:
            cfg["ledger"] = verdict_lines
            verdict_done = True
        out.append(_finish_cfg(cfg, candidates))
    return out


# ---------------------------------------------------------------- pages
_PAGE_CSS = """
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',
Arial,sans-serif;background:%(bg)s;color:%(fg)s;overflow:hidden}
.hdr{padding:14px 20px 8px;border-bottom:1px solid %(edge)s}
.hdr .row1{display:flex;align-items:baseline;gap:14px}
.sym{font-size:30px;font-weight:800;letter-spacing:.02em}
.dim{color:%(muted)s;font-size:17px}
.role{margin-left:auto;font-size:17px;font-weight:700;
color:%(muted)s;text-align:right}
.ohlc{font-size:16px;color:%(muted)s;margin-top:4px;
font-variant-numeric:tabular-nums}
.ohlc b{color:%(fg)s}
.ledger{padding:8px 20px;font-family:ui-monospace,'DejaVu Sans Mono',
monospace;font-size:14.5px;line-height:1.45;color:%(fg)s;
border-top:1px solid %(edge)s;columns:2;column-gap:36px}
.foot{padding:4px 20px 8px;font-size:12.5px;color:%(muted)s}
.msg{display:flex;align-items:center;justify-content:center;
font-size:22px;color:%(muted)s}
.signal-hdr{padding:26px 30px 18px}
.signal-hdr .dir{font-size:52px;font-weight:800}
.signal-hdr .score{float:right;font-size:40px;font-weight:800}
.signal-hdr .lv{font-size:30px;font-weight:700;margin-top:14px;
font-variant-numeric:tabular-nums}
.signal-hdr .sub{font-size:21px;color:%(muted)s;margin-top:10px}
"""

_THEMES = {
    False: {"bg": "#ffffff", "fg": "#131722", "muted": "#6e7686",
            "edge": "#e6e8ee"},
    True: {"bg": "#131722", "fg": "#d1d4dc", "muted": "#8b93a7",
           "edge": "#232a38"},
}


def _esc(text) -> str:
    if not isinstance(text, str):
        return ""
    clean = "".join(c if c.isprintable() else "" if ord(c) in (0xAD, 0xFEFF) or 0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0x2060 <= ord(c) <= 0x2064 else " "
                    for c in str.__str__(text)[:8192])
    # Escaping is not redaction (web7c): a secret-shaped
    # instrument/title/ledger line printed verbatim, escaped.
    clean, _held = _protect12(clean)
    clean = _scrub13(clean)
    return _html.escape(_unprotect12(
        redact_secret_text(_scrub12(_scrub11(
            tv_page._scrub_claims(_scrub11(
                _scrub12(_redact_compound(clean))))))),
        _held)[:1024], quote=True)


def build_chart_page(cfg: dict) -> str:
    """One self-contained LWC page from a model cfg (screenshot
    geometry = cfg width/height). Junk dims/model degrade to
    defaults/dashes: a missing width crashed, a huge height
    made a 10**9px page, direction 0 drew SHORT, NaN score
    printed "score nan"."""
    _integrity14()
    if not isinstance(cfg, dict):
        cfg = {}
    _extras_bad14 = _extras14(cfg, {
        "style", "dark", "width", "height", "rightOffset",
        "fontSize", "volumePane", "topMargin", "bars",
        "volume", "lines", "bands", "timeBands", "markers",
        "lineSeries", "ledger", "header", "seriesType",
        "candleColors", "priceRange", "edgeTags",
        "unavailable", "symbol", "symbol_usd",
        "instrument_usd", "pair_usd", "ticker_usd",
        "close_v2", "eur_close", "close_usd", "verdict_usd",
        "eligible2"}) or (
        isinstance(_get(cfg, "header"), dict)
        and _extras14(_get(cfg, "header"), {
            "instrument", "timeframe", "style", "direction",
            "score_value", "kind", "is_golden", "entry",
            "zone", "stop", "targets", "atr", "timestamp",
            "title", "playbook", "score", "tf"}))
    # Affix twins beside the exact claim (chart12c) are
    # read before the whitelist drops them.
    _twin_raw = {k: _get(cfg, k) for k in (
        "symbol", "symbol_usd", "instrument_usd",
        "pair_usd", "ticker_usd", "close_v2", "eur_close",
        "close_usd", "verdict_usd", "eligible2")}
    # Whitelist cfg/header keys (web5b): extra keys a caller
    # attached (tokens, paths, megabyte blobs) never ride the
    # embedded JSON; collections are bounded below.
    cfg = {k: _get(cfg, k) for k in (
        "style", "dark", "width", "height", "rightOffset",
        "fontSize", "volumePane", "topMargin", "bars", "volume",
        "lines", "bands", "timeBands", "markers", "lineSeries",
        "ledger", "header", "seriesType", "candleColors",
        "priceRange", "edgeTags", "unavailable")}
    if isinstance(_get(cfg, "header"), dict):
        _hdr = cfg["header"]
        cfg["header"] = {k: _get(_hdr, k) for k in (
            "instrument", "timeframe", "style", "direction",
            "score_value", "kind", "is_golden", "entry", "zone",
            "stop", "targets", "atr", "timestamp", "title",
            "playbook", "score", "tf")}
    width = _dim(_get(cfg, "width"), 1200, 320, 4000)
    height = _dim(_get(cfg, "height"), 1000, 240, 4000)
    dark = _get(cfg, "dark") is True
    theme = _THEMES[dark]
    header = _get(cfg, "header") if isinstance(
        _get(cfg, "header"), dict) else {}
    if isinstance(_get(cfg, "header"), dict):
        # Forged header stamp (web9c): a future/unparseable
        # timestamp dressed stale bars as current at the page
        # seam, bypassing build_render_model's stamp check.
        _ts_raw = _get(header, "timestamp")
        if _tz14_bad(_ts_raw):
            _extras_bad14 = True
        _ts_ok = ""
        if isinstance(_ts_raw, str):
            from datetime import datetime as _dt2
            from datetime import timezone as _tz2
            _cand = _text(_ts_raw, 64)
            _parsed2 = None
            for _fmt2 in ("%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M",
                          "%Y-%m-%d"):
                try:
                    _parsed2 = _dt2.strptime(_cand, _fmt2)
                    break
                except ValueError:
                    continue
            if _parsed2 is None:
                try:
                    _parsed2 = _dt2.fromisoformat(
                        _cand.replace("Z", "+00:00"))
                    if _parsed2.tzinfo is not None:
                        _off2 = _parsed2.utcoffset()
                        if _off2 is None or not (
                                -12 * 3600
                                <= _off2.total_seconds()
                                <= 14 * 3600) or (
                                _off2.total_seconds() % 60):
                            _parsed2 = None
                        else:
                            _parsed2 = _parsed2.astimezone(
                                _tz2.utc).replace(tzinfo=None)
                except ValueError:
                    _parsed2 = None
            if _parsed2 is not None and _parsed2.year >= 2000 \
                    and (_parsed2 - _dt2.now(_tz2.utc).replace(
                        tzinfo=None)).total_seconds() <= 120:
                _ts_ok = _cand
        header = dict(header)
        header["timestamp"] = _ts_ok
        cfg["header"] = header
    # Direct-page geometry/scale/clock (chart9c): gold bars
    # under EURUSD, hourly bars as M1, a long stop above
    # entry and an inverted/far zone all printed/drew as the
    # plan — the builders judged these, this seam must too.
    from .safe_json import clean_bar_dicts as _cbd0
    _bars_raw12 = _materialize12(_get(cfg, "bars"), 20000)
    _restore12()
    cfg = dict(cfg)
    cfg["bars"] = _bars_raw12
    _bars0 = _cbd0(_bars_raw12)
    _closes0 = sorted(b["close"] for b in _bars0
                      if _exact(b.get("close")))
    _med0 = _closes0[len(_closes0) // 2] if _closes0 else None
    _inst0 = _symbol(_get(header, "instrument"))
    _tf0 = _tf(_get(header, "timeframe")) or _tf(_get(header, "tf"))
    _forged0 = any(
        isinstance(_b, dict)
        and _tz14_bad(_get(_b, "time"))
        for _b in _bars_raw12) or bool(_bars0) and (
        (_med0 is not None
         and not _scale_ok11(_inst0, _med0))
        or not tv_page._spacing_ok(
            [b["time"] for b in _bars0
             if isinstance(b.get("time"), int)], _tf0))
    # Fresh stamp vs drawn bars (web11c): a stamp 30d after
    # the last drawn bar dressed stale bars as current; the
    # tv seam cross-checks its fresh line, this seam did not.
    if _bars0 and header.get("timestamp"):
        from datetime import datetime as _dt11
        from datetime import timezone as _tz11
        _stamp11 = None
        for _fmt11 in ("%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M",
                       "%Y-%m-%d"):
            try:
                _stamp11 = _dt11.strptime(
                    header["timestamp"], _fmt11)
                break
            except ValueError:
                continue
        if _stamp11 is None:
            try:
                _stamp11 = _dt11.fromisoformat(
                    header["timestamp"].replace("Z", "+00:00"))
                if _stamp11.tzinfo is not None:
                    _stamp11 = _stamp11.astimezone(
                        _tz11.utc).replace(tzinfo=None)
            except ValueError:
                _stamp11 = None
        _bar_times11 = [b["time"] for b in _bars0
                        if isinstance(b.get("time"), int)]
        if _stamp11 is not None and _bar_times11:
            _epoch11 = _stamp11.replace(
                tzinfo=_tz11.utc).timestamp()
            if _epoch11 - max(_bar_times11) > 4 * 86400 or \
                    _epoch11 < min(_bar_times11) - 4 * 86400:
                header = dict(header)
                header["timestamp"] = ""
                cfg["header"] = header
    header = dict(header)
    _d0 = _direction(_get(header, "direction"))
    _entry0, _stop0 = _price(_get(header, "entry")), \
        _price(_get(header, "stop"))
    if _forged0:
        cfg = dict(cfg)
        cfg["bars"] = []
        for _k in ("lines", "bands", "timeBands", "markers",
                   "lineSeries", "edgeTags"):
            cfg[_k] = []
        cfg["volume"] = None
        _entry0 = _stop0 = None
        header["targets"] = []
        header["zone"] = [None, None]
        header["is_golden"] = False
    if _entry0 is not None and (
            not _scale_ok11(_inst0, _entry0)
            or (_med0 is not None and not (
                _med0 / 2 <= _entry0 <= _med0 * 2))):
        # Entry at a foreign scale / far from the drawn
        # bars (web13c) is another series' plan.
        _d0 = 0
        _entry0 = _stop0 = None
        header["targets"] = []
        header["zone"] = [None, None]
        header["is_golden"] = False
    if _d0 and _entry0 is not None and _stop0 is not None and (
            _stop0 >= _entry0 if _d0 > 0 else _stop0 <= _entry0):
        _stop0 = None
    if not _d0:
        _stop0 = None
        header["targets"] = []
    _raw_t0 = _get(header, "targets")
    _tgts0 = []
    if _d0 and _entry0 is not None and isinstance(
            _raw_t0, (list, tuple)):
        for _t in _seq(_raw_t0, 20):
            _tp = _price(_t)
            _prev = _tgts0[-1] if _tgts0 else _entry0
            if _tp is not None and (
                    _tp > _prev if _d0 > 0 else _tp < _prev):
                _tgts0.append(_tp)
    header["entry"], header["stop"] = _entry0, _stop0
    header["targets"] = _tgts0
    _zone0 = _get(header, "zone")
    _zlo = _price(_zone0[0]) if isinstance(
        _zone0, (list, tuple)) and len(_zone0) >= 2 else None
    _zhi = _price(_zone0[1]) if isinstance(
        _zone0, (list, tuple)) and len(_zone0) >= 2 else None
    if _zlo is None or _zhi is None or not _zlo < _zhi or (
            _entry0 is not None and not (
                _entry0 / 2 <= _zlo and _zhi <= _entry0 * 2)) or (
            _med0 is not None and not _forged0 and not (
                _med0 / 2 <= _zlo and _zhi <= _med0 * 2)):
        header["zone"] = [None, None]
    else:
        header["zone"] = [_zlo, _zhi]
    _sv0 = _exact(_get(header, "score_value"))
    header["score_value"] = _sv0 if _sv0 is not None and \
        0 <= _sv0 <= 100 else None
    if "direction" in header:
        header["direction"] = _d0
    _atr0 = _exact(_get(header, "atr"))
    header["atr"] = _atr0 if _atr0 is not None and \
        0 < _atr0 <= 1e6 else None
    cfg["header"] = header
    _raw_ledger = _materialize12(_get(cfg, "ledger"), 5001)
    _restore12()
    ledger = [_text(x, 500)
              for x in _raw_ledger[:50]
              if isinstance(x, str)]
    if len(_raw_ledger) > 50:
        # Truncation hiding dissent (web11c): a revoked line
        # past the cap dropped silently beside the agree head.
        ledger = ledger[:49] + [
            (f"Ledger truncated: {len(_raw_ledger) - 49} "
             "line(s) not shown and may dissent.")]
    # Phrase/twin dissent (chart12c): a ledger line
    # "broker rejected it" or a foreign symbol twin
    # beside the LONG arrow rendered a clean plan.
    _dissent12 = _extras_bad14 or any(
        _phrase12(x) for x in ledger) or any(
        _container14(x) for x in _raw_ledger[:50]) or \
        _phrase12(_get(header, "title"))
    for _k in ("symbol_usd", "instrument_usd", "pair_usd",
               "ticker_usd", "verdict_usd"):
        _v = _twin_raw.get(_k)
        if isinstance(_v, str) and _v.strip() and \
                _symbol(_v).upper() not in (
                    _symbol(_get(header, "instrument"))
                    .upper(), "TAKE"):
            _dissent12 = True
    if _twin_raw.get("eligible2") is False:
        _dissent12 = True
    for _k in ("close_v2", "eur_close", "close_usd"):
        _v = _price(_twin_raw.get(_k))
        if _v is not None and (_med0 is None or not
                               _med0 / 2 <= _v
                               <= _med0 * 2):
            _dissent12 = True
    if _dissent12:
        header = dict(header)
        header["direction"] = 0
        header["entry"] = header["stop"] = None
        header["targets"] = []
        header["is_golden"] = False
        cfg = dict(cfg)
        cfg["header"] = header
        cfg["lines"] = []
    style = _plain(_get(cfg, "style")) or ""
    if style == "signal" and _get(header, "direction") is not None:
        d = _direction(_get(header, "direction"))
        tint = "#e9f6f3" if d == 1 else "#fdecea" if d == -1 \
            else theme["bg"]
        dir_col = "#1b7f75" if d == 1 else "#d43d3a" if d == -1 \
            else theme["muted"]
        arrow = "▲ LONG" if d == 1 else "▼ SHORT" if d == -1 \
            else "FLAT"
        _score0 = _exact(_get(header, "score_value"))
        golden = "  ★ GOLDEN" if (
            _get(header, "is_golden") is True and d != 0
            and _score0 is not None
            and 60 <= _score0 <= 100) else ""
        entry, stop = _exact(_get(header, "entry")), \
            _exact(_get(header, "stop"))
        risk = abs(entry - stop) if entry is not None \
            and stop is not None else 0.0
        risk_txt = f"STOP&nbsp;&nbsp;{_fmt(stop)}" if d else \
            "no direction — no plan"
        atr = _exact(_get(header, "atr"))
        if atr is not None and atr > 0 and risk > 0:
            risk_txt += (f"&nbsp;&nbsp;&nbsp;risk {risk:.1f} "
                         f"({risk / atr:.2f}× ATR)")
        raw_targets = _get(header, "targets")
        targets = "&nbsp;&nbsp;&nbsp;&nbsp;".join(
            f"T{j + 1} {_fmt(t)}"
            for j, t in enumerate(_seq(raw_targets, 10))
            if _exact(t) is not None) \
            if d and isinstance(raw_targets,
                                (list, tuple)) else ""
        zone = _get(header, "zone")
        zone_txt = ""
        if isinstance(zone, (list, tuple)) and len(zone) >= 2 \
                and _exact(zone[0]) is not None \
                and _exact(zone[1]) is not None:
            zone_txt = (f'<span style="color:{theme["fg"]};'
                        f'font-size:22px">&nbsp;&nbsp;zone '
                        f'{_fmt(zone[0])}–{_fmt(zone[1])}</span>')
        score = _exact(_get(header, "score_value"))
        # 59.6 printed "score 60" dressed a sub-GOLDEN score
        # as the threshold (chart9c): print the measured
        # value, never a rounded-up one.
        score_txt = f"score {score:g}" if score is not None \
            and 0 <= score <= 100 else "score —"
        header_html = (
            f'<div class="signal-hdr" style="background:{tint}">'
            f'<span class="score">{score_txt}</span>'
            f'<div class="dir" style="color:{dir_col}">{arrow} '
            f'{_esc(_get(header, "instrument", ""))}{golden}</div>'
            f'<div class="lv" style="color:#8a6d00">ENTRY&nbsp;&nbsp;'
            f'{_fmt(entry)}{zone_txt}</div>'
            f'<div class="lv" style="color:#d43d3a">{risk_txt}</div>'
            + (f'<div class="lv" style="color:#1b7f75">{targets}</div>'
               if targets else "")
            + f'<div class="sub">{_esc(_get(header, "kind", ""))} · '
              f'{_esc(_get(header, "timestamp", ""))}</div></div>')
        header_h = 264 if targets else 216
    elif style == "signal":
        header_html = (
            f'<div class="signal-hdr"><div class="dir">'
            f'{_esc(_get(header, "instrument", ""))} · '
            f'{_esc(_get(header, "timeframe", ""))}</div>'
            f'<div class="sub">market read · '
            f'{_esc(_get(header, "timestamp", ""))}</div></div>')
        header_h = 170
    else:
        title = _get(header, "title") or " · ".join(
            x for x in (_get(header, "timeframe"),
                        str(_get(header, "style", "")).replace("_", "-"),
                        _get(header, "timestamp"))
            if isinstance(x, str) and x)
        bits = " · ".join(x for x in (_get(header, "playbook"),
                                      _get(header, "score"))
                          if isinstance(x, str) and x)
        from .safe_json import clean_bar_dicts
        bars = clean_bar_dicts(_get(cfg, "bars"))
        ohlc = ""
        if bars:
            last = bars[-1]
            chg = last["close"] - last["open"]
            col = _UP if chg >= 0 else _DOWN
            ohlc = (f"O <b>{_fmt(last['open'])}</b> · "
                    f"H <b>{_fmt(last['high'])}</b> · "
                    f"L <b>{_fmt(last['low'])}</b> · "
                    f"C <b style='color:{col}'>"
                    f"{_fmt(last['close'])}</b>")
        header_html = (
            f'<div class="hdr"><div class="row1">'
            f'<span class="sym">{_esc(_get(header, "instrument", ""))}'
            f'</span><span class="dim">{_esc(bits)}</span>'
            f'<span class="role">{_esc(title)}</span></div>'
            f'<div class="ohlc">{ohlc}</div></div>')
        header_h = 96
    ledger_html = ""
    ledger_h = 0
    if ledger and style != "signal":
        rows = -(-len(ledger) // 2)
        ledger_h = 16 + 22 * rows
        ledger_html = '<div class="ledger">' + "".join(
            f"<div>{_esc(line)}</div>" for line in ledger) + "</div>"
    foot_h = 30
    chart_h = max(120, height - header_h - ledger_h - foot_h)
    chart_cfg = dict(cfg)
    from .safe_json import clean_bar_dicts as _clean_bars
    chart_cfg["bars"] = _clean_bars(_get(cfg, "bars"))[:2000]
    for _k, _cap in (("lines", 500), ("bands", 200),
                     ("timeBands", 500), ("markers", 500),
                     ("lineSeries", 50), ("edgeTags", 200),
                     ("volume", 2000)):
        _v = _get(chart_cfg, _k)
        chart_cfg[_k] = _seq(_v, _cap) if isinstance(
            _v, (list, tuple)) else _v
    # Deep whitelist: shallow caps let extra keys (token/path)
    # inside line/marker/series dicts ride the embedded JSON.
    _deep = tv_page._clean_cfg(chart_cfg)
    for _k in ("bars", "volume", "lines", "lineSeries",
               "subSeries", "bands", "timeBands", "markers",
               "edgeTags", "priceRange", "candleColors",
               "seriesType", "volumePane", "rightOffset",
               "topMargin"):
        if _k in _deep:
            chart_cfg[_k] = _deep[_k]
    # Header strings ride the embedded JSON too (web8c):
    # a compound-secret title was redacted in the HTML
    # header but verbatim in chart-cfg.
    if isinstance(_get(chart_cfg, "header"), dict):
        chart_cfg["header"] = {
            k: _text(v, 512) if isinstance(v, str) else v
            for k, v in chart_cfg["header"].items()}
    chart_cfg["width"] = width - 8
    chart_cfg["height"] = chart_h
    chart_cfg["ledger"] = ledger
    if isinstance(_get(cfg, "unavailable"), str) \
            and cfg["unavailable"]:
        body_chart = (f'<div class="msg" style="height:{chart_h}px">'
                      f'{_esc(_get(cfg, "unavailable"))}</div>')
        scripts = ""
    else:
        body_chart = (f'<div id="chart" style="width:{width - 8}px;'
                      f'height:{chart_h}px;margin:0 4px"></div>')
        scripts = (
            f"<script>{tv_page.lwc_js()}</script>"
            f'<script id="chart-cfg" type="application/json">'
            f"{tv_page._json_for_html(chart_cfg)}</script>"
            f"<script>{tv_page.CHART_BUILDER_JS}</script>"
            "<script>(function(){const cfg=JSON.parse(document."
            "getElementById('chart-cfg').textContent);"
            "window.GsChart.build(document.getElementById('chart'),"
            "cfg,{interactive:false,dark:!!cfg.dark,"
            "fontSize:cfg.fontSize||15});})();</script>")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{_esc(_get(header, 'instrument', 'GoldenSwing'))} "
        f"{_esc(style)}</title>"
        f"<style>{_PAGE_CSS % theme}</style></head><body>"
        f"{header_html}{body_chart}{ledger_html}"
        '<div class="foot">TradingView Lightweight Charts™ · '
        "the journal record, rendered</div>"
        f"{scripts}</body></html>")


def screenshot_page(page: str, *, width: int, height: int):
    """(png, rung) or None — the shared screenshot ladder."""
    if forced_matplotlib() or not isinstance(page, str):
        return None
    return screenshot.screenshot_html(
        page, width=_dim(width, 1200, 320, 4000),
        height=_dim(height, 1000, 240, 4000))


def stamp(png: bytes, rung: str | None) -> bytes:
    # Strip pre-existing Software/Renderer text chunks first: a
    # forged tEXt already in the PNG left duplicate provenance
    # chunks whose winner depended on the reader. A junk rung
    # (newlines, forged labels) is the fallback stamp, never text.
    import re as _re
    import struct as _struct
    import zlib
    # The ladder's rung label is "<kind>:<exe-name>"
    # (screenshot_html) — the colon is part of the real
    # label; rejecting it stamped every JS render as
    # matplotlib-fallback.  Spaces/newlines (forged labels)
    # still refuse.
    rung = _plain(rung)
    clean_rung = rung if rung is not None and _re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}", rung) else None
    if isinstance(png, (bytes, bytearray)):
        png = bytes(png) if type(png) is bytes else \
            bytearray.__getitem__(png, slice(None))
        png = bytes(png)
    if isinstance(png, bytes) and \
            png[:8] == b"\x89PNG\r\n\x1a\n":
        out = bytearray(png[:8])
        pos = 8
        ok = True
        while pos + 12 <= len(png):
            length = _struct.unpack(">I", png[pos:pos + 4])[0]
            if length > len(png) - pos - 12:
                ok = False
                break
            ctype = bytes(png[pos + 4:pos + 8])
            data = bytes(png[pos + 8:pos + 8 + length])
            # Every pre-existing text chunk is dropped: a
            # Comment/zTXt chunk carried a credential into
            # the stamped artifact (chart7c).
            crc_ok = _struct.unpack(
                ">I", png[pos + 8 + length:pos + 12 + length])[0] \
                == zlib.crc32(ctype + data) & 0xFFFFFFFF
            if crc_ok and ctype not in (b"tEXt", b"zTXt", b"iTXt"):
                out += png[pos:pos + 12 + length]
            pos += 12 + length
            if ctype == b"IEND":
                break
        if ok:
            png = bytes(out)
    return screenshot.stamp_png_text(png, {
        "Software": "GoldenSwing charts",
        "Renderer": (f"lightweight-charts-{tv_page.LWC_VERSION}"
                     f"+{clean_rung}" if clean_rung
                     else "matplotlib-fallback")})


# ---------------------------------------------------------------- bento
def _bento_fin(x):
    # Exact finite measurement: str/bytes/bool/NaN/inf, 10**400
    # (float() OverflowError) and absurd magnitudes (1e308 ->
    # 309-digit card numbers) are unavailable, never rendered.
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(int.__int__(x)) if isinstance(x, int) \
            else float.__float__(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) and abs(v) <= 1e15 else None


def _bento_count(x):
    v = _bento_fin(x)
    if v is None or v < 0 or v > 1_000_000_000 or v != int(v):
        return None
    return int(v)


def _fmt_r12(value: float) -> str:
    """R text that never dresses a hair under a line as
    the line itself (chart12c): 1.4999999R is not 1.50R."""
    dec = 2
    while dec < 10 and round(value, dec) * 2 == int(
            round(value, dec) * 2) \
            and round(value, dec) != value:
        dec += 2
    return f"{value:+.{dec}f}R"


def build_bento_model(stats: dict, *, kind: str,
                      ticker_text: str | None = None) -> dict:
    """The bento card model: every formatted string the desk /
    recap cards draw, computed ONCE here so the JS page and the
    matplotlib fallback render the same numbers and the same
    honesty language. ``kind`` is "desk" or "recap".

    Corrupt values are unavailable, never printed: a NaN P&L
    rendered "+nan", ``halted="false"`` read as a risk halt, a
    150% win rate and negative counts drew as fact. Absent P&L
    with no closes stays the real zero the contract names; a
    present-but-corrupt P&L is a dash."""
    _integrity14()
    kind = _plain(kind)
    if kind not in ("desk", "recap"):
        raise ValueError(f"unknown bento kind {kind!r}")
    if not isinstance(stats, dict):
        stats = {}
    _stats_extras14 = _extras14(stats, {
        "day", "pnl", "r_net", "trades", "wins", "losses",
        "win_rate", "open_positions", "equity", "balance",
        "currency", "drawdown_pct", "drawdown_limit",
        "halted", "halt_reason", "monthly_target",
        "month_pnl", "month_pct", "month_label",
        "pnl_unknown"})
    # Snapshot known keys once (lying dict, web5b).
    stats = {k: _get(stats, k) for k in (
        "day", "pnl", "r_net", "trades", "wins", "losses",
        "win_rate", "open_positions", "equity", "balance",
        "currency", "drawdown_pct", "drawdown_limit", "halted",
        "halt_reason", "monthly_target", "month_pnl",
        "month_pct", "month_label", "pnl_unknown")}
    def _line(v, cap=200):
        if not isinstance(v, str):
            return ""
        text = "".join(
            ch if ch.isprintable() and ch not in "\u2028\u2029"
            else " " for ch in str.__str__(v))
        text, _held = _protect12(" ".join(text.split()))
        text = _scrub13(text)
        return _unprotect12(redact_secret_text(_scrub12(
            _scrub11(_scrub12(_redact_compound(text))))),
            _held)[:cap]
    # Day is a real, non-future calendar date or absent: a
    # "2099-01-01"/"LIVE" day dressed stale stats as current.
    day = ""
    _day_raw = _line(stats.get("day"), 64)
    try:
        _parsed = _date.fromisoformat(_day_raw)
        if _parsed.isoformat() == _day_raw and \
                _parsed <= _date.today() + _td(days=2):
            day = _day_raw
    except ValueError:
        day = ""
    pnl_raw = stats.get("pnl")
    pnl = _bento_fin(pnl_raw)
    # Absent P&L is the real zero ONLY with no closes; with
    # closes it is unknown money, never +0.00.
    _trades_raw = _bento_count(stats.get("trades"))
    r_net = _bento_fin(stats.get("r_net"))
    # Nonzero P&L/R with no (or unreadable) closes is fabricated
    # money, never a hero number beside "nothing realized".
    _no_closes = not _trades_raw
    pnl_known = (pnl is not None or (
        pnl_raw is None and _no_closes)) and not (
        _no_closes and ((pnl not in (None, 0.0))
                        or (r_net not in (None, 0.0))))
    # Sign must agree with the decided book: all wins cannot
    # lose money, all losses cannot make it.
    _wins0 = _bento_count(stats.get("wins")) or 0
    _losses0 = _bento_count(stats.get("losses")) or 0
    if pnl is not None and pnl != 0.0 and (
            (_wins0 and not _losses0 and pnl < 0)
            or (_losses0 and not _wins0 and pnl > 0)):
        pnl_known = False
    if r_net is not None and pnl is not None and (
            (r_net > 0) != (pnl > 0) or (r_net < 0) != (pnl < 0)):
        # R and money cannot disagree in sign — including
        # through zero (web10c: +100 beside +0.00R).
        r_net = None
    if pnl is None:
        pnl = 0.0
    trades_raw = _trades_raw
    trades = trades_raw or 0
    wins_raw = _bento_count(stats.get("wins"))
    losses_raw = _bento_count(stats.get("losses"))
    wins = wins_raw or 0
    losses = losses_raw or 0
    book_unknown = False
    if wins + losses > trades:
        # Inconsistent book: counts are unknown, never
        # fabricated zeros dressed as an empty day.
        book_unknown = True
        trades = wins = losses = 0
    if trades_raw is None and stats.get("trades") is not None:
        book_unknown = True
    if trades and (wins_raw is None or losses_raw is None):
        # Absent W/L beside closes: "0W / 0L" and a win rate
        # would both be invented (web5b).
        book_unknown = True
    # R is bounded per closed trade and sign-consistent with
    # the decided book (wins are R>0, losses R<0 by construction).
    if r_net is not None and (
            not trades or abs(r_net) > 1e6 * trades
            or (wins and not losses and r_net <= 0)
            or (losses and not wins and r_net >= 0)
            or (trades and not wins and not losses
                and r_net != 0.0)):
        r_net = None
    win_rate = _bento_fin(stats.get("win_rate"))
    if win_rate is not None and not 0.0 <= win_rate <= 100.0:
        win_rate = None
    if not trades:
        win_rate = None
    # The rate must be reachable from W/L counts: fully decided
    # it must match; partially decided it must lie between the
    # decided-win floor and ceiling.
    if win_rate is not None and trades:
        lo = 100.0 * wins / trades
        hi = 100.0 * (wins + trades - wins - losses) / trades
        if not lo - 0.51 <= win_rate <= hi + 0.51:
            win_rate = None
    if book_unknown:
        win_rate = None
    open_positions = _bento_count(stats.get("open_positions"))
    if open_positions is not None and open_positions > 1_000_000:
        open_positions = None
    equity = _bento_fin(stats.get("equity"))
    balance = _bento_fin(stats.get("balance"))
    if open_positions == 0 and equity is not None \
            and balance is not None and abs(
                equity - balance) > max(0.01, abs(balance) * 1e-9):
        # Flat book: equity IS balance (web10c). A doubled
        # or collapsed equity beside 0 open is forged.
        equity = None
    _cur = _line(stats.get("currency"), 16)
    # A forged "LIVE +999" currency printed as a hero sub-line.
    currency = _cur.upper() if len(_cur) == 3 \
        and _cur.isalpha() and _cur.isascii() else ""
    drawdown = _bento_fin(stats.get("drawdown_pct"))
    if drawdown is not None and not 0.0 <= drawdown <= 1.0:
        drawdown = None
    limit = _bento_fin(stats.get("drawdown_limit"))
    if limit is None or not 0.0 < limit <= 1.0:
        limit = 0.15
    halted = stats.get("halted") is True
    halt_reason = _line(stats.get("halt_reason"), 200)
    if any(c in halt_reason for c in "/\\=") or any(
            w in halt_reason.lower() for w in
            ("token", "password", "secret", "credential",
             "bearer", "api key", "apikey", "session", "jwt",
             "seed phrase", "mnemonic", "[redacted]")):
        halt_reason = ""  # path/credential-shaped, not a reason
    target = _bento_fin(stats.get("monthly_target"))
    if target is not None and target <= 0:
        target = None
    month_pnl = _bento_fin(stats.get("month_pnl"))
    month_pct = _bento_fin(stats.get("month_pct"))
    month_label = _line(stats.get("month_label"), 32)
    import re as _re_month
    if not _re_month.fullmatch(
            r"[A-Za-z]{3,9}( \d{4})?", month_label or ""):
        month_label = ''
    if not pnl_known:
        pnl_sub = "P&L unavailable — journal read corrupt"
    elif book_unknown:
        pnl_sub = "trade counts unavailable — journal read corrupt"
    elif trades:
        r_txt = (_fmt_r12(r_net) + " · "
                 if r_net is not None else "")
        pnl_sub = f"{r_txt}{trades} closed · {wins}W / {losses}L"
        _pnl_unk = _bento_count(stats.get("pnl_unknown")) or 0
        if _pnl_unk:
            pnl_sub += f" · {_pnl_unk} PnL unknown excluded"
    else:
        pnl_sub = "no closed trades — nothing realized"
    if currency:
        pnl_sub = currency + " · " + pnl_sub
    # Ticker (web5b): a scrub-altered ticker is absent, but a
    # merely LONG one is bounded — comparing the 256-capped
    # clean against the full normalized text dropped every
    # over-cap ticker to None instead of truncating it.  Pure
    # truncation is exact-prefix at the cap; a claim/secret
    # scrub inside the cap breaks the prefix (or leaves a
    # redaction) and still drops the ticker whole.
    _ticker_clean = _line(ticker_text, 256) \
        if isinstance(ticker_text, str) else ""
    _ticker_norm = " ".join(
        str.__str__(ticker_text).split()) \
        if isinstance(ticker_text, str) else ""
    _ticker_ok = bool(_ticker_clean) and (
        _ticker_clean == _ticker_norm
        or (len(_ticker_clean) == 256
            and _ticker_norm.startswith(_ticker_clean))) \
        and "[redacted]" not in _ticker_clean \
        and not _phrase12(_ticker_clean) \
        and not _stats_extras14 \
        and not any(w in _ticker_clean.upper().split()
                    for w in ("TAKE", "LONG", "SHORT",
                              "BUY", "SELL"))
    model: dict = {
        "kind": kind, "day": day,
        "width": 1200, "height": 627 if kind == "desk" else 700,
        "halted": halted,
        "halt_badge": ("RISK HALT ACTIVE"
                       + (f" — {halt_reason[:80]}" if halt_reason
                          else "")) if halted else None,
        "pnl": pnl if pnl_known else None,
        "pnl_text": f"{pnl:+,.2f}" if pnl_known else "—",
        "pnl_sub": pnl_sub,
        "win_rate_text": (None if win_rate is None
                          else f"{win_rate:.0f}%"),
        "win_rate_sub": f"{wins}W / {losses}L of {trades} closed",
        "win_rate_unavailable": (
            "no closed trades this day" if not trades else
            "win rate unavailable — journal read corrupt"),
        "trades": trades, "wins": wins, "losses": losses,
        "open_positions": open_positions,
        "equity": equity, "balance": balance,
        "equity_text": (None if equity is None
                        else f"{equity:,.2f}"),
        "equity_sub": None,
        "equity_unavailable": "account read n/a",
        "drawdown": drawdown, "drawdown_limit": limit,
        "drawdown_label": f"DAY DRAWDOWN vs {limit:.0%} DAILY HALT",
        "ticker_text": _ticker_clean if _ticker_ok else None,
    }
    if equity is not None and balance is not None:
        bal = f"bal {balance:,.2f}"
        if currency:
            bal += " " + currency
        model["equity_sub"] = bal
    if kind == "desk":
        sub = "closed" if trades else "nothing closed"
        if trades and open_positions is not None:
            sub += f" · {open_positions} open"
        model["trades_sub"] = sub
    else:
        model["open_text"] = (None if open_positions is None
                              else str(open_positions))
        model["open_unavailable"] = "read n/a"
    if target is not None:
        lab = "MONTH TARGET"
        if month_label:
            lab += " — " + month_label.upper()
        # % must agree with month P&L / target; a contradicting
        # percent is unavailable, never drawn as progress.
        pct_ok = month_pnl is not None and month_pct is not None \
            and abs(month_pct) <= 1e6 \
            and abs(month_pct - 100.0 * month_pnl / target) <= 0.51
        strip = {"label": lab,
                 "pct": month_pct if pct_ok else None,
                 "unavailable": not pct_ok}
        if not strip["unavailable"]:
            strip["pct_text"] = f"{month_pct:+.0f}%"
            amt = f"{month_pnl:+,.2f} of {target:,.2f}"
            if currency:
                amt += " " + currency
            strip["amount_text"] = amt
        model["target"] = strip
    else:
        model["target"] = None
    if equity is not None and balance is not None \
            and balance > 0 \
            and equity < balance * (1.0 - limit) \
            and drawdown is not None and drawdown < limit \
            and not halted:
        # Equity collapsed vs balance beside "15% of room"
        # (web8c) is the negative-equity forgery one step up.
        drawdown = None
        model["drawdown"] = None
    if equity is not None and equity < 0 and drawdown is not None \
            and drawdown < limit and not halted:
        # Negative equity beside "15% of room" is a forged
        # all-clear (web7c): the pair contradicts, drawdown
        # reads unavailable, never room to trade.
        drawdown = None
        model["drawdown"] = None
    if drawdown is None:
        model["drawdown_unavailable"] = (
            "drawdown unavailable — no day-start balance recorded")
    else:
        dd = drawdown
        model["drawdown_text"] = f"{dd:.1%}"
        model["drawdown_frac"] = max(0.0, min(1.0, dd / limit))
        if halted:
            model["drawdown_state"] = "HALTED"
            model["drawdown_state_down"] = True
        elif dd >= limit:
            model["drawdown_state"] = "at / over the halt"
            model["drawdown_state_down"] = True
        else:
            model["drawdown_state"] = f"{limit - dd:.1%} of room"
            model["drawdown_state_down"] = False
    return model


_BENTO_CSS = """
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{font-family:-apple-system,'Segoe UI',Roboto,'Helvetica Neue',
Arial,sans-serif;background:#ffffff;color:#131722;overflow:hidden;
padding:20px 24px 14px;height:100vh;display:flex;flex-direction:column}
.hdr{display:flex;align-items:baseline;gap:18px;
border-bottom:2px solid #e6e8ee;padding-bottom:12px}
.wordmark{font-size:30px;font-weight:800;letter-spacing:.03em}
.sub{font-size:17px;font-weight:700;color:#6e7686;letter-spacing:.08em}
.day{margin-left:auto;font-family:ui-monospace,monospace;
font-size:19px;color:#6e7686}
.halt{text-align:center;color:#ef5350;font-weight:800;
font-size:17px;margin-top:10px}
.grid{display:grid;grid-template-columns:1.45fr 1fr;gap:14px;
margin-top:14px;flex:1;min-height:0}
.tile{background:#f7f8fa;border:1px solid #e6e8ee;border-radius:14px;
padding:14px 20px;overflow:hidden}
.label{font-size:14px;font-weight:800;letter-spacing:.09em;
color:#6e7686}
.hero{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:60px;font-weight:800;text-align:center;margin:12px 0 4px;
font-variant-numeric:tabular-nums}
.hero-sub{text-align:center;font-size:17px}
.big{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:44px;font-weight:800;text-align:center;margin:8px 0 2px;
font-variant-numeric:tabular-nums}
.mid{font-family:ui-monospace,'DejaVu Sans Mono',monospace;
font-size:36px;font-weight:800;text-align:center;margin:6px 0 2px;
font-variant-numeric:tabular-nums}
.tile-sub{text-align:center;color:#6e7686;font-size:15px}
.dash{font-family:ui-monospace,monospace;font-size:38px;
font-weight:800;text-align:center;color:#6e7686;margin:6px 0 0}
.right{display:grid;grid-template-rows:1fr 1fr;gap:14px}
.pair{display:grid;grid-template-columns:1fr 1.5fr;gap:14px}
.strip{margin-top:12px;padding:12px 20px;display:flex;align-items:center;gap:18px}
.strip .label{white-space:nowrap}
.bar{position:relative;flex:1;height:16px;background:#e6e8ee;
border-radius:4px}
.bar .fill{position:absolute;left:0;top:0;bottom:0;background:#9aa3b2;
border-radius:4px}
.bar .fill.down{background:#ef5350}
.bar .tick{position:absolute;right:0;top:-6px;bottom:-6px;width:3px;
background:#ef5350}
.bar .tick.neutral{background:#6e7686}
.bar .tick-lab{position:absolute;right:0;top:-24px;font-size:11px;
font-weight:800;color:#ef5350}
.mono{font-family:ui-monospace,monospace;font-variant-numeric:
tabular-nums}
.ticker{text-align:center;font-family:ui-monospace,monospace;
font-size:18px}
.foot{margin-top:12px;color:#6e7686;font-size:15px}
.dd-num{font-size:20px;font-weight:800}
.dd-state{color:#6e7686;font-size:14px;text-align:right}
.dd-state.down{color:#ef5350}
"""


def build_bento_page(model: dict) -> str:
    """The desk/recap bento card as a self-contained HTML page
    (Magic UI Bento Grid composition, one accent: P&L sign).

    A forged model cannot inject markup or extra keys (web5b):
    fields are whitelisted/bounded, trades is an exact count,
    bar fractions are exact clamped numbers."""
    if not isinstance(model, dict):
        model = {}
    model = {k: _get(model, k) for k in (
        "kind", "day", "width", "height", "halted", "halt_badge",
        "pnl", "pnl_text", "pnl_sub", "win_rate_text",
        "win_rate_sub", "win_rate_unavailable", "trades", "wins",
        "losses", "open_positions", "equity", "balance",
        "equity_text", "equity_sub", "equity_unavailable",
        "drawdown", "drawdown_limit", "drawdown_label",
        "ticker_text", "trades_sub", "open_text",
        "open_unavailable", "target", "drawdown_unavailable",
        "drawdown_text", "drawdown_frac", "drawdown_state",
        "drawdown_state_down")}
    kind = _plain(model["kind"])
    kind = kind if kind in ("desk", "recap") else "desk"
    model["kind"] = kind
    # Forged display texts are re-derived / shape-checked: a
    # model carrying pnl=-5 beside "+999,999", day "LIVE NOW" or
    # a halt badge with halted=False printed as fact.
    import re as _re
    _day = _get(model, "day")
    try:
        _parsed = _date.fromisoformat(_day) \
            if isinstance(_day, str) else None
    except ValueError:
        _parsed = None
    model["day"] = _day if _parsed is not None \
        and _parsed.isoformat() == _day \
        and _parsed <= _date.today() + _td(days=2) else ""
    _pnl0 = _bento_fin(_get(model, "pnl"))
    model["pnl_text"] = f"{_pnl0:+,.2f}" if _pnl0 is not None else "—"
    _wr = _get(model, "win_rate_text")
    if not (isinstance(_wr, str)
            and _re.fullmatch(r"\d{1,3}%", _wr)
            and int(_wr[:-1]) <= 100):
        model["win_rate_text"] = None
    if _get(model, "halted") is not True or not (
            isinstance(_get(model, "halt_badge"), str)
            and model["halt_badge"].startswith("RISK HALT ACTIVE")):
        model["halt_badge"] = None
    _ddt = _get(model, "drawdown_text")
    if not (isinstance(_ddt, str)
            and _re.fullmatch(r"\d+(\.\d+)?%", _ddt)):
        model["drawdown_text"] = "—"
        if not _get(model, "drawdown_unavailable"):
            model["drawdown_unavailable"] = \
                "drawdown unavailable — no day-start balance recorded"
    _dds = _get(model, "drawdown_state")
    if not (isinstance(_dds, str) and (
            _dds in ("HALTED", "at / over the halt")
            or _re.fullmatch(r"\d+(\.\d+)?% of room", _dds))):
        model["drawdown_state"] = ""
    _trades = _bento_count(_get(model, "trades"))
    model["trades"] = _trades if _trades is not None else "—"
    _frac = _exact(_get(model, "drawdown_frac"))
    model["drawdown_frac"] = max(
        0.0, min(1.0, _frac)) if _frac is not None else 0.0
    model["drawdown_state_down"] = \
        _get(model, "drawdown_state_down") is True
    _tgt = _get(model, "target")
    if isinstance(_tgt, dict):
        _pct = _exact(_get(_tgt, "pct"))
        model["target"] = {
            "label": _text(_get(_tgt, "label"), 64),
            "pct": _pct,
            "unavailable": _get(_tgt, "unavailable") is not False
            or _pct is None,
            "pct_text": (f"{_pct:+.0f}%" if _pct is not None
                         else ""),
            "amount_text": _text(_get(_tgt, "amount_text"), 128)}
    else:
        model["target"] = None
    for _k in ("win_rate_text", "equity_text", "open_text"):
        if not isinstance(_get(model, _k), str):
            model[_k] = None
    _pnl = _bento_fin(_get(model, "pnl"))
    _wins11 = _bento_count(_get(model, "wins")) or 0
    _losses11 = _bento_count(_get(model, "losses")) or 0
    if _pnl is not None and _pnl != 0.0 and (
            (_wins11 and not _losses11 and _pnl < 0)
            or (_losses11 and not _wins11 and _pnl > 0)):
        # All-wins book cannot lose money (web11c page seam;
        # the model builder already refused this shape).
        _pnl = None
        model["pnl_text"] = "—"
    model["pnl"] = _pnl
    # Every display text re-derives from the model's own
    # numbers (chart6c): shape-checked free text beside
    # contradicting counts printed 100% / 0.0% / TAKE as fact.
    _wins = _bento_count(_get(model, "wins"))
    _losses = _bento_count(_get(model, "losses"))
    _trades_n = _bento_count(_get(model, "trades"))
    if _trades_n and _wins is not None and _losses is not None \
            and _wins + _losses <= _trades_n:
        model["win_rate_text"] = f"{100.0 * _wins / _trades_n:.0f}%"
        model["win_rate_sub"] = (
            f"{_wins}W / {_losses}L of {_trades_n} closed")
    elif _trades_n == 0:
        model["win_rate_text"] = None
        model["win_rate_sub"] = "0W / 0L of 0 closed"
    else:
        model["win_rate_text"] = None
        model["win_rate_sub"] = "trade counts unavailable"
    if _pnl is None:
        model["pnl_sub"] = "P&L unavailable — journal read corrupt"
    elif _trades_n:
        _sub = _text(_get(model, "pnl_sub"), 200)
        _want = (f"{_trades_n} closed · {_wins or 0}W / "
                 f"{_losses or 0}L")
        # Honest currency/R prefix rides only when the counts
        # suffix agrees exactly with the model's numbers.
        _r_match = _re.search(r"([+-]\d+\.\d\d)R ·", _sub)
        _r_ok = _r_match is None or (
            _pnl is not None and _pnl != 0
            and (float(_r_match.group(1)) > 0) == (_pnl > 0))
        # R sign fighting the money sign is forged (web7c).
        model["pnl_sub"] = _sub if _r_ok and (_sub == _want or (
            _sub.endswith(" · " + _want)
            and _re.fullmatch(
                r"([A-Z]{3} · )?([+-]\d+\.\d\dR · )?"
                r"\d+ closed · \d+W / \d+L"
                r"( · \d+ PnL unknown excluded)?", _sub))) else _want
    else:
        model["pnl_sub"] = "no closed trades — nothing realized"
    _equity = _bento_fin(_get(model, "equity"))
    _bal0 = _bento_fin(_get(model, "balance"))
    if _bento_count(_get(model, "open_positions")) == 0 \
            and _equity is not None and _bal0 is not None \
            and abs(_equity - _bal0) > max(
                0.01, abs(_bal0) * 1e-9):
        _equity = None  # flat book equity is balance (web10c)
    model["equity"] = _equity
    model["equity_text"] = (None if _equity is None
                            else f"{_equity:,.2f}")
    _balance = _bento_fin(_get(model, "balance"))
    model["balance"] = _balance
    _eq_sub = _text(_get(model, "equity_sub"), 64)
    model["equity_sub"] = (
        _eq_sub if _balance is not None and _re.fullmatch(
            rf"bal {_balance:,.2f}( [A-Z]{{3}})?", _eq_sub)
        else f"bal {_balance:,.2f}" if _equity is not None
        and _balance is not None else None)
    _open = _bento_count(_get(model, "open_positions"))
    model["open_positions"] = _open
    model["open_text"] = None if _open is None else str(_open)
    _dd = _bento_fin(_get(model, "drawdown"))
    _limit = _bento_fin(_get(model, "drawdown_limit"))
    if _limit is None or not 0.0 < _limit <= 1.0:
        _limit = 0.15
    model["drawdown"] = _dd if _dd is not None \
        and 0.0 <= _dd <= 1.0 else None
    model["drawdown_limit"] = _limit
    model["drawdown_label"] = (
        f"DAY DRAWDOWN vs {_limit:.0%} DAILY HALT")
    if model["drawdown"] is not None:
        model["drawdown_text"] = f"{model['drawdown']:.1%}"
        model["drawdown_frac"] = max(
            0.0, min(1.0, model["drawdown"] / _limit))
        if _get(model, "halted") is True:
            model["drawdown_state"] = "HALTED"
            model["drawdown_state_down"] = True
        elif model["drawdown"] >= _limit:
            model["drawdown_state"] = "at / over the halt"
            model["drawdown_state_down"] = True
        else:
            model["drawdown_state"] = (
                f"{_limit - model['drawdown']:.1%} of room")
            model["drawdown_state_down"] = False
        model["drawdown_unavailable"] = None
    # Halt badge is the badge, never a free-text suffix;
    # ticker is a ticker, never a credential/verdict line.
    if _get(model, "halted") is True:
        model["halt_badge"] = "RISK HALT ACTIVE"
    _ticker = _text(_get(model, "ticker_text"), 256)
    model["ticker_text"] = _ticker if _ticker and \
        "[redacted]" not in _ticker and not any(
            w in _ticker.lower() for w in (
                "token", "secret", "password", "bearer",
                "credential", "api key", "apikey")) and not any(
            w in _ticker.upper().split() for w in (
                "TAKE", "LONG", "SHORT", "BUY", "SELL")) else None
    _target = _get(model, "target")
    if isinstance(_target, dict):
        _label = _text(_get(_target, "label"), 64)
        _target["label"] = _label if _re.fullmatch(
            r"MONTH TARGET( — [A-Z]{3,9}( \d{4})?)?",
            _label) else "MONTH TARGET"
        _amount = _text(_get(_target, "amount_text"), 128)
        _amt = _re.fullmatch(
            r"([+-]?[\d,]+\.\d{2}) of ([\d,]+\.\d{2})"
            r"( [A-Z]{3})?", _amount)
        _pct_v = _exact(_get(_target, "pct"))
        _amount_ok = False
        if _amt and _pct_v is not None:
            _num = float(_amt.group(1).replace(",", ""))
            _den = float(_amt.group(2).replace(",", ""))
            _amount_ok = _den > 0 and abs(
                _pct_v - 100.0 * _num / _den) <= 0.51
        _target["amount_text"] = _amount if _amount_ok else ""
        if not _amount_ok and not _target["unavailable"]:
            _target["unavailable"] = True
            _target["pct_text"] = ""
        model["target"] = _target
    # Free-text tiles are not a secret/verdict channel (web7c):
    # shape-checked numbers beside free text printed
    # "password=..." verbatim through _esc.
    for _k, _fallback in (
            ("trades_sub", "closed"),
            ("win_rate_unavailable", "no closed trades this day"),
            ("equity_unavailable", "account read n/a"),
            ("open_unavailable", "read n/a"),
            ("drawdown_unavailable",
             ("drawdown unavailable — no day-start balance "
              "recorded"))):
        _v = _text(_get(model, _k), 200)
        model[_k] = _v if _v and "[redacted]" not in _v \
            else (_fallback if _get(model, _k) else _v)
    if not _re.fullmatch(
            r"(closed|nothing closed)( · \d+ open)?",
            model["trades_sub"] or ""):
        model["trades_sub"] = "closed" if _trades_n else \
            "nothing closed"
    if _equity is not None and (
            _equity < 0 or (
                _balance is not None and _balance > 0
                and _equity < _balance * (1.0 - _limit))) \
            and model["drawdown"] is not None \
            and model["drawdown"] < _limit \
            and _get(model, "halted") is not True:
        model["drawdown"] = None
        model["drawdown_text"] = "—"
        model["drawdown_state"] = ""
        model["drawdown_unavailable"] = (
            "drawdown unavailable — no day-start balance "
            "recorded")
    accent = "#26a69a" if _pnl is not None and _pnl > 0 else \
        "#ef5350" if _pnl is not None and _pnl < 0 else "#6e7686"
    if kind == "desk":
        header = ('<span class="wordmark">GOLDENSWING</span>'
                  '<span class="sub">DAILY DESK</span>')
    else:
        header = ('<span class="wordmark" style="font-size:24px">'
                  "GOLDENSWING — DAILY RECAP</span>")
    halt = (f'<div class="halt">{_esc(model["halt_badge"])}</div>'
            if _get(model, "halt_badge") else "")
    if model["win_rate_text"] is None:
        wr = (f'<div class="dash">—</div><div class="tile-sub">'
              f'{_esc(model["win_rate_unavailable"])}</div>')
    else:
        wr = (f'<div class="big">{_esc(model["win_rate_text"])}</div>'
              f'<div class="tile-sub">'
              f'{_esc(model["win_rate_sub"])}</div>')
    if kind == "desk":
        left_small = (
            f'<div class="tile"><div class="label">TRADES</div>'
            f'<div class="mid">{model["trades"]}</div>'
            f'<div class="tile-sub">{_esc(model["trades_sub"])}'
            "</div></div>")
    elif model["open_text"] is None:
        left_small = (
            '<div class="tile"><div class="label">OPEN</div>'
            f'<div class="dash">—</div><div class="tile-sub">'
            f'{_esc(model["open_unavailable"])}</div></div>')
    else:
        left_small = (
            '<div class="tile"><div class="label">OPEN</div>'
            f'<div class="mid">{_esc(model["open_text"])}</div>'
            '<div class="tile-sub">positions</div></div>')
    if model["equity_text"] is None:
        equity = (
            '<div class="tile"><div class="label">EQUITY</div>'
            f'<div class="dash">—</div><div class="tile-sub">'
            f'{_esc(model["equity_unavailable"])}</div></div>')
    else:
        sub = (f'<div class="tile-sub">{_esc(model["equity_sub"])}'
               "</div>" if _get(model, "equity_sub") else "")
        equity = (
            '<div class="tile"><div class="label">EQUITY</div>'
            f'<div class="mid" style="font-size:27px">'
            f'{_esc(model["equity_text"])}</div>{sub}</div>')
    strips = ""
    target = _get(model, "target")
    if target is not None:
        if target["unavailable"]:
            body = ('<span style="color:#6e7686">— month-to-date '
                    "P&L unavailable</span>")
        else:
            frac = max(0.0, min(1.0, float(target["pct"]) / 100.0))
            body = (
                f'<div class="bar"><div class="fill" '
                f'style="width:{frac * 100:.1f}%"></div>'
                '<div class="tick neutral"></div></div>'
                f'<span class="mono" style="font-size:20px;'
                f'font-weight:800">{_esc(target["pct_text"])}</span>'
                f'<span class="mono" style="color:#6e7686">'
                f'{_esc(target["amount_text"])}</span>')
        strips += (f'<div class="tile strip"><span class="label">'
                   f'{_esc(target["label"])}</span>{body}</div>')
    if _get(model, "ticker_text"):
        strips += (f'<div class="tile strip ticker" '
                   f'style="justify-content:center">'
                   f'{_esc(model["ticker_text"])}</div>')
    if _get(model, "drawdown_unavailable"):
        dd_body = (f'<div style="text-align:center;color:#6e7686;'
                   f'font-size:17px;margin-top:14px">'
                   f'{_esc(model["drawdown_unavailable"])}</div>')
    else:
        down = model["drawdown_state_down"]
        dd_body = (
            '<div style="display:flex;align-items:center;gap:22px;'
            'margin-top:18px">'
            f'<div class="bar"><div class="fill'
            f'{" down" if down else ""}" '
            f'style="width:{model["drawdown_frac"] * 100:.1f}%">'
            '</div><div class="tick"></div>'
            '<div class="tick-lab">HALT</div></div>'
            f'<div><div class="mono dd-num">'
            f'{_esc(model["drawdown_text"])}</div>'
            f'<div class="dd-state{" down" if down else ""}">'
            f'{_esc(model["drawdown_state"])}</div></div></div>')
    foot = ('<div class="foot">Powered by Peacethefirst</div>'
            if kind == "desk" else "")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>GoldenSwing {kind}</title>"
        f"<style>{_BENTO_CSS}</style></head><body>"
        f'<div class="hdr">{header}<span class="day">'
        f'{_esc(model["day"])}</span></div>{halt}'
        '<div class="grid">'
        '<div class="tile"><div class="label">NET P&amp;L — '
        "CLOSED TRADES</div>"
        f'<div class="hero" style="color:{accent}">'
        f'{_esc(model["pnl_text"])}</div>'
        f'<div class="hero-sub">{_esc(model["pnl_sub"])}</div></div>'
        '<div class="right">'
        f'<div class="tile"><div class="label">WIN RATE</div>{wr}'
        "</div>"
        f'<div class="pair">{left_small}{equity}</div>'
        "</div></div>"
        f"{strips}"
        f'<div class="tile" style="margin-top:12px;padding:12px 20px">'
        f'<div class="label">{_esc(model["drawdown_label"])}</div>'
        f"{dd_body}</div>{foot}"
        '<script id="bento-model" type="application/json">'
        f"{tv_page._json_for_html(model)}</script>"
        "</body></html>")


def render_bento_png(model: dict):
    """(png, rung) for a bento model, or None for the fallback."""
    if not isinstance(model, dict):
        model = {}
    return screenshot_page(build_bento_page(model),
                           width=_get(model, "width"),
                           height=_get(model, "height"))


_freeze12((
    "build_render_model", "mt5_verdict_lines",
    "build_mt5_study_models", "build_chart_page",
    "build_bento_model", "build_bento_page",
    "render_bento_png", "screenshot_page", "stamp"))
