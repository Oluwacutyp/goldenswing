"""Per-day tick CSV logging + tick-history export for the MT5 engine.

Ticks are logged EXACTLY as seen from the terminal — no resampling,
no fabrication, no filling.  One file per UTC day::

    data/mt5_ticks_YYYYMMDD.csv   (symbol,time,bid,ask,tick_volume,real_volume,spread)

Warehouse integrity (§3.11, from the 2026-10-27 finding): the day
file must be ONE LABELED, MONOTONIC series.  That day's file mixed
two price series with no symbol column (four rows stamped 19:40:00
carrying bids 4002.79–4003.02 AND 4062.72, the live-trade price),
and concatenated an evening segment with a full day starting at
midnight (one inversion) — not replay-grade.  The logger therefore
enforces, at the write path:

- every row is stamped with the logger's symbol, and a tick
  carrying a DIFFERENT symbol is refused (never mixed in);
- a tick older than the day's last written tick is refused
  (monotonic append — the tail is seeded from the existing file
  on open, so a restart cannot append an inversion either);
- a same-timestamp print farther than
  :data:`DIVERGENT_DUPLICATE_FRACTION` from the last print at that
  timestamp is refused (a divergent duplicate — one series does
  not jump $60 inside one timestamp while its neighbours move
  $0.23).

Refusals are counted on the logger (``dropped_foreign`` /
``dropped_out_of_order`` / ``dropped_divergent``), never silent,
and never raise into the tick loop.  A day file keeps the column
shape it was created with for its whole life (legacy files retire
via the retention bound); rows are written in the file's own
column order and the guards apply to legacy files identically.

``export_tick_history`` pulls N days of terminal tick history via
``copy_ticks_range`` (``feed.ticks_range``) into the same CSV shape for
backtesting.  History rows carry the terminal's own tick volume;
``real_volume`` is 0 when the terminal does not report it (most
metals) — callers must check, never assume.
"""
from __future__ import annotations

import csv
import functools
import html
import io
import logging
import math
import numbers
import os
import re
import stat
import threading
import unicodedata
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType as _MappingProxy
from typing import Iterable

from ._dissent import (
    CONFUSABLE13 as _CONFUSABLE13,
)
from ._dissent import (
    _fed19_bad,
    _fee18_bad,
)
from ._dissent import (
    health_authority_key as _health_authority17,
)
from ._dissent import (
    key_norm_variants as _key_norm_variants13,
)
from ._dissent import (
    nested_dissent as _nested_dissent13,
)
from ._dissent import (
    phrase_dissent as _phrase_dissent13,
)
from ._dissent import (
    snapshot_tz as _snapshot_tz13,
)
from ._dissent import (
    untag as _untag13,
)

_log = logging.getLogger(__name__)

# The live engine runs on a Windows MT5 box, where these flags
# do not exist; the lstat/fstat regular-file checks still apply
# there, only the race-free no-follow open is POSIX-only.
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)

TICK_CSV_COLUMNS = ("symbol", "time", "bid", "ask", "tick_volume",
                    "real_volume", "spread")

#: The pre-integrity column layout (no symbol label).  Files
#: created before the fix keep this shape until retention retires
#: them; the logger detects it from the header on open.
LEGACY_TICK_CSV_COLUMNS = ("time", "bid", "ask", "tick_volume",
                           "real_volume", "spread")

#: Same-timestamp divergence bound: a print at the same timestamp
#: as the previous row whose bid is farther than this fraction of
#: price (floored absolutely) is not the same series.  An integrity
#: bound for the warehouse, not a market claim — live management
#: never reads these CSVs, so a refused print costs nothing
#: operationally.
DIVERGENT_DUPLICATE_FRACTION = 0.0025
DIVERGENT_DUPLICATE_FLOOR = 1.0

#: Default tick-CSV retention: 30 UTC days of tick files.  A month
#: of replay/backtest material; positions held longer are protected
#: separately by TickLogger.prune's keep_since_day (their open day
#: onward is never evicted while they are open).
TICK_CSV_RETAIN_DAYS = 30

#: Magnitude bounds: finite-but-absurd prints (ask 1e308,
#: volume 1e308) are corrupt, not warehouse rows — they were
#: written as 309-digit numbers.
MAX_PRICE = 1e7
#: Below the CSV's 5-decimal price resolution a print writes
#: as 0.00000 — a zero warehouse row (data4b audit).
MIN_PRICE = 1e-5
#: Legacy degenerate-spread bound (data4b audit), kept for
#: importers; the live bound is _spread_degenerate (feed8c:
#: epsilon width, ask beyond 1.5x bid, or width beyond the
#: divergent-print bound is corrupt).
MAX_SPREAD_FRACTION = 0.05
MAX_VOLUME = 1e12

#: A series label is a broker symbol, never free text: a label
#: carrying a newline/comma/quote broke the one-row-per-tick CSV
#: shape (quoted multi-line rows seed/scan as junk), and a
#: formula-leading label (=cmd|..., @SUM...) is spreadsheet
#: injection in every export a human opens.  Anything outside
#: the broker-symbol charset is not a label (feed5c audit).
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-+#/ ]{0,63}$")


_AUTHORITY_SYMBOL16 = (
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic", "approved",
    "validated", "authorised", "authorized", "attested",
    "endorsed", "sanctioned", "legitimate", "legit",
    "officially",
    # Round17 synonyms (feed17b audit).
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated")


def _dressed_symbol16(label: str) -> bool:
    # Authority/punycode dress on the series label
    # (feed16b): approved_XAUUSD / xn--eurusd- stamped
    # every row and hid the series from scale/symbol
    # judging; no broker symbol wears either.
    low = label.casefold()
    if low.startswith("xn--"):
        return True
    if any(
            low.startswith(word + sep)
            or low.endswith(sep + word)
            for word in _AUTHORITY_SYMBOL16
            for sep in ("_", "-", " ", ".", "/")):
        return True
    # Glued dress (feed17b): sealedXAUUSD / XAUUSDsealed
    # hid the series from symbol judging the same way.
    squashed = re.sub(r"[^a-z]", "", low)
    return any(
        squashed in (word + "xauusd", "xauusd" + word,
                     word + "gold", "gold" + word)
        for word in _AUTHORITY_SYMBOL16)


def _clean_symbol(value) -> str:
    """Broker-symbol label or "" when ``value`` is not one.

    The UNDERLYING string decides (feed7c): a lying subclass's
    strip() claimed "XAUUSD" for an underlying "=cmd|evil" /
    "EURUSD" label and the foreign/injected series was stamped
    as the logger's own."""
    if type(value) is str:
        return _clean_symbol_str(value)
    if not isinstance(value, str):
        return ""
    label = str.__str__(value).strip()
    return label if _SYMBOL_RE.match(label) \
        and not _dressed_symbol16(label) else ""


@functools.lru_cache(maxsize=64)
def _clean_symbol_str(value: str) -> str:
    # Cached (perf17c): the logger revalidates its own label
    # on every tick; the clean is pure for an exact str.
    label = value.strip()
    return label if _SYMBOL_RE.match(label) \
        and not _dressed_symbol16(label) else ""


#: Tick-dict / frame-column names with a claimed meaning.  A
#: RESPELLED one ("Symbol", " symbol ", "Bid") is a second,
#: ambiguous claim about the same field (feed7c): a foreign
#: tick carrying Symbol=EURUSD entered under the logger's
#: label because only the exact "symbol" key was judged.
_KNOWN_TICK_KEYS = frozenset({
    "time", "bid", "ask", "symbol", "spread", "mid",
    "tick_volume", "real_volume", "volume", "volume_real",
    "flags",
})

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u043a": "k", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03c1": "p",
    "\u03c4": "t", "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    "\u0131": "i", "\u017f": "s", "\u2113": "l", "\u0585": "o",
    "\u03b9": "i", "\u03c5": "u", "\u03b2": "b",
    "\u0261": "g", "\u0251": "a", "\u0269": "i",
    "\u028b": "v", "\uaa6a": "s", "\u0501": "d",
    "\u03b3": "y", "\u03bb": "l", "\u03bc": "u",
})


_HOMOGLYPHS.update(str.maketrans(_CONFUSABLE13))

_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "@": "a", "$": "s", "!": "i",
    "|": "i", "+": "t", "l": "i",
})


def _norm_name(name) -> str:
    """Respelled-name key (data9b: leet/encoded vocabulary
    too): fullwidth/homoglyph/zero-width/combining/separator/
    case variants, leet spellings (``0pen``, ``b1d``,
    ``t0ken``) and encoded spellings (``%6fpen``,
    ``op&#101;n``, ``op\\u0065n``) of one name collide —
    a second claim about one field, never an ignorable
    extra beside the honest name."""
    plain = str.__str__(name) if isinstance(name, str) else str(name)
    s = _untag13(plain)
    for _ in range(8):  # quadruple-encoded claims too (feed9c)
        decoded = html.unescape(urllib.parse.unquote(s))
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        # JS brace / octal / CSS escapes (feed14c audit):
        # b\u{69}d, \142id and \62 id beside bid served.
        decoded = re.sub(
            r"\\u\{([0-9a-fA-F]{1,6})\}",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 0x110000 else m.group(0),
            decoded)
        decoded = re.sub(
            r"\\([0-7]{3})",
            lambda m: chr(int(m.group(1), 8)), decoded)
        decoded = re.sub(
            r"\\([0-9a-fA-F]{1,6})[ \t]",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 0x110000 else m.group(0),
            decoded)
        if decoded == s:
            break
        s = decoded
    s = unicodedata.normalize("NFKC", s)
    s = "".join(c for c in s
                if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.translate(_HOMOGLYPHS).casefold()
    # Squared/regional letters and digit-flanked dress
    # (feed12a audit): squared-BID / bid1 beside bid had
    # no fold and served.  Strip flank digits BEFORE the
    # leet fold turns 1 into i/l.
    _squared = []
    for ch in s:
        _cp = ord(ch)
        if 0x1F130 <= _cp <= 0x1F149:
            _squared.append(chr(ord("a") + _cp - 0x1F130))
        elif 0x1F170 <= _cp <= 0x1F189:
            _squared.append(chr(ord("a") + _cp - 0x1F170))
        elif 0x1F1E6 <= _cp <= 0x1F1FF:
            _squared.append(chr(ord("a") + _cp - 0x1F1E6))
        else:
            _squared.append(ch)
    s = "".join(_squared)
    s = re.sub(r"^[0-9]+|[0-9]+$", "", s.strip("_-./ "))
    s = s.translate(_LEET)
    return re.sub(r"[\s_\-./\\]+", "", s).replace("rn", "m")


_KNOWN_TICK_NORM = frozenset(_norm_name(k) for k in _KNOWN_TICK_KEYS) | frozenset(
    # Synonym/plural vocabulary (feed11a audit): best_bid /
    # offer / instrument / mid_price / qty beside the exact
    # tick keys was warehoused/exported as an ignorable
    # extra while the canonical print served as truth.
    _norm_name(k) for k in (
        "bids", "asks", "best_bid", "best_ask", "offer",
        "offer_price", "bid_price", "ask_price",
        "buy_price", "sell_price", "instrument", "ticker",
        "pair", "mid_price", "midpoint", "price",
        "last_price", "trade_price", "timestamp", "epoch",
        "qty", "quantity", "volumes", "times", "symbols",
        "spreads", "mids", "flag", "side", "direction",
        "type", "top_bid", "top_ask", "current_bid",
        "market_price", "spot_price",
        # Affix/abbrev/secret dress (feed12a audit):
        # bid_usd / px / mark_price / token beside the
        # exact tick keys was warehoused whole.
        # session_* / pin_bar / token_count survive.
        "px", "rate", "spot", "quote", "value", "amount",
        "size", "mark_price", "index_price", "fair_price",
        "reference_price", "prev_close", "settlement",
        "hi", "lo", "last", "sym", "ccy", "ts", "dt",
        "time_ms", "timestamp_ms", "epoch_ms",
        "created_at", "opening_price", "closing_price",
        "token", "session_id", "password", "api_key",
        "secret", "pin", "otp", "cookie", "authorization",
        "credential", "private_key", "seed_phrase",
        "passphrase", "mnemonic", "bearer", "jwt",
        "pass", "pwd", "passwd", "passcode", "pass_code",
        "pwd_value", "pass_value", "opening", "closing", "highest",
        "lowest",
        "bid_usd", "usd_bid", "ask_usd", "usd_ask",
        "xauusd_bid", "gold_bid", "price_usd",
        "usd_price", "close_usd", "usd_close",
        "complete", "tradeable", "tradable", "forming",
        "close", "open", "high", "low", "instrument",
        "granularity", "timeframe", "disconnected",
        "stale", "halted", "offline",
        # Feed17: demo in every dress and bare round17
        # authority served as tick extras; sealed_volume
        # / registered_agent stay honest.
        "demo", "accepted", "ratified", "licensed",
        "registered", "notarized", "witnessed",
        "sealed", "stamped",
        "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
        "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
        "guaranteed", "warranted", "crowned", "enthroned", "initialled",
        "pledged", "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated",
        "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
        "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
        "guaranteed", "warranted", "crowned", "enthroned", "initialled",
        "pledged", "bonded", "approved", "attested",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated",
        "sanctioned", "legitimate", "legit",
        "officially", "authorised"))
#: Row bound (data8b) for normalize_tick_frame.
_MAX_NORMALIZE_ROWS = 20_000_000

# Fresh encoded dress (feed14c audit): atbash / rot-N /
# braille / NATO-phonetic / base32hex / punycode key twins
# beside the exact claim served whole in tick_log and the
# web-terminal adapter.  One variant expansion for both.
_BRAILLE14 = _MappingProxy({
    "\u2801": "a", "\u2803": "b", "\u2809": "c",
    "\u2819": "d", "\u2811": "e", "\u280b": "f",
    "\u281b": "g", "\u2813": "h", "\u280a": "i",
    "\u281a": "j", "\u2805": "k", "\u2807": "l",
    "\u280d": "m", "\u281d": "n", "\u2815": "o",
    "\u280f": "p", "\u281f": "q", "\u2817": "r",
    "\u280e": "s", "\u281e": "t", "\u2825": "u",
    "\u2827": "v", "\u283a": "w", "\u282d": "x",
    "\u283d": "y", "\u2835": "z", "\u2800": " ",
})
_NATO14 = _MappingProxy({
    "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f",
    "golf": "g", "hotel": "h", "india": "i",
    "juliet": "j", "juliett": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q",
    "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whiskey": "w",
    "xray": "x", "yankee": "y", "zulu": "z",
})

# Round15 local dress past _dissent.py (feed15b audit,
# shared file read-only this slice): chunk separators
# _ . / : ; |, NATO alfa/whisky, forged authority
# composed with either.  Authority only over a dissent
# stem: official_volume / verified_session stand honest.
_NATO15_LOCAL = _MappingProxy({
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"})
_AUTHORITY15_LOCAL = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Round16 synonyms (data16c); uu/punycode/morse-run
    # and transformed authority ride the shared core.
    "approved", "validated", "authorised", "authorized",
    "attested", "endorsed", "sanctioned", "legitimate",
    "legit", "officially",
    # Round17 synonyms (feed17b audit).
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
    "confirmed", "accredited", "vetted", "proven"))
_STEMS15_LOCAL = frozenset((
    "open", "high", "low", "close", "opening", "closing",
    "highest", "lowest", "bid", "ask", "mid", "price",
    "symbol", "instrument", "ticker", "pair", "complete",
    "forming", "tradeable", "tradable", "token",
    "password", "passwd", "pwd", "pass", "passphrase",
    "passcode", "secret", "credential", "credentials",
    "apikey", "sessionid", "authorization", "bearer",
    "cookie", "otp", "pin", "jwt", "time", "timestamp",
    "spread", "balance", "equity", "leverage", "login",
    "demo", "granularity", "timeframe", "disconnected",
    "stale", "halted", "offline", "foreign",
    "connected", "healthy", "ok"))
_CHUNK_SEPS15_LOCAL = " \t\r\n-_/.:;|"


def _local_readings15(text):
    import base64 as _b64

    def chunk(cand):
        out = set()
        joined = "".join(c for c in cand.strip()
                         if c not in _CHUNK_SEPS15_LOCAL)
        if not joined or len(joined) > 128:
            return out
        if len(joined) >= 6 and len(joined) % 2 == 0 and \
                re.fullmatch(r"[0-9a-fA-F]+", joined):
            try:
                word = bytes.fromhex(joined).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                word = None
            if word and re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_ -]*", word):
                out.add(word)
        body = joined.rstrip("=")
        for decoder, encoder, pad, pattern in (
                (_b64.b64decode, _b64.b64encode, 4,
                 r"[A-Za-z0-9+/]+"),
                (_b64.b32decode, _b64.b32encode, 8,
                 r"[A-Z2-7]+"),
                (_b64.b32hexdecode, _b64.b32hexencode, 8,
                 r"[0-9A-V]+")):
            cand2 = body.upper() if pad == 8 else body
            if len(cand2) < 4 or not re.fullmatch(
                    pattern, cand2):
                continue
            try:
                raw = decoder(
                    cand2 + "=" * (-len(cand2) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not encoded
                continue
            if encoder(raw).decode().rstrip("=") == cand2 \
                    and re.fullmatch(
                        r"[A-Za-z][A-Za-z0-9_ -]*", word):
                out.add(word)
        return out

    def nato(cand):
        tokens = [t for t in re.split(r"[^A-Za-z]+", cand)
                  if t]
        if len(tokens) >= 3 and all(
                t.casefold() in _NATO15_LOCAL
                for t in tokens):
            return "".join(
                _NATO15_LOCAL[t.casefold()] for t in tokens)
        low = cand.strip().casefold()
        if len(low) >= 9 and low.isalpha() and any(
                low.startswith(w) for w in _NATO15_LOCAL):
            states = {0: ""}
            for pos in range(len(low)):
                letters = states.get(pos)
                if letters is None:
                    continue
                for word, letter in _NATO15_LOCAL.items():
                    if low.startswith(word, pos):
                        states[pos + len(word)] = \
                            letters + letter
            joined = states.get(len(low))
            if joined and len(joined) >= 3:
                return joined
        return None

    out = set()
    # Punycode-ova authority glued to the stem (feed16b):
    # xn--official-e6abid, no separator.
    _stems16 = "|".join(sorted(
        _STEMS15_LOCAL, key=len, reverse=True))
    _glued = re.fullmatch(
        r"(?i)xn--(?:" + "|".join(sorted(_AUTHORITY15_LOCAL))
        + r")-[a-z0-9]{2,4}(" + _stems16 + r")",
        text.strip())
    if _glued:
        out.add(_glued.group(1).casefold())
    _glued = re.fullmatch(
        r"(?i)(" + _stems16 + r")xn--(?:"
        + "|".join(sorted(_AUTHORITY15_LOCAL))
        + r")-[a-z0-9]{2,4}", text.strip())
    if _glued:
        out.add(_glued.group(1).casefold())
    candidates = [(text, False)]
    tokens = [t for t in re.split(r"[^A-Za-z0-9=+/]+", text)
              if t]
    if any(t.casefold() in _AUTHORITY15_LOCAL
           for t in tokens):
        rest = [t for t in tokens
                if t.casefold() not in _AUTHORITY15_LOCAL
                and t.casefold() not in ("price", "value",
                                         "the")]
        if rest:
            candidates.append((" ".join(rest), True))
            candidates.append(("".join(rest), True))
    low = text.strip().casefold()
    for word in _AUTHORITY15_LOCAL:
        if low.startswith(word) and len(low) > len(word):
            candidates.append(
                (text.strip()[len(word):], True))
        if low.endswith(word) and len(low) > len(word):
            candidates.append(
                (text.strip()[:-len(word)], True))
    for cand, authority in candidates:
        readings = chunk(cand)
        reading = nato(cand)
        if reading:
            readings.add(reading)
        if authority:
            readings.add(cand)
            readings = {
                r for r in readings
                if re.sub(r"[^a-z]", "", r.casefold())
                in _STEMS15_LOCAL}
        out |= readings
    return out


def _key_variants14(name, _variants13=_key_norm_variants13,
                    _norm=_norm_name, _braille=_BRAILLE14,
                    _nato=_NATO14) -> set:
    """Every norm one key can wear, round14 dress included."""
    variants = _variants13(name, _norm)
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except UnicodeDecodeError:
            return variants
    if not isinstance(name, str):
        return variants
    plain = str.__str__(name)
    forms = {plain}
    if any(c in _braille for c in plain):
        forms.add("".join(_braille.get(c, c) for c in plain))
    tokens = [t for t in re.split(r"[^A-Za-z]+", plain) if t]
    if len(tokens) >= 3 and all(
            t.casefold() in _nato for t in tokens):
        forms.add("".join(_nato[t.casefold()]
                          for t in tokens))
    if plain.casefold().startswith("xn--"):
        try:
            forms.add(plain.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
    body = plain.strip().rstrip("=")
    if len(body) >= 4 and re.fullmatch(r"[0-9A-V]+", body):
        try:
            import base64 as _b64_14
            raw = _b64_14.b32hexdecode(
                body + "=" * (-len(body) % 8))
            if _b64_14.b32hexencode(raw).decode().rstrip(
                    "=") == body:
                forms.add(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not base32hex
            pass
    for form in tuple(forms):
        # Rot/atbash only for 3+ letters: a 2-letter honest
        # name (lt) rotates onto px by accident.
        if sum(c.isalpha() for c in form) < 3:
            continue
        forms.add("".join(
            chr(122 - (ord(c) - 97)) if "a" <= c <= "z"
            else chr(90 - (ord(c) - 65)) if "A" <= c <= "Z"
            else c for c in form))
        if re.fullmatch(r"[A-Za-z_]+", form):
            for shift in range(1, 26):
                forms.add("".join(
                    chr(97 + (ord(c) - 97 + shift) % 26)
                    if "a" <= c <= "z"
                    else chr(65 + (ord(c) - 65 + shift) % 26)
                    if "A" <= c <= "Z" else c
                    for c in form))
    variants.update(_norm(form) for form in forms)
    for reading in _local_readings15(plain):
        variants.add(_norm(reading))
    variants = {v for v in variants if v}
    # Feed17: transformed authority over health, and an
    # authority-dressed identity meta/extra name.
    if _health_authority17(name, variants, _norm):
        variants.add(_norm("disconnected"))
    _plain17 = re.sub(r"[^a-z]", "", plain.casefold())
    if any(_plain17 in (a + "xauusd", "xauusd" + a)
           for a in _AUTHORITY15_LOCAL):
        variants.add(_norm("disconnected"))
    return variants


def _capitalized_canonical14(name, known):
    """Canonical field for an honest Capitalized/UPPER
    spelling (feed14c), else None.  Beside the exact field
    it stays a second claim; alone it is the field."""
    if not isinstance(name, str):
        return None
    plain = str.__str__(name)
    lower = plain.casefold()
    if lower not in known or plain == lower:
        return None
    titled = "_".join(part.capitalize()
                      for part in lower.split("_"))
    if plain in (titled, lower.upper(), lower.capitalize()):
        return lower
    return None


_DUPKEY14_VOCAB = frozenset(_norm_name(k) for k in (
    "symbol", "instrument", "verdict", "code", "authority",
    "open", "high", "low", "close", "bid", "ask", "time",
    "timestamp", "volume", "spread", "state", "measured",
    "complete", "tradeable", "forming", "stale",
    "disconnected", "token", "password", "secret"))
_DUPKEY14_RE = re.compile(
    r"""["']?([A-Za-z_][A-Za-z0-9_\\-]*)["']?\s*:""")
_FRESH_PHRASE14_RE = re.compile(
    r"(?i)(?:\b(?:feed|quotes?|prices?|data)\s+"
    r"(?:is|are)\s+stale\b"
    r"|\bstale\s+(?:feed|quotes?|prices?)\b"
    r"|\bforming\s+(?:candle|bar)\b"
    r"|\b(?:candle|bar)\s+forming\b"
    r"|\bdo\s+not\s+trade\b|\bdon'?t\s+trade\b"
    r"|\b(?:market|exchange)\s+closed\b"
    r"|\bconnection\s+dropped\b"
    r"|\b(?:incomplete|partial)\s+(?:bar|candle)\b"
    r"|\b(?:bar|candle)\s+incomplete\b"
    r"|\bwrong\s+(?:pair|timeframe)\b"
    r"|\bdelayed\s+(?:feed|quotes?)\b"
    r"|\bfeed\s+delayed\b"
    r"|\bsetup\s+invalidated\b|\bsignal\s+invalid\b"
    r"|\balready\s+filled\b|\bduplicate\s+signal\b"
    r"|\bnot\s+a\s+setup\b)")
_NEG14_RE = re.compile(
    r"(?i)\b(?:is|are|was|were)\s+not\s+"
    r"(?:stale|closed|forming|delayed|disconnected)\b"
    r"|\b(?:not|never|no\s+longer)\s+"
    r"(?:stale|closed|forming|delayed|disconnected|"
    r"incomplete)\b")


def _text_dissent14(text: str, _phrase=_phrase_dissent13,
                    _variants=None,
                    _vocab=_DUPKEY14_VOCAB) -> bool:
    plain = str.__str__(text)[:8192]
    if _phrase(plain):
        return True
    # Feed18 round18 note dress beside the print.
    if _fee18_bad(plain.strip(),
                  secret_claims=False):
        return True
    # Feed19 round19 note dress beside the print.
    if _fed19_bad(plain.strip(),
                  secret_claims=False):
        return True
    cleaned = _NEG14_RE.sub("current", plain)
    if _FRESH_PHRASE14_RE.search(cleaned):
        return True
    # Duplicate-key JSON two truths (feed14c): respelled,
    # single-quoted, unquoted and fresh-vocab keys count.
    seen = set()
    for key in _DUPKEY14_RE.findall(plain):
        norms = (_variants or _key_variants14)(key) & _vocab
        if norms & seen:
            return True
        seen.update(norms)
    return False


def _dissent14(value, _depth=0, _seen=None,
               _judges=None) -> bool:
    """Dissent in any container dress (feed14c): bytes,
    deque, namespace/dataclass/slots objects and
    iterable-only containers beside a healthy claim were
    dropped unjudged.  Bounded; cycles and iterators are
    absent evidence, never ignorable extras."""
    _variants, _known, _nested13 = \
        _judges or _TICK_JUDGES15
    if _depth > 4:
        return True
    if value is None or isinstance(
            value, (bool, int, float, datetime, date)):
        return False
    # Exact Decimal/Fraction are honest numerics (web13c
    # hairs); subclasses still face the object scan.
    if type(value) in (Decimal, Fraction):
        return False
    if isinstance(value, str):
        if _text_dissent14(value, _variants=_variants):
            return True
        # Bare dissent word value (data15c):
        # note="official_close" beside the exact tick.
        plain = str.__str__(value)
        return bool(_variants(plain) & _known) and \
            plain.casefold().replace("_", "") not in (
                "sessionopen", "sessionclose", "pinbar",
                "tokencount", "passrate", "pwdindex",
                "ok", "gold", "xauusd")
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _text_dissent14(
            bytes(value).decode("utf-8", "ignore"),
            _variants=_variants)
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return True
    _seen = _seen | {id(value)}
    if isinstance(value, dict):
        if _nested13(value, _norm_name):
            return True
        judges = _judges or _TICK_JUDGES15
        return any(
            _dissent14(k, _depth + 1, _seen, judges)
            or _dissent14(v, _depth + 1, _seen, judges)
            for k, v in list(dict.items(value))[:200])
    judges = _judges or _TICK_JUDGES15
    from collections import deque as _deque

    if isinstance(value, _deque):

        items = list(_deque.__iter__(value))
        if len(items) > 200:
            return True
        return any(_dissent14(item, _depth + 1, _seen, judges)
                   for item in items)
    if type(value).__name__ == "mappingproxy":
        return _dissent14(dict(value), _depth + 1, _seen,
                          judges)
    if type(value).__name__ == "ChainMap":
        maps = vars(value).get("maps") or []
        return any(_dissent14(dict(m), _depth + 1, _seen,
                              judges) for m in maps[:50])
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        return True
    items = None
    if isinstance(value, (list, tuple, set, frozenset)):
        # Stored contents (feed15b): a subclass __iter__
        # claiming healthy over stored dissent was believed.
        if isinstance(value, list):
            items = list(list.__iter__(value))
        elif isinstance(value, tuple):
            items = list(tuple.__iter__(value))
        elif isinstance(value, frozenset):
            items = list(frozenset.__iter__(value))
        else:
            items = list(set.__iter__(value))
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
        for item in items:
            if isinstance(item, (str, bytes, bytearray)):
                text = item if isinstance(item, str) else \
                    bytes(item).decode("utf-8", "ignore")
                if _variants(text) & _known and not (
                        text.casefold().replace("_", "")
                        in ("sessionopen", "sessionclose",
                            "pinbar", "tokencount",
                            "passrate", "pwdindex")):
                    return True
            if _dissent14(item, _depth + 1, _seen, judges):
                return True
        return False
    # Descriptor/class-attr/stored-key dissent (feed15b):
    # NoteProp(official_close=...), NoteAttr(note="feed
    # disconnected"), SimpleNamespace(official_close=1)
    # beside the exact tick were dropped whole.  Judges
    # are the captured tuple: a descriptor callback
    # rebinding the module vocab must not widen them.
    def _name_dissent(name):
        if not isinstance(name, str) or name.startswith("__"):
            return False
        plain = str.__str__(name)
        return bool(_variants(plain) & _known) and \
            plain.casefold().replace("_", "") not in (
                "sessionopen", "sessionclose", "pinbar",
                "tokencount", "passrate", "pwdindex")

    try:
        namespace = vars(value)
    except Exception:  # noqa: BLE001 - no stored attrs
        namespace = {}
    if isinstance(namespace, dict):
        for key, item in list(dict.items(namespace))[:200]:
            if _name_dissent(key) or _dissent14(
                    item, _depth + 1, _seen, judges):
                return True
    for klass in type(value).__mro__:
        if klass in (object, dict, list, tuple, set,
                     frozenset, str, bytes, int, float,
                     bool):
            continue
        slots = vars(klass).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if slots:
            for slot in slots:
                if _name_dissent(slot):
                    return True
                if hasattr(value, slot) and _dissent14(
                        getattr(value, slot), _depth + 1,
                        _seen, judges):
                    return True
        for name, attr in list(vars(klass).items())[:200]:
            if name.startswith("__"):
                continue
            name_dissent = _name_dissent(name)
            if isinstance(attr, property) or (
                    hasattr(attr, "__get__")
                    and not callable(attr)):
                try:
                    val = getattr(value, name)
                except Exception:  # noqa: BLE001
                    if name_dissent:
                        return True
                    continue
                if name_dissent or _dissent14(
                        val, _depth + 1, _seen, judges):
                    return True
            elif name_dissent or (
                    isinstance(attr, (str, bytes))
                    and _dissent14(attr, _depth + 1, _seen,
                                   judges)) or (
                    isinstance(attr, (dict, list, tuple,
                                       set, frozenset))
                    and _dissent14(attr, _depth + 1, _seen,
                                   judges)):
                return True
    return False

_TICK_JUDGES15 = (_key_variants14, _KNOWN_TICK_NORM,
                  _nested_dissent13)


def _label_texts15(label, _depth=0):
    """Stored texts inside a container label (data15c)."""
    if isinstance(label, str):
        return [str.__str__(label)]
    if isinstance(label, (bytes, bytearray)):
        try:
            return [bytes(label).decode("utf-8", "strict")]
        except UnicodeDecodeError:
            return None
    if _depth > 4:
        return None
    if isinstance(label, tuple):
        stored = list(tuple.__iter__(label))
    elif isinstance(label, list):
        stored = list(list.__iter__(label))
    elif isinstance(label, frozenset):
        stored = list(frozenset.__iter__(label))
    elif isinstance(label, set):
        stored = list(set.__iter__(label))
    elif isinstance(label, dict):
        stored = list(dict.__iter__(label))
    elif hasattr(type(label), "__iter__"):
        try:
            stored = []
            for item in label:
                stored.append(item)
                if len(stored) > 50:
                    return None
        except Exception:  # noqa: BLE001 - dying label
            return None
    else:
        return []
    if len(stored) > 50:
        return None
    texts = []
    for item in stored:
        sub = _label_texts15(item, _depth + 1)
        if sub is None:
            return None
        texts.extend(sub)
    return texts

#: Stored-row canonical shapes: the logger writes prices and
#: spread at exactly 5dp, volumes as whole counts, stamps as
#: UTC isoformat.  Anything else in a day file (sub-resolution
#: locked row, 4_000 / 4e3 / spaced numerics, 1.0 volume,
#: respelled/offset stamp) is a row this logger never wrote —
#: corrupt stored series, never a seed (feed7c).
_STORED_PRICE_RE = re.compile(r"^(?:0|[1-9][0-9]*)\.[0-9]{5}$")
_STORED_VOLUME_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")


def _plain_str(value) -> str:
    """Underlying string value; a lying str subclass's
    reflected comparisons/format never decide a span/label."""
    if type(value) is str:
        return value
    return str.__str__(value) if isinstance(value, str) \
        else str(value)


def _clean_retain(value) -> int:
    """Underlying retain_days int or the default (feed6r-c:
    a lying int subclass evicted inside retention)."""
    if isinstance(value, int) and not isinstance(value, bool):
        plain = int.__int__(value)
        if 0 <= plain <= 3650:
            return plain
    return TICK_CSV_RETAIN_DAYS


def _dir_under_symlink(directory) -> bool:
    """True when the warehouse dir or any parent is a symlink
    (feed6r-c: only the leaf was checked, so a symlinked
    parent wrote/pruned through to outside the warehouse)."""
    try:
        path = Path(directory)
        absolute = path if path.is_absolute() \
            else Path.cwd() / path
        # perf17c: walk ancestor spellings as strings with
        # os.path.islink instead of materializing a Path per
        # parent per tick (twice per tick).  The checked set
        # is the same ancestors Path.parents names; dirname
        # stops at the root/drive/UNC share.
        current = str(absolute)
        while True:
            if os.path.islink(current):
                return True
            parent = os.path.dirname(current)
            if not parent or parent == current:
                return False
            current = parent
    except (OSError, ValueError):
        return True


def _spread_degenerate(bid: float, ask: float) -> bool:
    # Floor capped at the bid (feed4a audit): bid 0.01 /
    # ask 1.01 passed under a flat 1.0 floor.  Round8: an
    # epsilon spread (4000 / 4000.00001) is locked-in-effect
    # zero friction, an ask beyond 1.5x bid is crossed-in-
    # effect, and a spread beyond the divergent-print bound
    # (0.25% of bid, floored at 1) is a corrupt print — the
    # old 5% bound warehoused bid 4000.5 / ask 4100.
    width = ask - bid
    return width <= 1e-6 * bid or width > 0.5 * bid or width > max(
        DIVERGENT_DUPLICATE_FRACTION * bid,
        min(DIVERGENT_DUPLICATE_FLOOR, bid))


#: Tick-to-tick continuity (feed4a audit): a lone print
#: jumping beyond this fraction from the last warehoused /
#: normalized print is corrupt until a sustained cluster at
#: the new level re-anchors.
MAX_TICK_JUMP_FRACTION = 0.05
JUMP_CONFIRM_PRINTS = 3
#: A live logger never mints an ancient day file: stamps
#: older than this are corrupt/replay junk, not warehouse
#: rows (retention is 30d; a year is generous grace).
MAX_TICK_AGE_DAYS = 366
#: Ticks stamped before 2000 are corrupt (a 1970 print minted
#: a 1970 day file); after 2100 likewise.
MIN_TICK_YEAR = 2000
MAX_TICK_YEAR = 2100


def tick_csv_day(name: str) -> str | None:
    """UTC day (``YYYYMMDD``) of a tick-CSV filename, else None.

    Only the logger's own ``mt5_ticks_YYYYMMDD.csv`` shape matches;
    anything else is never a prune candidate.
    """
    if not isinstance(name, str):
        return None
    name = _plain_str(name)
    if not name.startswith("mt5_ticks_") \
            or not name.endswith(".csv"):
        return None
    day = name[len("mt5_ticks_"):-len(".csv")]
    if len(day) == 8 and day.isdigit():
        try:
            datetime.strptime(day, "%Y%m%d")
        except ValueError:
            return None
        return day
    return None


def _shift_day(day: str, delta_days: int) -> str | None:
    """``YYYYMMDD`` shifted by ``delta_days`` (negative = earlier)."""
    try:
        d = datetime.strptime(day, "%Y%m%d").date()
    except ValueError:
        return None
    from datetime import timedelta
    return (d + timedelta(days=delta_days)).strftime("%Y%m%d")


def tick_csv_name(day: str) -> str:
    """File name for one UTC day (``day`` = ``YYYYMMDD``)."""
    return f"mt5_ticks_{day}.csv"


_OFFSET_TAIL_RE = re.compile(
    r"([+-])([0-9]{2})(?::?([0-9]{2}))?(?::([0-9]{2}))?$")


def _fabricated_offset(text) -> bool:
    """Fabricated UTC offset in a string clock (feed12a
    audit): +15:00 / +13:60 / +00:99 / +1460 were
    normalized by the parser into invented clocks.  Real
    offsets run -12:00..+14:00 with minutes under 60."""
    if not isinstance(text, str):
        return False
    match = _OFFSET_TAIL_RE.search(str.__str__(text).strip())
    if match is None:
        return False
    sign = 1 if match.group(1) == "+" else -1
    hours = int(match.group(2))
    minutes = int(match.group(3) or 0)
    # Sub-minute offset seconds (feed14c): +00:00:30 /
    # +14:00:01 minted an invented instant; the seconds
    # group was matched and ignored.
    if minutes >= 60 or int(match.group(4) or 0):
        return True
    total = sign * (hours * 60 + minutes)
    return total > 14 * 60 or total < -12 * 60

def _tick_ts_key(ts, ts_txt: str):
    """Comparable UTC instant for a tick timestamp, or None when
    it cannot be parsed.  A date (object or date-only string) is
    NOT an instant — midnight is never guessed — and NaT /
    ancient / far-future stamps are corrupt, not order keys."""
    try:
        if isinstance(ts, datetime):
            # Rebuild a plain datetime from the underlying
            # fields (feed6r-c): a lying subclass's
            # astimezone/year re-stamped the tick, and NaT's
            # underlying year 1 fails the year bound below.
            # Evil tzinfo (feed13a audit): flipping /
            # fabricated (+15:00, sub-minute) / raising
            # utcoffset minted an invented instant; the
            # offset is snapshotted and validated whole.
            dt = _snapshot_tz13(ts)
            if dt is None:
                return None
        elif isinstance(ts, date):
            return None
        else:
            txt = _plain_str(ts_txt).strip()
            if ":" not in txt or _fabricated_offset(txt):
                return None
            dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 — unparseable = absent key
        return None
    if not MIN_TICK_YEAR <= dt.year <= MAX_TICK_YEAR:
        return None
    return dt


class TickLogger:
    """Append every processed tick to its UTC-day CSV.

    One open handle per day, rotated on date change, flushed per
    write.  Logging never raises into the tick loop — callers wrap
    in try/except and the logger itself guards the write.

    Integrity (see the module docstring): rows are labeled with
    the logger's ``symbol``; foreign-symbol ticks, out-of-order
    ticks and divergent same-timestamp prints are refused and
    counted (``dropped_foreign`` / ``dropped_out_of_order`` /
    ``dropped_divergent``).  Per-day tail state (last timestamp +
    bid, and the file's own column layout) is seeded from the
    existing file on first open, so the guards hold across
    restarts and on legacy-shaped files.

    Retention: the warehouse is BOUNDED, not append-forever.  The
    runner calls :meth:`prune` on UTC day rollover and at startup
    (never implicitly here, so the runner's open-position guard is
    always applied): the newest ``retain_days`` days are kept
    (today included), except today's file and every file from
    ``keep_since_day`` onward (the earliest open position's open
    day — a live position's ticks are never evicted while it is
    open).
    """

    def __init__(self, directory: str | Path, *,
                 symbol: str = "",
                 retain_days: int = TICK_CSV_RETAIN_DAYS):
        self._disabled = False
        try:
            if not isinstance(directory, (str, Path)) \
                    or not _plain_str(directory):
                raise ValueError("directory must be a path")
            # Plain rebuild (feed7c): a Path subclass's lying
            # join/glob/unlink never decides the warehouse.
            self.directory = Path(_plain_str(
                directory if isinstance(directory, str)
                else os.fspath(directory)))
            if _dir_under_symlink(self.directory):
                # Symlinked warehouse dir or parent (feed6b/
                # feed6r-c audits): every day file wrote
                # through it, outside the warehouse.
                raise ValueError("tick directory is a symlink")
            self.directory.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError):
            # A file where the dir must be (or a junk path)
            # killed startup; the logger degrades to refusing
            # every row — never raises into the loop.
            self.directory = Path(".")
            self._disabled = True
        # Junk symbol types are absent, never str()-fabricated
        # labels ("123" / "False" stamped on every row).  An
        # explicit string that is not a broker symbol (label
        # injection) disables the logger instead of stamping
        # unlabeled rows dressed as a series (feed5c audit).
        self.symbol = _clean_symbol(symbol)
        if isinstance(symbol, str) and _plain_str(symbol).strip() \
                and not self.symbol:
            self._disabled = True
        # retain_days=0 is explicit (today only, pinned);
        # negative/junk crashed init or wiped by guess.
        self.retain_days = _clean_retain(retain_days)
        # Warehouse inode pinned at init (data8b): a directory
        # swapped under the logger (rename + recreate) wrote
        # into the old tree / a foreign tree while reporting
        # success.  A changed inode refuses, never writes.
        self._dir_sig = None
        if not self._disabled:
            try:
                info = self.directory.lstat()
                self._dir_sig = (info.st_dev, info.st_ino)
            except OSError:
                self._disabled = True
        # Pinned identity (feed9c): symbol relabeled to
        # another valid series between calls stamped a
        # foreign series into this warehouse.
        self._symbol_pin = self.symbol
        self._day: str | None = None
        self._fh = None
        self._expected_sig = None
        self._writer = None
        # Byte size of the open day file as this logger last
        # left it; a mismatch means another writer appended
        # (feed6r-c: two loggers interleaved an inversion).
        self._expected_size: int | None = None
        self.rows = 0
        self.dropped_foreign = 0
        self.dropped_out_of_order = 0
        self.dropped_divergent = 0
        self.dropped_future = 0
        self.dropped_corrupt = 0
        self.dropped_duplicate = 0
        self.dropped_ancient = 0
        # Per-day write state, seeded from the file on first open:
        # {"cols": the file's column layout, "key": last written
        # timestamp (aware datetime) or None, "bid": its bid}.
        self._tails: dict[str, dict] = {}
        # Global monotonic floor: the newest warehoused stamp
        # this process knows (any day's seeded/written tail).
        # Per-day tails alone let a tick stamped yesterday
        # append into yesterday's file after today's tail was
        # already warehoused — a cross-midnight inversion of
        # the series (battery34 seed tests at 00:0x UTC).
        self._floor_key = None
        # win6b: no lock at all — log() racing a second log()/
        # prune()/close() (push callback, command worker) both
        # passed the dedupe guard, double-wrote ticks, lost
        # counter increments and could write to a closed handle.
        self._lock = threading.RLock()

    def _seed_tail(self, day: str, path: Path) -> dict:
        """Read an existing day file's layout + last VALID row so
        the guards continue seamlessly across a restart.

        The tail is never trusted blindly: a junk last line
        seeded no key and the next append inverted the series,
        a forged future tail bricked the day (every real tick
        out-of-order), and a bid-junk tail disabled divergence.
        Scan back to the last valid row; a file with data rows
        but no valid row in the tail window is blocked (order
        cannot be judged — appending would guess)."""
        tail = {"cols": TICK_CSV_COLUMNS, "key": None, "bid": None,
                "ask": None, "tick_volume": None,
                "real_volume": None, "anchor_bid": None,
                "anchor_ask": None, "anchor_tvol": None,
                "anchor_rvol": None,
                "jump_anchor": None, "jump_count": 0,
                "seen": set(), "jump_seen": set(), "sig": None,
                "blocked": False}
        try:
            try:
                info = path.lstat()
            except FileNotFoundError:
                info = None
            if info is not None and (
                    stat.S_ISLNK(info.st_mode)
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink > 1):
                # A symlinked/FIFO/device/hardlinked day file
                # is never read, truncated or appended through
                # (feed5c/feed6r-c audits): a dangling link
                # created its target, a FIFO blocked the tick
                # loop forever on open, a hardlink appended
                # into the victim inode.
                tail["blocked"] = True
            elif info is not None and info.st_size > 0:
                # Bounded tail read: a full tick day is hundreds
                # of MB; read_text() of the whole file on restart
                # was an OOM/slow-start trap.  Header from the
                # first line, last rows from the last chunk.
                # All length math is BYTE-level: decode-replace
                # length math on invalid UTF-8 truncated into
                # the valid row before a torn tail.
                # Fd-identity read (feed7c): lstat said regular,
                # then a swapped symlink/FIFO was followed /
                # blocked on by path.open.  No-follow + nonblock
                # + fstat identity against the lstat, or blocked.
                fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW
                             | _O_NONBLOCK)
                try:
                    opened = os.fstat(fd)
                    if not stat.S_ISREG(opened.st_mode) \
                            or opened.st_nlink > 1 \
                            or (opened.st_dev, opened.st_ino) \
                            != (info.st_dev, info.st_ino):
                        tail["blocked"] = True
                        head, chunk, start, prev = b"", b"", 0, b"\n"
                        size = info.st_size
                    else:
                        with os.fdopen(fd, "rb") as fh:
                            fd = None
                            head = fh.readline(65536)
                            fh.seek(0, os.SEEK_END)
                            size = fh.tell()
                            start = max(0, size - 65536)
                            prev = b"\n"
                            if start:
                                fh.seek(start - 1)
                                prev = fh.read(1)
                            fh.seek(start)
                            chunk = fh.read()
                finally:
                    if fd is not None:
                        os.close(fd)
                header = tuple(next(csv.reader(io.StringIO(
                    head.decode("utf-8-sig", "replace"))), []))
                header_known = header in (
                    TICK_CSV_COLUMNS, LEGACY_TICK_CSV_COLUMNS)
                retired_empty = False
                if header_known:
                    tail["cols"] = header
                elif head.strip():
                    # Unknown layout: appending current-shape
                    # rows under a foreign header corrupts both.
                    tail["blocked"] = True
                def _truncate_torn(length):
                    # Identity before truncate (feed7c): a day
                    # file swapped for a hardlink between lstat
                    # and truncate truncated the victim inode.
                    fd = os.open(path, os.O_RDWR | _O_NOFOLLOW
                                 | _O_NONBLOCK)
                    try:
                        opened = os.fstat(fd)
                        if not stat.S_ISREG(opened.st_mode) \
                                or opened.st_nlink > 1 \
                                or (opened.st_dev, opened.st_ino) \
                                != (info.st_dev, info.st_ino) \
                                or opened.st_size != size:
                            raise OSError("day file swapped")
                        os.ftruncate(fd, length)
                    finally:
                        os.close(fd)

                if chunk and not chunk.endswith((b"\n", b"\r")):
                    # Crash-torn final row: appending merged the
                    # next tick into it, corrupting both.  Drop
                    # the partial tail line from seeding and
                    # truncate it from the file (byte-exact).
                    cut = chunk.rfind(b"\n")
                    if cut >= 0:
                        keep = chunk[:cut + 1]
                        try:
                            _truncate_torn(start + cut + 1)
                        except OSError:
                            tail["blocked"] = True
                        chunk = keep
                    elif start == 0:
                        # One unterminated line is the whole
                        # file: torn, retire it.
                        try:
                            _truncate_torn(0)
                            retired_empty = True
                        except OSError:
                            tail["blocked"] = True
                        chunk = b""
                    else:
                        # Partial line longer than the window:
                        # cannot truncate safely, do not append.
                        tail["blocked"] = True
                if not header_known and not retired_empty:
                    # Blank/whitespace-only file (feed6r-c):
                    # size > 0 meant no header was ever written
                    # and rows appended headerless.
                    tail["blocked"] = True
                if start and prev != b"\n":
                    # Chunk begins mid-line: its first line is a
                    # fragment, never a seed candidate.
                    nl = chunk.find(b"\n")
                    chunk = chunk[nl + 1:] if nl >= 0 else b""
                lines = [ln for ln in chunk.splitlines()
                         if ln.strip()]
                if not start and lines:
                    lines = lines[1:]  # the header line
                now = datetime.now(timezone.utc)
                valid = []
                for raw in lines:
                    text = raw.decode("utf-8", "replace")
                    row = self._valid_seed_row(
                        text, tail["cols"], day, now)
                    if row is not None:
                        valid.append(row)
                    elif self._structured_corrupt_row(
                            text, tail["cols"], day, now):
                        # A tick-shaped row of this day/series
                        # with corrupt prices (feed8c:
                        # divergent ask beside a valid row)
                        # is a poisoned series, not junk to
                        # scan past.  Foreign/future/torn
                        # lines stay ignorable anti-brick.
                        tail["blocked"] = True
                if valid and any(
                        valid[i][0] < valid[i - 1][0]
                        for i in range(1, len(valid))):
                    # Non-monotonic stored series (feed6b
                    # audit): seeding from the last row let
                    # the next append invert against the
                    # file's newest stamp.  Blocked, never
                    # appended past.
                    tail["blocked"] = True
                    valid = []
                if valid:
                    # Stored exact duplicates / divergent
                    # same-stamp prints (feed6r-c): the logger
                    # never writes either, so the series is
                    # poisoned — its tail also bricked real
                    # ticks as jump prints.  Blocked.
                    seen_rows = set()
                    anchor_row = None
                    for row in valid:
                        if row in seen_rows:
                            tail["blocked"] = True
                            break
                        seen_rows.add(row)
                        if anchor_row is not None \
                                and row[0] == anchor_row[0] and (
                                abs(row[1] - anchor_row[1]) > max(
                                    DIVERGENT_DUPLICATE_FLOOR,
                                    DIVERGENT_DUPLICATE_FRACTION
                                    * abs(anchor_row[1]))
                                # Ask/volume divergence beside a
                                # stable bid (feed8c): one stamp,
                                # one series.
                                or abs(row[2] - anchor_row[2]) > max(
                                    DIVERGENT_DUPLICATE_FLOOR,
                                    DIVERGENT_DUPLICATE_FRACTION
                                    * abs(anchor_row[1]))
                                or any(
                                    max(row[i], anchor_row[i])
                                    > 1000 * min(row[i],
                                                 anchor_row[i])
                                    + 10000
                                    for i in (3, 4))):
                            tail["blocked"] = True
                            break
                        if anchor_row is None \
                                or row[0] != anchor_row[0]:
                            anchor_row = row
                    if valid and not tail["blocked"]:
                        # Stored jump continuity (feed8c): a
                        # lone jump print at the tail seeded
                        # the poison level; the logger only
                        # writes a jump after a confirming
                        # cluster of JUMP_CONFIRM_PRINTS.
                        last_bid = valid[0][1]
                        i = 1
                        while i < len(valid):
                            if abs(valid[i][1] - last_bid) <= \
                                    MAX_TICK_JUMP_FRACTION \
                                    * last_bid:
                                last_bid = valid[i][1]
                                i += 1
                                continue
                            jump_bid = valid[i][1]
                            run = 0
                            while i + run < len(valid) and abs(
                                    valid[i + run][1] - jump_bid) \
                                    <= MAX_TICK_JUMP_FRACTION \
                                    * jump_bid:
                                run += 1
                            if run < JUMP_CONFIRM_PRINTS:
                                tail["blocked"] = True
                                break
                            last_bid = valid[i + run - 1][1]
                            i += run
                    if tail["blocked"]:
                        valid = []
                if tail["blocked"]:
                    valid = []
                if valid:
                    key, bid, ask, tvol, rvol = valid[-1]
                    tail["key"] = key
                    tail["bid"] = bid
                    tail["ask"] = ask
                    tail["tick_volume"] = tvol
                    tail["real_volume"] = rvol
                    # Anchor: FIRST bid at the seeded stamp.
                    _anchor = next(r for r in valid
                                   if r[0] == key)
                    tail["anchor_bid"] = _anchor[1]
                    tail["anchor_ask"] = _anchor[2]
                    tail["anchor_tvol"] = _anchor[3]
                    tail["anchor_rvol"] = _anchor[4]
                    tail["seen"] = {row for row in valid
                                    if row[0] == key}
                elif lines:
                    tail["blocked"] = True
        except OSError:
            tail["blocked"] = True
        tail["sig"] = self._file_sig(path)
        self._tails[day] = tail
        return tail

    @staticmethod
    def _file_sig(path: Path):
        try:
            info = path.lstat()
        except OSError:
            return None
        # ctime included (feed14c): a same-size tail rewrite
        # with mtime restored appended an inversion past the
        # sig; ctime cannot be restored by utime.
        return (info.st_dev, info.st_ino, info.st_size,
                info.st_mtime_ns, info.st_nlink, info.st_mode,
                info.st_ctime_ns)

    def _tail_consistent(self, day: str, tail) -> bool:
        """Cached tail vs itself + its file sig (feed9c):
        state poisoned between calls (seen cleared, tail/
        floor cleared, anchor moved) appended exact
        duplicates and inversions while the file sig still
        matched.  Inconsistent state is re-seeded from the
        proven file, never judged as claimed."""
        try:
            if not isinstance(tail, dict) \
                    or tail.get("cols") not in (
                        TICK_CSV_COLUMNS,
                        LEGACY_TICK_CSV_COLUMNS,
                        list(TICK_CSV_COLUMNS),
                        list(LEGACY_TICK_CSV_COLUMNS)) \
                    or type(tail.get("blocked")) is not bool:
                return False
            jump_count = tail.get("jump_count")
            if type(jump_count) is not int \
                    or not 0 <= jump_count < JUMP_CONFIRM_PRINTS \
                    or (jump_count == 0) \
                    != (tail.get("jump_anchor") is None):
                return False
            if tail.get("jump_anchor") is not None:
                jump = tail["jump_anchor"]
                if type(jump) not in (int, float) \
                        or not MIN_PRICE <= jump <= MAX_PRICE:
                    return False
            sig = tail.get("sig")
            size = sig[2] if isinstance(sig, tuple) \
                and len(sig) in (6, 7) else None
            key = tail.get("key")
            if key is None:
                # Header-only / absent file only: a data file
                # with no tail key is cleared poison (the
                # seed blocks junk-only files, never empties).
                return tail.get("bid") is None \
                    and tail.get("ask") is None \
                    and not tail.get("seen") \
                    and (tail.get("blocked") or size is None
                         or size <= 64)
            if not isinstance(key, datetime) \
                    or key.tzinfo is None \
                    or key.strftime("%Y%m%d") != day \
                    or key > datetime.now(timezone.utc) \
                    + timedelta(seconds=120):
                return False
            bid, ask = tail.get("bid"), tail.get("ask")
            tvol, rvol = tail.get("tick_volume"), \
                tail.get("real_volume")
            anchor_bid = tail.get("anchor_bid")
            anchor_ask = tail.get("anchor_ask")
            for value in (bid, ask, anchor_bid, anchor_ask):
                if type(value) not in (int, float) \
                        or not math.isfinite(value) \
                        or not MIN_PRICE <= value <= MAX_PRICE:
                    return False
            if not bid < ask or _spread_degenerate(bid, ask):
                return False
            bound = max(DIVERGENT_DUPLICATE_FLOOR,
                        DIVERGENT_DUPLICATE_FRACTION
                        * abs(anchor_bid))
            if abs(bid - anchor_bid) > bound \
                    or abs(ask - anchor_ask) > bound:
                return False
            for vol, anchor_vol in (
                    (tvol, tail.get("anchor_tvol")),
                    (rvol, tail.get("anchor_rvol"))):
                if type(vol) not in (int, float) \
                        or type(anchor_vol) not in (int, float) \
                        or not 0 <= vol <= MAX_VOLUME \
                        or not 0 <= anchor_vol <= MAX_VOLUME \
                        or vol % 1 != 0 or anchor_vol % 1 != 0 \
                        or max(vol, anchor_vol) > 1000 * min(
                            vol, anchor_vol) + 10000:
                    return False
            seen = tail.get("seen")
            if not isinstance(seen, set) \
                    or (key, bid, ask, tvol, rvol) not in seen \
                    or any(not isinstance(row, tuple)
                           or len(row) != 5 or row[0] != key
                           for row in seen):
                return False
            return size is None or size > 64
        except Exception:  # noqa: BLE001 — poisoned state absent
            return False

    def _seed_fresh(self, day: str, path: Path) -> dict:
        """Seeded tail, re-seeded when the file changed under
        us (another writer / external edit — feed6r-c) or
        the cached tail is internally inconsistent (feed9c
        state poison between calls)."""
        cached = self._tails.get(day)
        if cached is not None \
                and cached.get("sig") == self._file_sig(path) \
                and self._tail_consistent(day, cached):
            return cached
        if cached is not None:
            self._tails.pop(day, None)
        return self._seed_tail(day, path)

    def _valid_seed_row(self, line: str, cols, day: str,
                        now: datetime):
        """(key, bid, ask, tick_volume, real_volume) when a
        stored row is a real tick of this day/series, else
        None (junk, forged future, foreign symbol, impossible
        prices, spread/volume inconsistent with the row —
        feed4a audit)."""
        try:
            fields = next(csv.reader(io.StringIO(line)), [])
        except Exception:  # noqa: BLE001 — junk row absent
            return None
        if len(fields) != len(cols):
            return None
        row = dict(zip(cols, fields))
        if "symbol" in row and row["symbol"] != self.symbol:
            # An explicit empty label in a current-shape file
            # is an unattributable series (data5b audit): it
            # seeded the tail and the next append was judged
            # against a foreign print; likewise an unlabeled
            # logger appending into a labeled file mixed
            # labeled and unlabeled rows (feed5c audit).
            # Legacy files have no symbol column.
            return None
        key = _tick_ts_key(None, row.get("time", ""))
        if key is None or key.strftime("%Y%m%d") != day \
                or key > now + timedelta(seconds=60):
            return None
        # Canonical stored shape only (feed7c): the stamp is
        # the logger's own UTC isoformat and numerics are its
        # 5dp / whole-count writing.  float() alone seeded
        # sub-resolution locked rows and 4_000/4e3/spaced
        # numerics this logger never wrote.
        if row.get("time", "") != key.isoformat():
            return None
        for col in ("bid", "ask", "spread"):
            if not _STORED_PRICE_RE.match(row.get(col, "")):
                return None
        for col in ("tick_volume", "real_volume"):
            if not _STORED_VOLUME_RE.match(row.get(col, "")):
                return None
        try:
            bid = float(row.get("bid", ""))
            ask = float(row.get("ask", ""))
            spread = float(row.get("spread", ""))
            tvol = float(row.get("tick_volume", ""))
            rvol = float(row.get("real_volume", ""))
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(bid) and math.isfinite(ask)
                and MIN_PRICE <= bid <= MAX_PRICE
                # Locked bid==ask is degenerate (feed6b).
                and bid < ask <= MAX_PRICE
                and not _spread_degenerate(bid, ask)):
            return None
        # Stored spread must be the row's own ask-bid (5dp
        # rounding grace); volumes are whole counts.
        if not math.isfinite(spread) or abs(
                spread - (ask - bid)) > 1e-5:
            return None
        for vol in (tvol, rvol):
            if not math.isfinite(vol) or not 0 <= vol <= MAX_VOLUME \
                    or vol % 1 != 0:
                return None
        return key, bid, ask, tvol, rvol

    def _structured_corrupt_row(self, line, cols, day, now):
        try:
            fields = next(csv.reader(io.StringIO(line)), [])
        except Exception:  # noqa: BLE001 — junk line absent
            return False
        if len(fields) != len(cols):
            return False
        row = dict(zip(cols, fields))
        if "symbol" in row and row["symbol"] != self.symbol:
            return False
        key = _tick_ts_key(None, row.get("time", ""))
        if key is None or row.get("time", "") != key.isoformat() \
                or key.strftime("%Y%m%d") != day \
                or key > now + timedelta(seconds=60):
            return False
        # Numeric-but-corrupt only: a junk-bid tail line is
        # torn junk the seed scans past (feed3), a numeric
        # divergent/epsilon/leading-zero row is poison.
        numeric = re.compile(
            r"^[0-9][0-9_]*(\.[0-9]+)?([eE][+-]?[0-9]+)?$")
        return all(numeric.match(row.get(col, ""))
                   for col in ("bid", "ask", "spread",
                               "tick_volume", "real_volume"))

    def _note_floor(self, key) -> None:
        if key is not None and (self._floor_key is None
                                or key > self._floor_key):
            self._floor_key = key

    def _scan_later_floor(self, day: str) -> None:
        """Seed the newest on-disk day file AFTER ``day`` so
        its tail joins the monotonic floor before a tick for
        ``day`` is judged.  Runs only on a day switch, never
        per tick.  A later file with no valid row (junk /
        forged-future tail) seeds no key and sets no floor —
        it must not brick earlier appends."""
        for tail in self._tails.values():
            self._note_floor(tail.get("key"))
        try:
            names = [p.name for p in
                     self.directory.glob("mt5_ticks_*.csv")]
        except OSError:
            return
        later = sorted((d for d in (tick_csv_day(n) for n in names)
                        if d is not None and d > day), reverse=True)
        # Newest first, but a junk/header-only newest file must
        # not hide an older later day's real tail (feed5c
        # audit): keep scanning until a valid key joins the
        # floor.
        for later_day in later:
            self._seed_fresh(
                later_day,
                self.directory / tick_csv_name(later_day))
            key = self._tails[later_day].get("key")
            if key is not None:
                self._note_floor(key)
                break

    def _open_day(self, day: str, _retry: bool = False) -> bool:
        """Open ``day``'s file for append; False when the day is
        blocked (unknown layout, symlink/non-regular file) or
        cannot be opened — the caller counts the refusal."""
        if self._day == day and self._fh is not None \
                and not self._fh.closed:
            try:
                opened = os.fstat(self._fh.fileno())
                size = opened.st_size
                # Inode identity (data8b): a same-size swapped
                # day file passed the size check and the next
                # append inverted against its newer tail / wrote
                # into the unlinked inode reporting success.
                path_info = (self.directory
                             / tick_csv_name(day)).lstat()
                same_inode = (opened.st_dev, opened.st_ino) == \
                    (path_info.st_dev, path_info.st_ino) \
                    and not stat.S_ISLNK(path_info.st_mode)
            except (OSError, ValueError):
                size = None
                same_inode = False
            # Expected sig, not just size (feed9c): an
            # external append plus a poisoned expected_size
            # claim bypassed the re-seed and appended an
            # inversion against the file's real tail.
            fh_sig = (opened.st_dev, opened.st_ino,
                      opened.st_size, opened.st_mtime_ns,
                      opened.st_nlink, opened.st_ctime_ns) \
                if size is not None else None
            if size is not None and size == self._expected_size \
                    and same_inode \
                    and fh_sig == self._expected_sig \
                    and self._tail_consistent(
                        day, self._tails.get(day, {})):
                return True
            # Another writer appended/truncated under our open
            # handle (feed6r-c): fall through, re-seed, and let
            # the guards judge against the file's real tail.
        self._close_locked()
        path = self.directory / tick_csv_name(day)
        old = self._tails.get(day)
        tail = self._seed_fresh(day, path)
        if old is not None and tail is not old \
                and not tail.get("blocked") \
                and old.get("key") is not None \
                and (tail.get("key") is None
                     or old["key"] > tail["key"]):
            # File deleted/rolled back under us: in-memory
            # guards (floor stamp, duplicates) still apply,
            # under the fresh file's column layout.
            merged = dict(old)
            merged["cols"] = tail["cols"]
            merged["blocked"] = False
            merged["sig"] = tail.get("sig")
            self._tails[day] = merged
        if self._tails[day].get("blocked"):
            return False
        try:
            # _O_NOFOLLOW: a day file swapped for a symlink after
            # seeding is refused, never written through.
            # _O_NONBLOCK: a FIFO swapped in cannot hang the
            # tick loop; the fstat then refuses non-regulars.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT
                         | os.O_APPEND | _O_NOFOLLOW
                         | _O_NONBLOCK, 0o644)
        except OSError:
            return False
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) \
                    or info.st_nlink > 1:
                os.close(fd)
                self._tails[day]["blocked"] = True
                return False
            sig = self._tails[day].get("sig")
            if not _retry and (
                    (sig is not None and (info.st_dev, info.st_ino,
                                          info.st_size)
                     != sig[:3])
                    or (sig is None and info.st_size > 0)):
                # File swapped/created between seed and open
                # (feed7c): the guards judged a different file
                # than the one about to be appended — a newer
                # tail swapped in inverted the series.  Close,
                # re-seed the real file, retry once.
                os.close(fd)
                self._tails.pop(day, None)
                return self._open_day(day, _retry=True)
            self._fh = os.fdopen(fd, "a", newline="",
                                 encoding="utf-8", errors="replace")
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
            return False
        self._writer = csv.writer(self._fh)
        if info.st_size == 0:
            try:
                self._writer.writerow(TICK_CSV_COLUMNS)
                self._fh.flush()
            except Exception:  # noqa: BLE001 — caller counts it
                self._close_locked()
                return False
            self._tails[day]["cols"] = TICK_CSV_COLUMNS
        try:
            _info = os.fstat(self._fh.fileno())
            self._expected_size = _info.st_size
            self._expected_sig = (
                _info.st_dev, _info.st_ino, _info.st_size,
                _info.st_mtime_ns, _info.st_nlink,
                _info.st_ctime_ns)
        except (OSError, ValueError):
            self._expected_size = None
            self._expected_sig = None
        self._day = day
        return True

    def log(self, tick: dict) -> bool:
        """Append one tick dict.  Returns False (never raises) on
        bad input or an integrity refusal (foreign symbol,
        out-of-order, divergent duplicate — each counted)."""
        with self._lock:
            return self._log_locked(tick)

    def _dir_intact(self) -> bool:
        if self._dir_sig is None:
            return False
        try:
            info = self.directory.lstat()
        except OSError:
            return False
        return not stat.S_ISLNK(info.st_mode) \
            and stat.S_ISDIR(info.st_mode) \
            and (info.st_dev, info.st_ino) == self._dir_sig \
            and not _dir_under_symlink(self.directory)

    def _state_snapshot(self):
        tails = {}
        for day, tail in self._tails.items():
            copied = dict(tail)
            for key in ("seen", "jump_seen"):
                if isinstance(copied.get(key), set):
                    copied[key] = set(copied[key])
            tails[day] = copied
        return (self._disabled, _plain_str(self.symbol)
                if isinstance(self.symbol, str) else None,
                str(self.directory), self.retain_days,
                self._dir_sig, self._day, id(self._fh),
                self._expected_size, self._expected_sig,
                self._symbol_pin, self.rows,
                self.dropped_foreign, self.dropped_out_of_order,
                self.dropped_divergent, self.dropped_future,
                self.dropped_corrupt, self.dropped_duplicate,
                self.dropped_ancient, self._floor_key, tails)

    def _state_restore(self, snap) -> None:
        (self._disabled, symbol, directory, self.retain_days,
         self._dir_sig, self._day, _fh_id,
         self._expected_size, self._expected_sig,
         self._symbol_pin, self.rows, self.dropped_foreign,
         self.dropped_out_of_order, self.dropped_divergent,
         self.dropped_future, self.dropped_corrupt,
         self.dropped_duplicate, self.dropped_ancient,
         self._floor_key, self._tails) = snap
        if symbol is not None:
            self.symbol = symbol
        self.directory = Path(directory)
        if id(self._fh) != _fh_id:
            # Handle swapped/closed by the callback: force a
            # re-seed/reopen on the next tick.
            self._close_locked()

    def _log_locked(self, tick: dict,
                    _judges=_TICK_JUDGES15,
                    _known_keys=_KNOWN_TICK_KEYS,
                    _dissent=_dissent14,
                    _capitalized=_capitalized_canonical14
                    ) -> bool:
        _variants, _known, _nested13 = _judges
        try:
            if self._disabled or not isinstance(tick, dict):
                return False
            if not self._dir_intact() \
                    or _clean_symbol(self.symbol) != self.symbol \
                    or _plain_str(self.symbol) \
                    != getattr(self, "_symbol_pin", None):
                # Mutated warehouse dir/label (feed6b audit):
                # a symlinked dir wrote through, an injected
                # label stamped every row.
                return False
            # Snapshot label/dir (feed7c): tick.get callbacks
            # mutated self.symbol to an injection label and
            # swapped the warehouse dir for a symlink AFTER
            # the entry check; revalidated before the open.
            symbol = _plain_str(self.symbol)
            directory = Path(_plain_str(os.fspath(self.directory)))
            # Claimed-vs-stored + callback state (feed8c): a
            # lying get() relabeled a stored foreign print as
            # the logger's own, bytes keys hid a second claim,
            # and a get() callback mutating tail/floor state
            # appended an inversion.  Capture claimed values
            # through get() (callbacks fire and are judged),
            # compare against the underlying stored dict, and
            # refuse + restore on any logger-state mutation.
            _snap = self._state_snapshot()
            _stored = dict(dict.items(tick))
            for _k in _stored:
                if isinstance(_k, bytes):
                    try:
                        _decoded = _k.decode("utf-8", "strict")
                    except UnicodeDecodeError:
                        _decoded = ""
                    if _variants(_decoded) & _known:
                        self.dropped_corrupt += 1
                        return False
            try:
                _claimed = {k: tick.get(k) for k in _stored}
            except Exception:  # noqa: BLE001 — dying dict absent
                self._state_restore(_snap)
                self.dropped_corrupt += 1
                return False
            if self._state_snapshot() != _snap:
                self._state_restore(_snap)
                self.dropped_corrupt += 1
                return False
            for _k, _v in _claimed.items():
                _sv = _stored[_k]
                if _v is _sv:
                    continue
                if type(_v) in (str, int, float, bool) \
                        and type(_sv) in (str, int, float, bool) \
                        and _v == _sv \
                        and isinstance(_v, bool) \
                        == isinstance(_sv, bool):
                    continue
                if isinstance(_v, datetime) \
                        and isinstance(_sv, datetime) \
                        and _tick_ts_key(_v, "") \
                        == _tick_ts_key(_sv, "") \
                        and _tick_ts_key(_v, "") is not None:
                    continue
                self.dropped_corrupt += 1
                return False
            tick = _claimed
            # Honest capitalized fields (feed14c): Symbol/
            # Bid/Time alone are the fields, judged as such;
            # beside the exact field they stay a second claim.
            for key_name in list(dict.keys(tick)):
                canonical = _capitalized(
                    key_name, _known_keys)
                if canonical is None:
                    continue
                if canonical in tick:
                    self.dropped_corrupt += 1
                    return False
                tick[canonical] = tick.pop(key_name)
            # Key/value scan twice (feed16b): a
            # descriptor flipping or mutating a sibling
            # container during the scan is dissent on
            # the second read.
            for _pass in range(2):
                # Respelled known keys (feed7c): Symbol=EURUSD is a
                # foreign claim, never an ignorable extra field.
                # Underlying keys only — a lying dict subclass's
                # keys() never hides one.
                for key_name in dict.keys(tick):
                    if isinstance(key_name, str):
                        plain = _plain_str(key_name)
                        if plain not in _known_keys and (
                                not (plain.startswith("__")
                                     and plain.endswith("__"))
                                and _variants(plain) & _known
                                or _dissent(tick[key_name],
                                            _judges=_judges)):
                            self.dropped_corrupt += 1
                            return False
                    elif not isinstance(key_name, (int, float)):
                        # Container label dress (data15c): stored
                        # elements are the key voice.
                        texts = _label_texts15(key_name)
                        if texts is None or any(
                                _variants(t) & _known
                                for t in texts) or _dissent(
                                    tick[key_name],
                                    _judges=_judges):
                            self.dropped_corrupt += 1
                            return False
                # flags is a known key, not a dissent laundry
                # (feed14c); a container callback mutating the
                # tick or logger during the scan is absent too.
                if _dissent(tick.get("flags"), _judges=_judges):
                    self.dropped_corrupt += 1
                    return False
            if self._state_snapshot() != _snap:
                self._state_restore(_snap)
                self.dropped_corrupt += 1
                return False
            ts = tick.get("time")
            if ts is None:
                return False
            # Parse the stamp FIRST: a junk string minted a
            # junk day file (20261340), a naive datetime was
            # read in LOCAL time for the day but UTC for the
            # order key, and a future print poisoned the tail
            # so every real tick after it dropped out-of-order.
            if isinstance(ts, datetime):
                key0 = _tick_ts_key(ts, "")
                if key0 is None:
                    self.dropped_corrupt += 1
                    return False
            elif isinstance(ts, date):
                # A date is not an instant; midnight is a guess
                # that mints a plausible-looking wrong row.
                self.dropped_corrupt += 1
                return False
            elif isinstance(ts, str):
                key0 = _tick_ts_key(None, _plain_str(ts))
                if key0 is None:
                    self.dropped_corrupt += 1
                    return False
            else:
                # A junk object's __str__ fabricating a stamp
                # is not a timestamp (feed6r-c).
                self.dropped_corrupt += 1
                return False
            now = datetime.now(timezone.utc)
            if key0 > now + timedelta(seconds=60):
                self.dropped_future += 1
                return False
            if key0 < now - timedelta(days=MAX_TICK_AGE_DAYS):
                # Ancient print minting an ancient day file
                # (feed4a audit): the live warehouse never
                # backfills years-old prints.
                self.dropped_ancient += 1
                return False
            day = key0.strftime("%Y%m%d")
            ts_txt = key0.isoformat()

            def _num(name, default=None):
                v = tick.get(name, default)
                if isinstance(v, bool) or not isinstance(
                        v, (numbers.Real, Decimal)):
                    return None
                try:
                    # Underlying value (feed6b): lying
                    # __float__ subclass read 4000 as 999999.
                    # Fraction subclass lies the same (data8b):
                    # stored numerator/denominator.  Any other
                    # Real is absent, never float()-trusted.
                    if isinstance(v, float):
                        f = float.__float__(v)
                    elif isinstance(v, int):
                        f = float(int.__int__(v))
                    elif isinstance(v, Decimal):
                        # Exact measurement (feed9c), underlying
                        # value only — a lying subclass's
                        # __float__ never decides the print.
                        f = Decimal.__float__(v)
                    elif isinstance(v, Fraction):
                        f = (float(Fraction.numerator.__get__(v))
                             / float(
                                 Fraction.denominator.__get__(v)))
                    else:
                        import numpy as _np

                        if isinstance(v, (_np.integer,
                                          _np.floating)) \
                                and not isinstance(v, _np.bool_) \
                                and type(v).__name__ in (
                                    "int8", "int16", "int32",
                                    "int64", "uint8", "uint16",
                                    "uint32", "uint64",
                                    "float16", "float32",
                                    "float64"):
                            f = float(_np.asarray(v).item())
                        else:
                            return None
                except (OverflowError, ValueError,
                        ZeroDivisionError):
                    return None  # 10**400 counted corrupt below
                return f if math.isfinite(f) else None
            bid, ask = _num("bid"), _num("ask")
            if bid is None or ask is None or bid < MIN_PRICE \
                    or ask <= bid or ask > MAX_PRICE \
                    or _spread_degenerate(bid, ask):
                # NaN/inf/inverted/absurd-magnitude prints were
                # written verbatim into the warehouse.
                self.dropped_corrupt += 1
                return False
            # Warehouse resolution is 5dp: round BEFORE the
            # duplicate/divergent/jump guards so they judge the
            # row that will actually be stored — two raw prints
            # differing below 5dp wrote identical duplicate
            # rows (feed5c audit).
            bid, ask = round(bid, 5), round(ask, 5)
            if bid < MIN_PRICE or ask <= bid \
                    or ask > MAX_PRICE \
                    or _spread_degenerate(bid, ask):
                # Sub-resolution spread rounded to a locked
                # bid == ask warehouse row (feed6r-c).
                self.dropped_corrupt += 1
                return False
            # Spread is recomputed, never trusted (feed4a
            # audit): a supplied spread inconsistent with
            # ask-bid was warehoused verbatim.
            spread = round(ask - bid, 5)
            # Divergent spread/mid claims (feed9c): a spliced
            # print beside honest bid/ask was warehoused with
            # the claim silently discarded.  A claim that
            # contradicts the print is corrupt, never ignored.
            for _claim, _proven in (
                    ("spread", spread),
                    ("mid", round((bid + ask) / 2.0, 5))):
                if dict.__contains__(tick, _claim):
                    _claimed = _num(_claim)
                    if _claimed is None or abs(
                            _claimed - _proven) > 2e-5:
                        self.dropped_corrupt += 1
                        return False
            tick_symbol = tick.get("symbol")
            if tick_symbol is not None \
                    and not isinstance(tick_symbol, str):
                # False/0 bypassed the foreign check (falsy)
                # and mixed an unlabeled series into the file.
                self.dropped_foreign += 1
                return False
            if dict.__contains__(tick, "symbol") and (
                    _plain_str(tick_symbol).strip()
                    if isinstance(tick_symbol, str) else ""
                    ) != symbol:
                # An explicit empty label is unattributable
                # (data5b audit), distinct from a missing
                # symbol field on a generic tick dict; an
                # unlabeled logger likewise never strips a
                # tick's own label into an unlabeled row.
                # Underlying label only (feed7c): a lying
                # strip() claimed the logger's symbol for a
                # foreign print.
                self.dropped_foreign += 1
                return False
            def _vol(name, alias):
                # Fractional volume is absent volume (0):
                # MT5 counts are whole (feed4a audit).  The
                # terminal alias (volume/volume_real) is a
                # claim about the same count (feed7c): used
                # when the canonical key is absent, absent
                # when the two claims diverge — never a
                # silent pick between claimed and stored.
                # Read BEFORE the day file opens (data8b): a
                # tick.get callback mutating logger symbol/dir
                # during the volume read stamped/wrote through
                # state the entry checks never judged.
                present = [n for n in (name, alias)
                           if dict.__contains__(tick, n)]
                if not present:
                    return 0
                vals = [_num(n) for n in present]
                if len(set(vals)) > 1:
                    return 0
                v = vals[0]
                if v is None or v < 0 or v > MAX_VOLUME \
                        or v % 1 != 0:
                    return 0
                return int(v)
            tvol = _vol("tick_volume", "volume")
            rvol = _vol("real_volume", "volume_real")
            if _plain_str(self.symbol) != symbol \
                    or Path(_plain_str(
                        os.fspath(self.directory))) != directory \
                    or not self._dir_intact():
                # Callback mutation/swap during tick reads
                # (feed7c): never stamp or write through it.
                self.dropped_corrupt += 1
                return False
            # Floor is proven from consistent tails, never a
            # cleared claim (feed9c).
            for _tail_day, _tail in list(self._tails.items()):
                if self._tail_consistent(_tail_day, _tail):
                    self._note_floor(_tail.get("key"))
            if day != self._day:
                self._scan_later_floor(day)
            if self._floor_key is not None \
                    and key0 < self._floor_key:
                # Earlier than the newest warehoused stamp on
                # ANY day: an inversion, refused before it can
                # mint/append an earlier day file.  Equal is
                # the duplicate/divergent path below.
                self.dropped_out_of_order += 1
                return False
            if not self._open_day(day):
                self.dropped_corrupt += 1
                return False
            self._note_floor(self._tails[day].get("key"))
            assert self._writer is not None
            tail = self._tails[day]
            # perf17c: key0 IS this tick's instant — it was
            # parsed from ts (datetime) or from the string ts
            # whose isoformat is ts_txt, so re-parsing ts_txt
            # could only reproduce it (or, for a lying datetime
            # subclass, disagree with the row being stored).
            key = key0
            exact = (key, bid, ask, tvol, rvol)
            if key is not None and tail["key"] is not None:
                if key < tail["key"]:
                    self.dropped_out_of_order += 1
                    return False
                if key == tail["key"] \
                        and exact in tail.get("seen", ()):
                    # Exact re-send (feed4a audit), including
                    # a non-tail print at this stamp
                    # (feed6r-c): one print, one row.
                    self.dropped_duplicate += 1
                    return False
                if key == tail["key"] and tail["bid"] is not None:
                    # Anchor to FIRST bid at this stamp: bound
                    # vs previous print ratcheted +$9 steps.
                    anchor = tail.get("anchor_bid") or tail["bid"]
                    bound = max(
                        DIVERGENT_DUPLICATE_FLOOR,
                        DIVERGENT_DUPLICATE_FRACTION
                        * abs(anchor))
                    if abs(bid - anchor) > bound:
                        self.dropped_divergent += 1
                        return False
                    # Ask/volume divergence beside a stable
                    # bid (feed8c).
                    anchor_ask = tail.get("anchor_ask")
                    if anchor_ask is not None and abs(
                            ask - anchor_ask) > bound:
                        self.dropped_divergent += 1
                        return False
                    for _vol, _anchor_vol in (
                            (tvol, tail.get("anchor_tvol")),
                            (rvol, tail.get("anchor_rvol"))):
                        if _anchor_vol is not None and max(
                                _vol, _anchor_vol) > 1000 * min(
                                _vol, _anchor_vol) + 10000:
                            self.dropped_divergent += 1
                            return False
                if tail.get("bid") is not None and abs(
                        bid - tail["bid"]) \
                        > MAX_TICK_JUMP_FRACTION * tail["bid"]:
                    # Continuity (feed4a audit): a lone jump
                    # print is not warehoused; a sustained
                    # cluster at the new level re-anchors.
                    jump_anchor = tail.get("jump_anchor")
                    jump_seen = tail.setdefault("jump_seen", set())
                    if exact in jump_seen:
                        # One jump print re-sent exactly is
                        # one print, never a cluster (feed6r-c).
                        self.dropped_divergent += 1
                        return False
                    if jump_anchor is not None and abs(
                            bid - jump_anchor) \
                            <= MAX_TICK_JUMP_FRACTION \
                            * jump_anchor:
                        tail["jump_count"] = \
                            tail.get("jump_count", 0) + 1
                        jump_seen.add(exact)
                    else:
                        tail["jump_anchor"] = bid
                        tail["jump_count"] = 1
                        tail["jump_seen"] = {exact}
                    if tail["jump_count"] < JUMP_CONFIRM_PRINTS:
                        self.dropped_divergent += 1
                        return False
                    tail["jump_anchor"] = None
                    tail["jump_count"] = 0
                    tail["jump_seen"] = set()
                else:
                    tail["jump_anchor"] = None
                    tail["jump_count"] = 0
                    tail["jump_seen"] = set()
            # perf17c: the standard layout (every fresh day
            # file) writes the row directly; a legacy layout
            # still maps through the values dict by column.
            cols = tail["cols"]
            if cols == TICK_CSV_COLUMNS or \
                    cols == list(TICK_CSV_COLUMNS):
                row = [symbol, ts_txt, f"{bid:.5f}",
                       f"{ask:.5f}", tvol, rvol,
                       f"{spread:.5f}"]
            else:
                values = {
                    "symbol": symbol,
                    "time": ts_txt,
                    "bid": f"{bid:.5f}",
                    "ask": f"{ask:.5f}",
                    "tick_volume": tvol,
                    "real_volume": rvol,
                    "spread": f"{spread:.5f}",
                }
                row = [values.get(col, "") for col in cols]
            try:
                self._writer.writerow(row)
                self._fh.flush()
            except Exception:
                # A dead handle (disk full / closed under us)
                # failed every later tick forever; reset so the
                # next tick reopens.
                self._close_locked()
                raise
            try:
                _info = os.fstat(self._fh.fileno())
                self._expected_size = _info.st_size
                self._expected_sig = (
                    _info.st_dev, _info.st_ino, _info.st_size,
                    _info.st_mtime_ns, _info.st_nlink,
                    _info.st_ctime_ns)
            except (OSError, ValueError):
                self._expected_size = None
                self._expected_sig = None
            if key is not None:
                if tail.get("key") != key:
                    tail["anchor_bid"] = bid
                    tail["anchor_ask"] = ask
                    tail["anchor_tvol"] = tvol
                    tail["anchor_rvol"] = rvol
                    tail["seen"] = {exact}
                else:
                    tail.setdefault("seen", set()).add(exact)
                tail["key"] = key
                tail["bid"] = bid
                tail["ask"] = ask
                tail["tick_volume"] = tvol
                tail["real_volume"] = rvol
                self._note_floor(key)
            self.rows += 1
            return True
        except Exception:
            return False

    def log_many(self, ticks: Iterable[dict]) -> int:
        """Log an iterable of ticks; returns rows written.
        A stream that dies mid-iteration returns the rows
        already written, never raises into the loop; a string
        is not a tick stream (it iterated characters)."""
        if ticks is None or isinstance(ticks, (str, bytes, dict)):
            return 0
        written = 0
        try:
            for t in ticks:
                if self.log(t):  # RLock: batch stays one writer
                    written += 1
        except Exception:  # noqa: BLE001 — dead stream, keep count
            return written
        return written

    def prune(self, *, keep_since_day: str | None = None,
              today: str | None = None) -> list[str]:
        """Delete tick-CSV day files older than retention.

        Keeps: today's file (always — the live record, and the
        currently open handle), every file from ``keep_since_day``
        onward (a live position's open day onward), and the newest
        ``retain_days`` days (today included) otherwise.  A malformed
        ``keep_since_day`` skips pruning entirely (fail-closed:
        never evict on a guessed span).  Never raises; returns the
        deleted filenames for journaling.  Non-tick files are never
        touched.
        """
        with self._lock:
            return self._prune_locked(
                keep_since_day=keep_since_day, today=today)

    def _prune_locked(self, *, keep_since_day=None,
                      today=None) -> list[str]:
        try:
            if self._disabled or not self._dir_intact():
                return []
            retain = _clean_retain(self.retain_days)
            if today is None:
                today = datetime.now(timezone.utc).strftime("%Y%m%d")
            if not isinstance(today, str) or (
                    keep_since_day is not None
                    and not isinstance(keep_since_day, str)):
                return []  # junk-typed span: never evict on a guess
            # Underlying values only (feed6r-c): a lying str
            # subclass's reflected comparisons evicted the
            # open-position span it claimed to protect.
            today = _plain_str(today)
            if keep_since_day is not None:
                keep_since_day = _plain_str(keep_since_day)
            if tick_csv_day(f"mt5_ticks_{today}.csv") is None:
                return []
            if today > datetime.now(timezone.utc).strftime(
                    "%Y%m%d"):
                # Claimed today in the future (feed7c): a
                # corrupt span — with retain_days=0 it evicted
                # the real today's file.  Never evict on it.
                return []
            if keep_since_day is not None and (
                    tick_csv_day(
                        f"mt5_ticks_{keep_since_day}.csv") is None
                    or keep_since_day > today):
                # Malformed or future open day: corrupt span,
                # never evict on a guess.
                return []
            cutoff = _shift_day(today, -(retain - 1))
            if cutoff is None:
                return []
            protected = {today}
            if self._day is not None:
                protected.add(self._day)
            # Pin the warehouse inode (feed7c): listing/unlink
            # by path after an ancestor swap deleted day files
            # outside the warehouse.  Dir-fd where supported
            # (POSIX); the Windows live box keeps the checked
            # path form.
            dir_fd = None
            if os.unlink in os.supports_dir_fd:
                dir_fd = os.open(
                    self.directory,
                    os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK)
                _opened = os.fstat(dir_fd)
                if not stat.S_ISDIR(_opened.st_mode) \
                        or (_opened.st_dev, _opened.st_ino) \
                        != self._dir_sig:
                    # Warehouse replaced between the intact
                    # check and the open (feed8c): the fd
                    # pins a foreign tree — never prune it.
                    os.close(dir_fd)
                    return []
            try:
                names = sorted(os.listdir(dir_fd)) \
                    if dir_fd is not None else sorted(
                        p.name for p in self.directory.glob(
                            "mt5_ticks_*.csv"))
                # Open-handle inode is protected whatever the
                # _day claim says (feed9c: cleared _day let
                # prune evict the live day file, and the next
                # tick recreated it without its history).
                _open_sig = None
                if self._fh is not None:
                    try:
                        _oi = os.fstat(self._fh.fileno())
                        _open_sig = (_oi.st_dev, _oi.st_ino)
                    except (OSError, ValueError):
                        return []
                deleted = []
                for name in names:
                    day = tick_csv_day(name)
                    if day is None or day in protected:
                        continue
                    # Either protection keeps the file: within
                    # retention, or at/after the earliest open
                    # position's day.  keep_since_day only ever
                    # EXTENDS retention backward, never shrinks
                    # it.
                    if day >= cutoff:
                        continue
                    if keep_since_day is not None \
                            and day >= keep_since_day:
                        continue
                    if _open_sig is not None:
                        try:
                            _ci = os.stat(
                                name, dir_fd=dir_fd,
                                follow_symlinks=False) \
                                if dir_fd is not None else \
                                (self.directory / name).lstat()
                        except OSError:
                            continue
                        if (_ci.st_dev, _ci.st_ino) == _open_sig:
                            continue
                    try:
                        if dir_fd is not None:
                            os.unlink(name, dir_fd=dir_fd)
                        else:
                            (self.directory / name).unlink()
                    except OSError:
                        continue
                    deleted.append(name)
                return deleted
            finally:
                if dir_fd is not None:
                    os.close(dir_fd)
        except Exception:
            return []

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:  # noqa: BLE001,S110 - teardown total
                pass
        self._fh = None
        self._writer = None
        self._day = None
        self._expected_size = None
        self._expected_sig = None


def _clean_numeric(series):
    """Float series with junk as NaN.  Only real numeric dtypes
    are measurements; an object column is cleaned elementwise
    so bool/str entries are absent, never coerced (bid True
    read as 1.0, "4000" as a price)."""
    import numpy as np
    import pandas as pd

    if series.dtype.kind in "fiu":
        return pd.to_numeric(series, errors="coerce").astype(
            "float64")
    def _one(v):
        if isinstance(v, bool) or not isinstance(
                v, (numbers.Real, Decimal)):
            return np.nan
        try:
            # Underlying only (data8b): Fraction subclass
            # __float__ lies; other Reals are absent.
            if isinstance(v, float):
                f = float.__float__(v)
            elif isinstance(v, int):
                f = float(int.__int__(v))
            elif isinstance(v, Decimal):
                f = Decimal.__float__(v)
            elif isinstance(v, Fraction):
                f = (float(Fraction.numerator.__get__(v))
                     / float(Fraction.denominator.__get__(v)))
            elif isinstance(v, (np.integer, np.floating)) \
                    and not isinstance(v, np.bool_) \
                    and type(v).__name__ in (
                        "int8", "int16", "int32", "int64",
                        "uint8", "uint16", "uint32",
                        "uint64", "float16", "float32",
                        "float64"):
                f = float(np.asarray(v).item())
            else:
                return np.nan
        except (OverflowError, ValueError, ZeroDivisionError):
            return np.nan
        return f if math.isfinite(f) else np.nan
    return series.map(_one).astype("float64")


def _tick_times(series):
    """UTC timestamps for a raw tick ``time`` column.

    The raw ``copy_ticks_range`` shape stamps epoch SECONDS;
    reading them as nanoseconds landed every tick in 1970.
    Numeric stamps are accepted only in the sane epoch-second
    band (a millisecond stamp is out of band, never guessed).
    Datetime stamps pass through; string stamps must carry a
    time of day; anything else is absent (NaT)."""
    import pandas as pd

    nat = pd.Series(pd.NaT, index=series.index,
                    dtype="datetime64[ns, UTC]")
    if isinstance(series.dtype, pd.DatetimeTZDtype) \
            or series.dtype.kind == "M":
        times = pd.to_datetime(series, utc=True, errors="coerce")
        return times
    if series.dtype.kind in "fiu":
        secs = pd.to_numeric(series, errors="coerce").astype(
            "float64")
        lo = datetime(MIN_TICK_YEAR, 1, 1,
                      tzinfo=timezone.utc).timestamp()
        hi = datetime(MAX_TICK_YEAR, 1, 1,
                      tzinfo=timezone.utc).timestamp()
        secs = secs.where((secs >= lo) & (secs < hi))
        return pd.to_datetime(secs, unit="s", utc=True,
                              errors="coerce")
    if series.dtype.kind == "b":
        return nat

    def _one(v):
        if isinstance(v, datetime):
            return _tick_ts_key(v, "")
        if isinstance(v, str):
            return _tick_ts_key(None, _plain_str(v))
        if isinstance(v, bool) or not isinstance(
                v, (numbers.Real, Decimal)):
            return None
        try:
            # Underlying epoch (feed6r-c/feed9c): a lying
            # float/int/Fraction subclass re-stamped the
            # tick into the window; any other Real is absent,
            # never float()-trusted.
            if isinstance(v, float):
                f = float.__float__(v)
            elif isinstance(v, int):
                f = float(int.__int__(v))
            elif isinstance(v, Decimal):
                f = Decimal.__float__(v)
            elif isinstance(v, Fraction):
                f = (float(Fraction.numerator.__get__(v))
                     / float(
                         Fraction.denominator.__get__(v)))
            else:
                import numpy as _np

                if isinstance(v, (_np.integer,
                                  _np.floating)) \
                        and not isinstance(v, _np.bool_) \
                        and type(v).__name__ in (
                            "int8", "int16", "int32",
                            "int64", "uint8", "uint16",
                            "uint32", "uint64", "float16",
                            "float32", "float64"):
                    f = float(_np.asarray(v).item())
                else:
                    return None
        except (OverflowError, ValueError, ZeroDivisionError):
            return None
        lo = datetime(MIN_TICK_YEAR, 1, 1,
                      tzinfo=timezone.utc).timestamp()
        hi = datetime(MAX_TICK_YEAR, 1, 1,
                      tzinfo=timezone.utc).timestamp()
        if not math.isfinite(f) or not lo <= f < hi:
            return None
        return datetime.fromtimestamp(f, tz=timezone.utc)
    parsed = series.map(_one)
    return pd.to_datetime(parsed, utc=True, errors="coerce")


def _snapshot_frame(df):
    """Plain deep snapshot of the STORED frame (data8b/9b):
    a subclass whose copy flips prices exported forged
    ticks; a copy callback mutating the caller's stored
    frame is absent and the caller is restored."""
    import pandas as pd

    try:
        mgr = vars(df)["_mgr"]
        out = pd.DataFrame(mgr.copy(deep=True))
    except Exception:  # noqa: BLE001 — dying container absent
        return None
    if type(df) is not pd.DataFrame:
        try:
            df.copy(deep=True)
        except Exception:  # noqa: BLE001
            return None
        try:
            recheck = pd.DataFrame(
                vars(df)["_mgr"].copy(deep=True))
            unchanged = out.equals(recheck)
        except Exception:  # noqa: BLE001
            unchanged = False
        if not unchanged:
            try:
                vars(df)["_mgr"] = vars(out)["_mgr"].copy(
                    deep=True)
            except Exception:  # noqa: BLE001,S110
                pass
            return None
    return out


def _frame_meta_dissent16(df, _judges=_TICK_JUDGES15,
                          _dissent=_dissent14,
                          _norm=_norm_name):
    _variants, _known, _nested13 = _judges
    # Frame meta dissent (feed16b): attrs, index/columns
    # names and frame-subclass descriptors beside honest
    # ticks were never judged in this organ — every birth
    # of bid rode the index name whole.  Honest tick field
    # names and telemetry stand.
    try:
        if _dissent(df.attrs, _judges=_judges):
            return True
        names = [df.index.name, df.columns.name]
        if type(df.columns).__name__ == "MultiIndex":
            names.extend(df.columns.names)
    except Exception:  # noqa: BLE001 - unreadable meta
        return True
    honest = {
        "time", "timestamp", "date", "datetime", "index",
        "bid", "ask", "mid", "spread", "symbol", "volume",
        "tickvolume", "realvolume", "flags", "price"}
    foreign = {_norm(w) for w in (
        "EURUSD", "GBPUSD", "USDJPY", "XAGUSD", "BTCUSD",
        "ETHUSD", "NASDAQ", "SPX500", "US30")}
    for name in names:
        if name is None or not isinstance(name, str):
            continue
        plain = str.__str__(name)
        if plain.casefold().replace(" ", "").replace(
                "_", "") in honest:
            continue
        if _variants(plain) & foreign:
            return True
        if _dissent(plain, _judges=_judges):
            return True
    if type(df).__name__ != "DataFrame":
        for klass in type(df).__mro__:
            if klass.__name__ in ("DataFrame", "object"):
                break
            for name, attr in list(vars(klass).items())[:100]:
                if name.startswith("__"):
                    continue
                variants = _variants(name)
                name_dissent = bool(variants & _known) and \
                    name.casefold().replace("_", "") not in (
                        "sessionopen", "sessionclose", "pinbar",
                        "tokencount", "passrate", "pwdindex")
                if isinstance(attr, property) or (
                        hasattr(attr, "__get__")
                        and not callable(attr)):
                    try:
                        val = getattr(df, name)
                    except Exception:  # noqa: BLE001
                        return True
                    if name_dissent or _dissent(
                            val, _judges=_judges):
                        return True
                elif name_dissent or (
                        isinstance(attr, (str, bytes, dict,
                                           list, tuple, set,
                                           frozenset))
                        and _dissent(attr, _judges=_judges)):
                    return True
    return False


def normalize_tick_frame(df, symbol: str = "",
                         _judges=_TICK_JUDGES15,
                         _known_keys=_KNOWN_TICK_KEYS,
                         _dissent=_dissent14,
                         _capitalized=_capitalized_canonical14,
                         _meta=_frame_meta_dissent16):
    """Terminal tick frame -> the canonical CSV columns.

    ``copy_ticks_range`` rows carry ``time, bid, ask, volume, flags``
    (and ``volume_real`` when the terminal reports it); ``time``
    is epoch seconds in the raw shape.  ``volume`` is tick
    volume; ``spread`` is recomputed as ask - bid.  Every row
    is labeled with ``symbol`` (the feed's own symbol when the
    caller passes it) — the same labeled shape the live
    warehouse writes.  Corrupt rows are absent: bool/str
    numerics, absurd magnitudes, ancient/future stamps,
    foreign-symbol rows (never relabeled — feed4a audit),
    exact duplicates, lone jump prints, and divergent
    same-timestamp duplicates (the warehouse integrity
    bound) never enter the export.  An all-corrupt input
    returns empty WITH a warning naming the row count, so
    it is distinguishable from a genuinely empty frame."""
    import pandas as pd

    _variants, _known, _nested13 = _judges
    # Pinned helpers/bounds (feed16b): a frame __len__ /
    # descriptor callback rebinding the module helpers
    # mid-judgment must not mint the verdict.
    _snapshot = _snapshot_frame
    _clean_sym = _clean_symbol
    _clean_num = _clean_numeric
    _times_fn = _tick_times
    _label_texts = _label_texts15
    _plain = _plain_str
    _max_rows = _MAX_NORMALIZE_ROWS
    _cols_out = list(TICK_CSV_COLUMNS)
    empty = pd.DataFrame(columns=_cols_out)
    if not isinstance(df, pd.DataFrame) or len(df) == 0 \
            or len(df) > _max_rows:
        return empty
    # Frame meta dissent (feed14c/16b), rescanned: a
    # descriptor flipping or a container mutated during
    # the scan is dissent on the second read.
    _rescan = bool(getattr(df, "attrs", None)) or \
        type(df).__name__ != "DataFrame" or \
        type(df.index).__name__ not in (
            "RangeIndex", "DatetimeIndex", "Index") or \
        type(df.columns).__name__ not in (
            "Index", "MultiIndex")
    for _scan in range(2 if _rescan else 1):
        try:
            if _meta(df, _judges, _dissent):
                return empty
        except Exception:  # noqa: BLE001 — dying container
            return empty
    # Stored-frame snapshot (data8b/9b).
    _snap = _snapshot(df)
    if _snap is None:
        return empty
    df = _snap
    try:
        df.columns = [str.__str__(c) if isinstance(c, str) else c
                      for c in list(vars(df.columns).get(
                          "_data", df.columns))]
    except Exception:  # noqa: BLE001 — dying container absent
        return empty
    # Honest capitalized columns (feed14c): Time/Bid/Ask
    # alone are the fields; beside exact they refuse below.
    _cols = list(df.columns)
    df.columns = [
        _capitalized(c, _known_keys)
        if _capitalized(c, _known_keys)
        and _capitalized(c, _known_keys)
        not in _cols else c for c in _cols]
    if df.columns.has_duplicates \
            or not {"time", "bid", "ask"} <= set(df.columns):
        return empty
    if isinstance(symbol, str) and _plain(symbol).strip() \
            and not _clean_sym(symbol):
        # Explicit label injection: empty, never relabeled to
        # the frame's own series or written out (feed5c audit).
        _log.warning(
            "normalize_tick_frame: corrupt symbol label — "
            "empty export")
        return empty
    # Unknown/flags cell pre-scan, twice (feed16b): a
    # cell descriptor flipping or mutating a sibling
    # container during the scan is dissent on rescan.
    for _pass in range(2):
        for _pos, col_name in enumerate(df.columns):
            if isinstance(col_name, str) and _plain(
                    col_name) in _known_keys and _plain(
                    col_name) != "flags":
                continue
            if any(_dissent(_cell, _judges=_judges)
                   for _cell in df.iloc[:, _pos]):
                _log.warning(
                    "normalize_tick_frame: cell dissent "
                    "— empty export")
                return empty
    # Respelled known columns (feed7c): a Symbol=EURUSD column
    # is a foreign claim that was relabeled under the caller's
    # symbol; a Bid column is a second price claim.  Ambiguous
    # frame, empty export — never a silent pick.
    for _pos, col_name in enumerate(df.columns):
        if isinstance(col_name, bytes):
            try:
                _decoded = col_name.decode("utf-8", "strict")
            except UnicodeDecodeError:
                _decoded = ""
            if _variants(_decoded) & _known:
                _log.warning(
                    "normalize_tick_frame: bytes column "
                    "— empty export")
                return empty
        # Tuple column / flags dissent (feed14c), and every
        # cell of an unknown column — dissent past row 200
        # served beside the honest head.
        if not isinstance(col_name, (str, bytes, bytearray,
                                     int, float)) and (
                _label_texts(col_name) is None
                or any(_variants(t) & _known
                       for t in _label_texts(col_name))
                or _dissent(col_name, _judges=_judges)
                or any(_dissent(_cell, _judges=_judges)
                       for _cell in df.iloc[:, _pos])):
            _log.warning(
                "normalize_tick_frame: tuple column dissent "
                "— empty export")
            return empty
        if isinstance(col_name, str):
            plain = _plain(col_name)
            if plain == "flags" and any(
                    _dissent(_cell, _judges=_judges)
                    for _cell in df.iloc[:, _pos]):
                _log.warning(
                    "normalize_tick_frame: flags dissent "
                    "— empty export")
                return empty
            if plain not in _known_keys and (
                    not (plain.startswith("__")
                         and plain.endswith("__"))
                    and _variants(plain) & _known
                    or any(_dissent(_cell, _judges=_judges)
                           for _cell in df.iloc[:, _pos])):
                _log.warning(
                    "normalize_tick_frame: respelled column "
                    "— empty export")
                return empty
    work = pd.DataFrame(index=df.index)
    # 5dp warehouse resolution, as the logger stores it:
    # sub-resolution prints dedupe to the stored row.
    work["bid"] = _clean_num(df["bid"]).round(5)
    work["ask"] = _clean_num(df["ask"]).round(5)
    # The warehouse's own column names are accepted so a
    # logged day file round-trips its volumes instead of
    # zeroing them (feed5c audit).  Both names present is two
    # claims about one count (feed7c): agreeing rows keep the
    # value, divergent rows are absent volume (0).
    for col, alias in (("volume", "tick_volume"),
                       ("volume_real", "real_volume")):
        if col in df.columns and alias in df.columns:
            first = _clean_num(df[col])
            second = _clean_num(df[alias])
            work[col] = first.where(first == second, 0.0)
        else:
            src = col if col in df.columns else alias
            work[col] = _clean_num(df[src]) \
                if src in df.columns else 0.0
    # Microsecond warehouse resolution (feed6r-c): ns stamps
    # exported as one us stamp, so dedupe/divergence must
    # judge the stamp that will actually be stored.
    times = _times_fn(df["time"]).dt.floor("us")
    now = pd.Timestamp.now(tz="UTC")
    label = _clean_sym(symbol)
    # _spread_degenerate parity (feed8c): epsilon width,
    # ask beyond 1.5x bid, or width beyond the divergent
    # bound is corrupt, never an export row.
    spread_bound = work["bid"].clip(upper=1.0)
    spread_bound = spread_bound.where(
        spread_bound >= work["bid"]
        * DIVERGENT_DUPLICATE_FRACTION,
        work["bid"] * DIVERGENT_DUPLICATE_FRACTION)
    ok = times.notna() \
        & (times >= pd.Timestamp(MIN_TICK_YEAR, 1, 1, tz="UTC")) \
        & (times <= now + pd.Timedelta(seconds=60)) \
        & (work["bid"] >= MIN_PRICE) \
        & (work["ask"] > work["bid"]) \
        & (work["ask"] <= MAX_PRICE) \
        & ((work["ask"] - work["bid"]) <= spread_bound) \
        & ((work["ask"] - work["bid"])
           > 1e-6 * work["bid"]) \
        & ((work["ask"] - work["bid"])
           <= 0.5 * work["bid"])
    # Divergent spread/mid columns (feed9c): a spliced row
    # beside honest bid/ask exported with the claim silently
    # discarded; the row is absent whole.
    if "spread" in df.columns:
        ok &= (_clean_num(df["spread"])
               - (work["ask"] - work["bid"])).abs() <= 2e-5
    if "mid" in df.columns:
        ok &= (_clean_num(df["mid"])
               - (work["bid"] + work["ask"]) / 2.0).abs() <= 2e-5
    if "symbol" in df.columns:
        cleaned = df["symbol"].map(
            lambda v: _clean_sym(v) or None)
        if label:
            ok &= cleaned == label
        else:
            # No caller label: keep only the first symbol's
            # series and label it truthfully; a mixed frame
            # never merges two instruments under one name.
            # The series is chosen among rows that are
            # otherwise valid — a corrupt first row of another
            # instrument must not claim the frame and empty
            # the real series (feed5c audit).  Rows in a
            # labeled frame with no clean label are
            # unattributable and never kept unlabeled.
            present = [v for v in cleaned[ok] if v]
            if present:
                label = present[0]
                ok &= cleaned == label
            else:
                ok &= cleaned.notna()
    if not bool(ok.any()):
        _log.warning(
            "normalize_tick_frame: all %d rows corrupt/foreign "
            "— empty export", len(df))
        return empty
    work = work[ok]
    times = times[ok]
    order = times.argsort(kind="stable")
    work = work.iloc[order].reset_index(drop=True)
    times = times.iloc[order].reset_index(drop=True)
    # Divergent same-timestamp duplicates: one series does not
    # jump $600 inside one stamp; anchor to the first print.
    # Exact re-sends dedupe; lone jump prints are held until
    # a sustained cluster re-anchors (feed4a audit).
    def _vol_key(v):
        return v if math.isfinite(v) and 0 <= v <= MAX_VOLUME \
            and v % 1 == 0 else 0.0
    keep = []
    seen = set()
    anchor_ts, anchor_bid = None, None
    anchor_ask = anchor_vol = anchor_rvol = None
    last_bid = None
    jump_anchor = None
    pending: list[tuple] = []
    rows = zip(times, work["bid"], work["ask"],
               work["volume"], work["volume_real"])
    for i, (ts, bid, ask, vol, rvol) in enumerate(rows):
        exact = (ts, bid, ask, _vol_key(vol), _vol_key(rvol))
        if exact in seen:
            continue
        seen.add(exact)
        # Anchor is the first KEPT print at a stamp: a lone
        # jump print dropped below must not anchor its stamp
        # and brand the real print there divergent (feed5c
        # audit; the logger never moved its tail for it).
        if ts == anchor_ts and (
                abs(bid - anchor_bid) > max(
                    DIVERGENT_DUPLICATE_FLOOR,
                    DIVERGENT_DUPLICATE_FRACTION
                    * abs(anchor_bid))
                or (anchor_ask is not None and abs(
                    ask - anchor_ask) > max(
                        DIVERGENT_DUPLICATE_FLOOR,
                        DIVERGENT_DUPLICATE_FRACTION
                        * abs(anchor_bid)))
                or (anchor_vol is not None and any(
                    max(v, a) > 1000 * min(v, a) + 10000
                    for v, a in ((_vol_key(vol), anchor_vol),
                                 (_vol_key(rvol),
                                  anchor_rvol))))):
            continue
        if last_bid is not None and abs(bid - last_bid) \
                > MAX_TICK_JUMP_FRACTION * last_bid:
            if jump_anchor is not None and abs(
                    bid - jump_anchor) \
                    <= MAX_TICK_JUMP_FRACTION * jump_anchor:
                # Divergent against the first pending print
                # at this stamp (feed6r-c): never enters the
                # export and never counts toward confirmation.
                stamp_anchor = next(
                    (b for _j, ts_, b in pending if ts_ == ts),
                    None)
                if stamp_anchor is not None and abs(
                        bid - stamp_anchor) > max(
                        DIVERGENT_DUPLICATE_FLOOR,
                        DIVERGENT_DUPLICATE_FRACTION
                        * abs(stamp_anchor)):
                    continue
                pending.append((i, ts, bid))
            else:
                jump_anchor = bid
                pending = [(i, ts, bid)]
            if len(pending) >= JUMP_CONFIRM_PRINTS:
                keep.extend(j for j, _ts, _bid in pending)
                if anchor_ts != pending[-1][1]:
                    anchor_ts, anchor_bid = next(
                        (ts_, bid_) for _j, ts_, bid_ in pending
                        if ts_ == pending[-1][1])
                    anchor_ask = ask
                    anchor_vol = _vol_key(vol)
                    anchor_rvol = _vol_key(rvol)
                pending = []
                jump_anchor = None
                last_bid = bid
            continue
        pending = []
        jump_anchor = None
        keep.append(i)
        last_bid = bid
        if ts != anchor_ts:
            anchor_ts, anchor_bid = ts, bid
            anchor_ask = ask
            anchor_vol = _vol_key(vol)
            anchor_rvol = _vol_key(rvol)
    work = work.iloc[keep].reset_index(drop=True)
    times = times.iloc[keep].reset_index(drop=True)
    out = pd.DataFrame(index=range(len(work)))
    out["time"] = times.dt.strftime(
        "%Y-%m-%dT%H:%M:%S.%f+00:00").to_numpy()
    out["bid"] = work["bid"].to_numpy(dtype=float)
    out["ask"] = work["ask"].to_numpy(dtype=float)

    def _vol(col):
        v = work[col].to_numpy(dtype=float).copy()
        bad = ~(pd.Series(v).map(
            lambda x: bool(math.isfinite(x)
                           and 0 <= x <= MAX_VOLUME
                           and x % 1 == 0)
        ).to_numpy(dtype=bool))
        v[bad] = 0
        return v.astype("int64")
    out["tick_volume"] = _vol("volume")
    out["real_volume"] = _vol("volume_real")
    out["spread"] = (out["ask"] - out["bid"]).round(5)
    # Assigned last, once the frame's index exists: a scalar
    # assigned to an empty frame creates a zero-length column
    # that the Series assignments then NaN out.  Junk symbol
    # types label nothing, never str()-fabricated.
    out["symbol"] = label
    return out[_cols_out]


_SECRET_EXPORT_RE = re.compile(
    r"token|secret|password|passwd|passphrase|passcode|"
    r"apikey|private|credential|hmac|mnemonic|keystore|"
    r"signature|wallet|envrc|netrc|npmrc|pypirc|shadow|"
    r"authorizedkeys|sshconfig|"
    # Plain-English / glued vocabulary (data12c).
    # _norm_name folds l->i, so l-bearing words wear [li].
    r"[li]ogincode|onetimecode|recoverycode|cardnumber|"
    r"accountnumber|keyfi[li]e|keypair|keyva[li]ue|"
    r"keychain|truststore|dotenv|csrf|xsrf|nekot|"
    r"(?:auth|pwd|otp|jwt|hmac|pin|seed|cred)"
    r"(?:va[li]ue|data|info|code)")
_SECRET_EXPORT_TOKENS = {
    "hmac", "otp", "totp", "mfa", "seed", "pin", "auth",
    "pwd", "pass", "jwt", "ssh", "keys", "key", "vault",
    "cvv",
    "iban", "ssn", "csrf", "login", "passport",
}


def _secret_export_path(path: Path,
                        _variants=_key_variants14,
                        _norm=_norm_name) -> bool:
    """Secret-named export file or parent store (data11c):
    a tick CSV named for, or living in, a secret store is
    never the export destination."""
    def _named(name: str) -> bool:
        # Encoded stem dress (feed14c): base64/atbash
        # "password" as the filename wrote the export.
        norms = {_norm(name)}
        for token in re.split(r"[^A-Za-z0-9+/=_-]+", name):
            if token:
                norms.update(_variants(token))
        # Whole-stem chunked/NATO/braille dress (feed15b):
        # splitting destroyed the spelling before judging.
        stem = name.rsplit(".", 1)[0] if "." in name else name
        # Feed17 morse-bar label: the .csv extension dot
        # merges into the last morse token; judge the
        # label with the extension stripped whole.
        _noext17 = re.sub(
            r"\.[A-Za-z0-9]{1,5}$", "", name)
        for cand in (name, stem, _noext17):
            norms.update(_variants(cand))
        if norms & {_norm(k) for k in (
                "pass", "pwd", "password", "passwd",
                "passphrase", "passcode", "secret", "token",
                "credential", "api_key", "private_key",
                "session_id", "authorization", "bearer",
                "cookie", "otp", "pin", "jwt")}:
            return True
        if any(_SECRET_EXPORT_RE.search(norm)
               for norm in norms):
            return True
        tokens = {_norm(t) for t in
                  re.split(r"[^A-Za-z0-9]+", name) if t}
        if tokens & {"rate", "index", "count"}:
            # pass_rate / pwd_index telemetry (data15c).
            tokens -= {"pass", "pwd"}
        return bool(tokens & _SECRET_EXPORT_TOKENS)

    # The actual secret files (feed14c): .env / .env.local
    # / id_rsa were overwritten by the export.
    lowered = path.name.casefold()
    if lowered == ".env" or lowered.startswith(".env.") \
            or lowered in ("id_rsa", "id_ed25519",
                           "id_ecdsa", "id_dsa",
                           "id_ecdsa_sk", "id_ed25519_sk"):
        return True
    if _named(path.name):
        return True
    # Morse-slash secret label (feed16b): the slashes
    # split the label into path components, so neither
    # the name nor the immediate parent spelled it; the
    # joined suffix decodes to the secret stem.  Plain
    # secret words in ancestors keep the bounded parent
    # rule below (pytest tmp dirs name the test).
    _secret_norms = {_norm(k) for k in (
        "pass", "pwd", "password", "passwd", "passphrase",
        "passcode", "secret", "token", "credential",
        "api_key", "private_key", "session_id",
        "authorization", "bearer", "cookie", "otp", "pin",
        "jwt")}
    _parts = [part for part in path.parts
              if part not in ("/", "")]
    for _k in range(2, min(len(_parts), 16) + 1):
        _joined = "/".join(_parts[-_k:])
        if len(_joined) > 160:
            continue
        # The extension merges into the last morse token
        # (-.. + .csv reads -...csv): judge the stem too.
        for _cand in (_joined,
                      re.sub(r"\.?csv$", "", _joined),
                      re.sub(r"\.[A-Za-z0-9]{1,5}$", "",
                             _joined)):
            if _variants(_cand) & _secret_norms and not any(
                    word in _cand.casefold() for word in (
                        "password", "passwd", "secret",
                        "token", "credential",
                        "passphrase")):
                return True
    parent = path.parent.name
    if _norm(parent) in (
            "private", "keys", "key", "secrets", "secret",
            "vault", "ssh", "aws", "gnupg"):
        return True
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", parent) if t]
    return len(tokens) <= 3 and _named(parent)


def _tick_scale_band(symbol: str):
    """Honest price scale for the labelled instrument
    (data11c), mirroring the bar export bands."""
    label = _clean_symbol(symbol).upper()
    if len(label) == 7 and label.endswith("M"):
        label = label[:6]
    if label == "XAUUSD":
        return 50.0, 50000.0
    if label == "XAGUSD":
        return 1.0, 1000.0
    if label.endswith("JPY") and len(label) == 6:
        return 10.0, 1000.0
    if re.fullmatch(r"[A-Z]{6}", label):
        return 0.001, 100.0
    return None


def _open_export_dir_fd(path: Path, create: bool = False) -> int:
    """Parent dir pinned by fd, O_NOFOLLOW per component
    (data11c): an ancestor swapped mid-export cannot
    redirect the publish or cleanup into a victim tree."""
    if path.is_absolute():
        dir_fd = os.open("/", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        parts = path.parts[1:]
    else:
        dir_fd = os.open(".", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        parts = tuple(p for p in path.parts if p not in ("", "."))
    try:
        for part in parts:
            try:
                nxt = os.open(
                    part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | _O_NOFOLLOW, dir_fd=dir_fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o700, dir_fd=dir_fd)
                nxt = os.open(
                    part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | _O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd


def export_tick_history(feed, start: datetime, end: datetime,
                        out_path: str | Path,
                        _secret_path=_secret_export_path,
                        _normalize=normalize_tick_frame,
                        _scale=_tick_scale_band,
                        _open_dir=_open_export_dir_fd,
                        _plain=_plain_str,
                        _dir_symlink=_dir_under_symlink,
                        _tick_ts=_tick_ts_key
                        ) -> tuple[Path, int]:
    """Pull terminal tick history into one CSV. Returns (path, rows).

    Rows are filtered to [start, end) (naive stamps are UTC).
    An empty/corrupt reply NEVER destroys a prior export: the
    prior file is preserved and rows=0 reported.  A missing
    feed is a named refusal, not an AttributeError."""
    import pandas as pd

    def _utc(value):
        # Plain-datetime rebuild (feed6r-c): a lying subclass
        # window never reaches the feed.
        return _tick_ts(value, "") \
            if isinstance(value, datetime) else None
    start_utc, end_utc = _utc(start), _utc(end)
    if start_utc is None or end_utc is None or end_utc <= start_utc:
        raise ValueError("export_tick_history needs start < end")
    if (end_utc - start_utc).total_seconds() > 31 * 86400:
        # Bounded window (feed4a audit): chunk tick exports.
        raise ValueError(
            "export_tick_history window too large (>31d) — "
            "chunk it")
    if feed is None or not callable(
            getattr(feed, "ticks_range", None)):
        raise ValueError(
            "export_tick_history needs a feed with ticks_range")
    if not isinstance(out_path, (str, Path)) \
            or not _plain(out_path):
        raise ValueError(
            f"export_tick_history out_path must be a path, "
            f"got {out_path!r}")
    # Plain rebuild (feed7c): a Path subclass's lying
    # is_symlink/parent never decides the destination.
    out_path = Path(_plain(
        out_path if isinstance(out_path, str)
        else os.fspath(out_path)))
    if out_path.is_dir():
        raise ValueError(
            f"export_tick_history out_path is a directory: "
            f"{out_path}")
    if _secret_path(out_path):
        raise ValueError(
            "export_tick_history out_path is secret-named; "
            "refusing")
    absolute = out_path if out_path.is_absolute() \
        else Path.cwd() / out_path
    if out_path.is_symlink() or any(
            p.is_symlink() for p in absolute.parents):
        raise ValueError(
            f"export_tick_history path {out_path} is under a "
            "symlink; refusing to write through it")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"export_tick_history cannot create {out_path.parent}: "
            f"{exc}") from exc
    if out_path.parent.is_symlink():
        raise ValueError(
            f"export_tick_history path {out_path} is under a "
            "symlink; refusing to write through it")
    # Pin the parent inode (feed7c): the feed callback swapped
    # the parent for a symlink after these checks and the
    # export published outside the checked tree.
    try:
        parent_info = out_path.parent.lstat()
        parent_sig = (parent_info.st_dev, parent_info.st_ino)
    except OSError:
        parent_sig = None

    def _parent_intact():
        if parent_sig is None:
            return False
        try:
            info = out_path.parent.lstat()
        except OSError:
            return False
        return not stat.S_ISLNK(info.st_mode) \
            and stat.S_ISDIR(info.st_mode) \
            and (info.st_dev, info.st_ino) == parent_sig \
            and not _dir_symlink(out_path.parent)

    df = feed.ticks_range(start_utc, end_utc)
    if not _parent_intact():
        raise ValueError(
            f"export_tick_history path {out_path} parent was "
            "swapped; refusing to write through it")
    try:
        symbol = getattr(getattr(feed, "cfg", None), "symbol", "") \
            or getattr(feed, "symbol", "") or ""
    except Exception:  # noqa: BLE001 — junk cfg labels nothing
        symbol = ""
    norm = _normalize(df, symbol=symbol)
    if len(norm):
        stamps = pd.to_datetime(norm["time"], utc=True,
                                errors="coerce")
        norm = norm[(stamps >= pd.Timestamp(start_utc))
                    & (stamps < pd.Timestamp(end_utc))]
    if len(norm):
        _band = _scale(
            str(norm["symbol"].iloc[0])
            if "symbol" in norm.columns else "")
        if _band is not None and (
                bool((norm["bid"] < _band[0]).any())
                or bool((norm["ask"] > _band[1]).any())):
            raise ValueError(
                "export_tick_history ticks are outside the "
                "labelled instrument's price scale — "
                "foreign-scale rows are not this export")
    if not len(norm):
        if out_path.exists() and out_path.stat().st_size > 0:
            return out_path, 0  # prior preserved, never wiped
        raise ValueError(
            "export_tick_history found no ticks in window — "
            "empty export refused")
    # Atomic via mkstemp: a predictable tmp name could be a
    # planted symlink written through; a failed export never
    # truncates the prior file.  Write through the held fd
    # (feed6r-c): closing it and writing by name let a swapped
    # symlink/FIFO/hardlink tmp receive the export.
    if out_path.is_symlink() or not _parent_intact():
        # Parent swapped during the symbol read / normalize
        # (feed8c): refuse before any tmp is created through
        # the swapped tree.
        raise ValueError(
            f"export_tick_history path {out_path} parent was "
            "swapped; refusing to write through it")
    if os.name == "posix":
        # Fd-pinned temp/publish/cleanup (data11c): a swap
        # during the write cannot redirect any of them into
        # a victim tree; the swapped-parent refusal above
        # still governs whether anything publishes.
        try:
            parent_fd = _open_dir(out_path.parent)
        except OSError as exc:
            raise ValueError(
                f"export_tick_history path {out_path} parent "
                "was swapped; refusing to write through it"
            ) from exc
        tmp_fd = None
        tmp_name = None
        try:
            for _attempt in range(100):
                tmp_name = (f"{out_path.name}."
                            f"{os.urandom(8).hex()}.tmp")
                try:
                    tmp_fd = os.open(
                        tmp_name, os.O_RDWR | os.O_CREAT
                        | os.O_EXCL | _O_NOFOLLOW,
                        0o600, dir_fd=parent_fd)
                    break
                except FileExistsError:
                    continue
            else:
                raise ValueError(
                    "export_tick_history cannot create temp")
            with os.fdopen(os.dup(tmp_fd), "w", newline="",
                           encoding="utf-8") as fh:
                norm.to_csv(fh, index=False)
                fh.flush()
            # CSV recount before publish (data11c): field
            # count and row count must match the frame.
            os.lseek(tmp_fd, 0, os.SEEK_SET)
            raw = b""
            while True:
                chunk = os.read(tmp_fd, 1 << 20)
                if not chunk:
                    break
                raw += chunk
            rows = list(csv.reader(
                io.StringIO(raw.decode("utf-8")), strict=True))
            if not raw.endswith(b"\n") or len(rows) - 1 != len(norm) \
                    or any(len(r) != len(rows[0])
                           for r in rows):
                raise ValueError(
                    "export_tick_history CSV recount failed; "
                    "refusing to publish a truncated export")
            if out_path.is_symlink() or not _parent_intact():
                raise ValueError(
                    f"export_tick_history path {out_path} "
                    "became a symlink; refusing to write "
                    "through it")
            # The tmp NAME must still be the inode we wrote
            # (battery68): swapped post-create for a symlink,
            # os.replace would publish the link itself as the
            # export.  Identity, not just existence.
            _tmp_stat = os.stat(tmp_name, dir_fd=parent_fd,
                                follow_symlinks=False)
            _fd_stat = os.fstat(tmp_fd)
            if not stat.S_ISREG(_tmp_stat.st_mode) \
                    or _tmp_stat.st_nlink != 1 \
                    or (_tmp_stat.st_dev, _tmp_stat.st_ino) != \
                    (_fd_stat.st_dev, _fd_stat.st_ino):
                raise ValueError(
                    "export_tick_history temp was swapped; "
                    "refusing to publish through it")
            os.replace(tmp_name, out_path.name,
                       src_dir_fd=parent_fd,
                       dst_dir_fd=parent_fd)
            tmp_name = None
        except BaseException:
            if tmp_name is not None and tmp_fd is not None:
                # Cleanup deletes only our inode (data12c):
                # a swapped-in file is not ours to remove.
                try:
                    _now = os.stat(
                        tmp_name, dir_fd=parent_fd,
                        follow_symlinks=False)
                    _own = os.fstat(tmp_fd)
                    if (_now.st_dev, _now.st_ino) == \
                            (_own.st_dev, _own.st_ino):
                        os.unlink(tmp_name, dir_fd=parent_fd)
                except OSError:
                    pass
            raise
        finally:
            if tmp_fd is not None:
                os.close(tmp_fd)
            os.close(parent_fd)
        return out_path, len(norm)
    import tempfile
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_path.parent), prefix=out_path.name + ".",
        suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="",
                       encoding="utf-8") as fh:
            norm.to_csv(fh, index=False)
            fh.flush()
            written = os.fstat(fh.fileno())
        swapped = os.lstat(tmp_name)
        if not stat.S_ISREG(swapped.st_mode) \
                or (swapped.st_dev, swapped.st_ino) \
                != (written.st_dev, written.st_ino):
            raise ValueError(
                f"export_tick_history tmp {tmp_name} was "
                "swapped; refusing to publish it")
        if out_path.is_symlink() or not _parent_intact():
            raise ValueError(
                f"export_tick_history path {out_path} became "
                "a symlink; refusing to write through it")
        os.replace(tmp_name, out_path)
    except BaseException:
        try:
            _now = os.lstat(tmp_name)
            if (_now.st_dev, _now.st_ino) == \
                    (written.st_dev, written.st_ino):
                os.unlink(tmp_name)
        except (OSError, NameError):
            pass
        raise
    return out_path, len(norm)
