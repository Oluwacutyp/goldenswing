"""MT5 feed adapter — MetaTrader5 is the source of truth for EVERYTHING.

Prices, bars, ticks, volumes, spread, account state, open positions:
all of it comes from the MT5 terminal.  There is NO OANDA cross-check
and no second source of truth in this path — the owner's correction
(2026-10-14): OANDA 5-minute polling cannot manage live trades (5
minutes is enough to miss a breakeven or an entry), and OANDA/pandas
cannot provide tick volume, real volume, or spread.  OANDA remains
only for the local paper loops (``scripts/paper_live.py``,
``scripts/paper_live_exness.py``) until the EC2 MT5 engine takes over.

Plumbing follows the owner's previous bots
(``myxauusdbot__4__1_gn20.py`` ``MT5Connection``) — terminal
initialize -> login -> symbol_select, ``copy_rates_from_pos`` with
retries + exponential backoff, ``tick_volume`` renamed to ``volume``,
``symbol_info_tick`` for the fresh tick, ``positions_get`` /
``account_info`` for live state.  Their old failure was strategy
voting (five strategies cancelling each other), not this plumbing.

Two MT5 realities this adapter handles honestly:

- The Python API is pull-based: there is no tick callback.  The
  :class:`TickPump` reads ``symbol_info_tick`` at tick cadence
  (default 0.25s) and delivers every NEW tick; management fires on
  the crossing tick, never on the next bar or poll cycle.  That is
  the same pattern the old bots used.
- MT5 bar timestamps are SERVER time, not UTC.  The adapter
  calibrates the server->UTC offset from a fresh tick on connect
  (``tick.time - time.time()``) and stamps every bar in UTC, so the
  hierarchy's causal slicing and the session killzones (New York
  wall time) read the right clock.  Override with
  ``utc_offset_hours`` when the broker's offset is known.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import secrets as _secrets17
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType as _MappingProxy

import pandas as pd

_log = logging.getLogger(__name__)

from ..live.hierarchy import STACK_TFS, TF_MINUTES
from ..state_io import replace_with_retry
from ._dissent import (
    _FED19_AUTH19,
    _FEE18_AUTH18,
    _fed19_bad,
    _fed19_identity,
    _fee18_bad,
    _fee18_identity,
)
from ._dissent import (
    CONFUSABLE13 as _CONFUSABLE13,
)
from ._dissent import (
    decoded_spellings as _decoded_spellings13,
)
from ._dissent import (
    fold_key_text as _fold_key_text13,
)
from ._dissent import (
    health_authority_key as _health_authority16,
)
from ._dissent import (
    honest_norm as _honest_norm13,
)
from ._dissent import (
    nested_dissent as _nested_dissent13,
)
from ._dissent import (
    phrase_dissent as _phrase_dissent13,
)
from ._dissent import (
    redact_encoded_dress as _redact_encoded13,
)
from ._dissent import (
    snapshot_tz as _snapshot_tz13,
)
from ._dissent import (
    strip_invisible as _strip_invisible13,
)
from ._dissent import (
    untag as _untag13,
)

# Callback pin/restore (feed16a audit): a property /
# descriptor getter or broker callback rebinding the
# judge/vocab globals mid-judgment minted the verdict
# and persisted for every later judge.  Originals are
# captured once at module load (below _valid_tick) and
# restored on judge entry and after every getter.
_JUDGES16 = None


def _restore_judges16():
    if _JUDGES16:
        _g = globals()
        for _name, _value in _JUDGES16:
            if _g.get(_name) is not _value:
                _g[_name] = _value


#: MT5 account trade modes (ACCOUNT_TRADE_MODE_*).
TRADE_MODE_DEMO = 0
TRADE_MODE_CONTEST = 1
TRADE_MODE_REAL = 2
#: Account trade mode could not be read — NOT demo, ever.
TRADE_MODE_UNKNOWN = -1


# Magnitude floors (feed3 audit): finite 1e308 prices/volumes
# are corrupt prints; unbounded exact ints (login/ticket/
# magic 10**400) poisoned identity and order paths.
_MAX_PRICE = 1e12
#: Below the tick CSV's 5-decimal resolution a print is a
#: zero/absurd quote (feed4a audit: bid 1e-12 served live).
_MIN_PRICE = 1e-5
_MAX_VOLUME = 1e15
#: Spread is in points; 1e9 points is $1e6 on gold (point
#: 0.001) — a corrupt print, not a bar (feed4a audit).
_MAX_SPREAD_POINTS = 1e6
_FUTURE_SKEW_S = 60.0
#: Degenerate-spread bound (data4b audit): ask = 2x bid served
#: as a live quote under the old spread <= bid bound.  A spread
#: beyond 5% of bid is a corrupt print, not a quote.  The
#: low-price floor is capped at the bid itself (feed4a):
#: bid 0.01 / ask 1.01 passed under a flat 1.0 floor, while a
#: generic bid 1 / ask 2 quote stays legal.
_MAX_SPREAD_FRACTION = 0.05
#: Tick-to-tick / bar-to-bar continuity (feed4a audit): a
#: single print jumping beyond this fraction from the last
#: accepted print is corrupt until a sustained cluster at the
#: new level re-anchors (real regime jumps confirm, lone
#: 4000 -> 40000 -> 40 prints never deliver).
_MAX_TICK_JUMP_FRACTION = 0.05
_MAX_BAR_JUMP_FRACTION = 0.5
_JUMP_CONFIRM_PRINTS = 3
#: A tick older than this is ancient evidence, never a live
#: print (weekend + holiday closures are days, not weeks).
_MAX_TICK_AGE_S = 14 * 86400.0
#: Range-window caps (feed4a audit): one terminal call never
#: spans an unbounded window or returns an unbounded frame.
#: Exporters already chunk monthly / daily; warmup deltas and
#: gap backfills fit far inside these bounds.
_MAX_RANGE_BARS = 50_000
_MAX_TICKS_RANGE_S = 31 * 86400.0
_MAX_TICKS_ROWS = 5_000_000
#: copy_rates_from_pos over-return bound (feed5a audit):
#: count<=100k is the deal; a reply beyond this was built
#: whole before the tail cap (unbounded terminal memory).
_MAX_RATES_ROWS = 200_000
#: Warmup-cache / offset-state file bounds (feed5a audit):
#: a poisoned multi-GB csv/json was read whole before the
#: row/provenance checks could refuse it.  100k bars of csv
#: is ~10MB; the sidecar/offset json are a few hundred bytes.
_MAX_CACHE_CSV_BYTES = 64 * 1024 * 1024
_MAX_STATE_JSON_BYTES = 1024 * 1024
#: Bar-vs-tick scale bound (feed5a audit): latest close more
#: than this factor from the last known tick mid is a
#: wrong-instrument series (EURUSD-priced bars warmed healthy
#: against a 4000 gold tick), never a market move.
_MAX_SCALE_RATIO = 10.0
#: Canonical MT5 timeframe constants (the terminal's own
#: values).  A junk/duplicated const fetches the WRONG
#: timeframe under the requested name (feed4a audit).
_TF_CONSTS = {
    "M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5, "M6": 6,
    "M10": 10, "M12": 12, "M15": 15, "M20": 20, "M30": 30,
    "H1": 16385, "H2": 16386, "H3": 16387, "H4": 16388,
    "H6": 16390, "H8": 16392, "H12": 16396,
    "D1": 16408, "W1": 32769, "MN1": 49153,
}
_TF_PERIOD_S = {
    "M1": 60.0, "M2": 120.0, "M3": 180.0, "M4": 240.0,
    "M5": 300.0, "M6": 360.0, "M10": 600.0, "M12": 720.0,
    "M15": 900.0, "M20": 1200.0, "M30": 1800.0,
    "H1": 3600.0, "H2": 7200.0, "H3": 10800.0, "H4": 14400.0,
    "H6": 21600.0, "H8": 28800.0, "H12": 43200.0,
    "D1": 86400.0, "W1": 604800.0, "MN1": 2592000.0,
}


def _spread_degenerate(bid: float, ask: float) -> bool:
    # Epsilon spread (feed9a audit): ask one float ulp above
    # bid served as zero friction on an impossible quote —
    # below the 5-decimal print resolution it is degenerate,
    # exactly like the locked bid == ask shape.
    return ask - bid < _MIN_PRICE or ask - bid > max(
        _MAX_SPREAD_FRACTION * bid, min(1.0, bid))


def _gold_symbol_name(name) -> bool:
    """True for XAUUSD itself or a broker suffix variant
    (``XAUUSDm``, ``XAUUSD.r``, ``XAUUSD.pro``, ``XAUUSD_i``).

    A bare 3-letter tail is a currency cross (XAUUSDJPY /
    XAUUSDEUR — gold priced in yen/euros, a different
    instrument at a wildly different price), never a suffix;
    whitespace tails are junk.  Known account-type words
    (pro/raw/ecn/...) stay legal without a separator."""
    name = _plain_str(name)
    if name is None:
        return False
    match = re.fullmatch(
        r"XAUUSD(?:[._-][A-Za-z0-9]{1,6}|[A-Za-z]|"
        r"(?:pro|raw|ecn|std|mini|micro|cent|vip|prem|prime))?",
        name)
    return match is not None
_EPOCH_FLOOR_S = 946684800  # 2000-01-01 UTC


def _fin(value) -> float | None:
    """Exact finite numeric (bool/string are not numbers a
    terminal ever sent), else None.  A huge int OverflowError'd
    float() at every seam (tick/account/positions/margin).

    Underlying stored value only (feed6b/9a audit): float/int
    subclasses read through the base descriptor, Fraction and
    Decimal through their stored numerator/decimal value — a
    Fraction subclass whose __float__ claims 4000 over a stored
    1 minted a gold bid.  Exact numpy scalars keep serving;
    any other numbers.Real dress is absent evidence."""
    # perf21c exact-type fast path: the tick path's own shapes.
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, Fraction):
            v = (Fraction.numerator.__get__(value)
                 / Fraction.denominator.__get__(value))
            if v == 0.0 and Fraction.numerator.__get__(value):
                # Underflow dress (feed11a audit): a nonzero
                # exact value below float resolution read as
                # an honest zero volume/price claim.
                return None
        elif isinstance(value, Decimal):
            v = Decimal.__float__(value)
            if v == 0.0 and value != 0:
                return None
        elif type(value).__module__ == "numpy" and type(
                value).__name__ in (
                "float16", "float32", "float64", "int8", "int16",
                "int32", "int64", "uint8", "uint16", "uint32",
                "uint64"):
            v = float(value)
        else:
            return None
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def _margin_num(value) -> float | None:
    """Strict broker-money number (size8b): a real int/float
    read stored, never bool/str/Decimal/Fraction/numpy32 or
    a lying __float__ hook — the terminal sends Python floats,
    and _fin's numbers.Real acceptance let a Fraction
    subclass claim $4 over a stored denormal at the margin
    seam.  Margin/account money only; tick/bar seams keep
    _fin's wider producer shapes."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        v = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


_SECRET_PATTERNS = (
    # Quoted JSON-ish keys and "password is X" / "pwd X"
    # dress (feed10a audit: only bare key=value redacted).
    # Compound keys, scheme-after-key and quoted multi-word
    # values (feed11a audit): Authorization=Bearer <secret>
    # consumed only the scheme word and leaked the secret;
    # passphrase/session_id/*_key keys and password="a b c"
    # rode verbatim.
    re.compile(
        r"(?i)\b(?:authorization|auth|token|password|passwd|"
        r"pwd)\s*[:=]\s*(?:bearer|basic|digest|token)\s+\S+"),
    re.compile(
        # Bare pass/private/seed/phrase/2fa/totp/jwt and the
        # semicolon separator (feed12a audit); session_*
        # telemetry, pin_bar and token_count are honest
        # names and survive — session_id/token/pin do not.
        r"(?i)\b(?:[A-Za-z0-9]+[_-])*(?:password|passwd|"
        r"pwd(?![_-](?:index|count|changed)(?:[_-]|\b))|"
        r"pass(?![_-](?:rate|index|count|pct|percent|"
        r"ratio)\b)|passphrase|passcode|private|seed|"
        r"phrase|2fa|"
        r"totp|jwt|(?<!fencing[_-])token(?![_-]count\b)|secret|credentials?|"
        r"api[_-]?key|apikey|private[_-]?key|signing[_-]?key|"
        r"encryption[_-]?key|master[_-]?key|access[_-]?key|"
        r"secret[_-]?key|accountkey|"
        r"session(?![_-](?:open|close|high|low|volume|"
        r"vwap|range|levels?|stats|count|bars|ticks|spread|"
        r"mid|bid|ask|price|change|pnl|profit|trades)\b)|"
        r"cookie|otp|pin(?![_-]bar\b)|"
        r"mnemonic|seed[_-]?phrase|verification[_-]?code|"
        r"recovery[_-]?code|authorization|auth)"
        r"(?:[_-][A-Za-z0-9]+)*[\"']?\s*(?:[:=;]|->|\|)\s*"
        r"(?!(?:<redacted>|\[redacted\]))"
        r"(?:\"[^\"]*\"|'[^']*'|\S+)"),
    re.compile(
        r"(?i)\b(password|passwd|pwd|passphrase|"
        r"(?<!fencing[_-])token(?![_-]count\b)|secret)"
        r"\s+(?:is\s+)?(?!(?:<redacted>|\[redacted\]))"
        r"(?:\"[^\"]*\"|'[^']*'|\S+)"),
    re.compile(r"(?i)\bresponse\s*=\s*\S+"),
    re.compile(r"(?i)\b(?:bearer|basic)[\s:]+\S+"),
    # Glued scheme (feed12a audit): Bearer<secret> with no
    # separator rode verbatim.
    re.compile(r"(?i)\bBearer[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bya29\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bsk-(?:ant|proj)-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bxapp-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{15,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:hf|npm|gsk)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\b(?:pypi|xai)-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bdop_v1_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\b\d{8,}:[A-Za-z0-9_-]{30,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
               r"\.[A-Za-z0-9_-]{5,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def _safe_text(value, *, secrets=(), limit=240) -> str:
    """One-line bounded text safe for logs/errors (feed9a
    audit): a broker exception echoing the configured
    password / a token shape rode connect's message to the
    log and Telegram, and a hostile __repr__ flooded the log
    with a forged second line.  Secret shapes and the exact
    configured secret (plus its hex/base64/url encodings)
    redact; control/bidi characters flatten; length caps."""
    _restore_judges16()
    # Feed18 honest authority-18 telemetry counter
    # stands verbatim (sworn_session=1).
    if isinstance(value, str) and re.fullmatch(
            r"(?:decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)_(?:session|volume|range|agent|pattern|envelope)=[0-9]+(?:\.[0-9]+)?",
            str.__str__(value).strip()):
        return str.__str__(value).strip()[:limit]
    try:
        text = value if isinstance(value, str) else str(value)
    except Exception:  # noqa: BLE001 - hostile __str__
        text = f"<{type(value).__name__}>"
    _restore_judges16()
    text = _plain_str(text) or ""
    # Encoded/homoglyph key dress (feed12a audit):
    # password%3DX, password&#61;X, p<cyrllic-a>ssword=X and
    # passw<zwsp>ord=X rode past the key=value redactor.
    text = "".join(
        ch for ch in text
        if ord(ch) not in (0x200b, 0x200c, 0x200d, 0xfeff,
                           0x2060, 0x00ad))
    import html as _html
    for _ in range(3):
        decoded = _html.unescape(text)
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127
            else m.group(0),
            decoded)
        if decoded == text:
            break
        text = decoded
    text = "".join(_HOMOGLYPHS.get(ch, ch) for ch in text)
    # Confusable/tag/bidi/accented key dress and encoded
    # assignments/tails (feed13a audit).
    text = _redact_encoded13(_fold_key_text13(text))
    for secret in secrets or ():
        plain = _plain_str(secret)
        if not plain or len(plain) < 4:
            continue
        variants = [plain]
        try:
            import base64
            import urllib.parse
            raw = plain.encode()
            # Unpadded/urlsafe base64, colon/space hex,
            # \uXXXX and HTML-entity escapes, full percent
            # encoding (feed10a audit: each rode past the
            # exact/hex/b64 redaction).
            b64 = base64.b64encode(raw).decode()
            url_b64 = base64.urlsafe_b64encode(raw).decode()
            import codecs as _codecs
            variants += [
                # Reversed/rot13/base32/base85 and separator-
                # joined dress (feed11a audit): each carried
                # the configured secret past exact redaction.
                plain[::-1],
                _codecs.encode(plain, "rot_13"),
                base64.b32encode(raw).decode(),
                base64.b85encode(raw).decode(),
                base64.a85encode(raw).decode(),
                " ".join(plain), ".".join(plain),
                "\u200b".join(plain), "-".join(plain),
                "".join(f"&#X{ord(c):X};" for c in plain),
                "".join(f"\\U{ord(c):08x}" for c in plain),
                "".join(f"\\x{ord(c):02x}" for c in plain),
                "".join(f"={b:02X}" for b in raw),
                raw.hex(), raw.hex().upper(),
                raw.hex(":"), raw.hex(" "),
                b64, b64.rstrip("="),
                url_b64, url_b64.rstrip("="),
                urllib.parse.quote(plain, safe=""),
                "".join(f"%{b:02x}" for b in raw),
                "".join(f"%{b:02X}" for b in raw),
                "".join(f"\\u{ord(c):04x}" for c in plain),
                "".join(f"&#{ord(c)};" for c in plain),
                "".join(f"&#x{ord(c):x};" for c in plain),
            ]
        except Exception:  # noqa: BLE001, S110 - exact redacts
            pass
        for variant in variants:
            if variant:
                text = text.replace(variant, "[redacted]")
    # URL userinfo password and a whole PEM block (feed10a).
    text = re.sub(r"(://[^/\s:@]*:)[^@\s]+@",
                  r"\1[redacted]@", text)
    text = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?"
        r"-----END [A-Z ]*PRIVATE KEY-----",
        "[redacted]", text, flags=re.DOTALL)
    # Header + body with no END line (feed12a audit): the
    # header pattern alone left the key body verbatim.
    text = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*",
        "[redacted]", text, flags=re.DOTALL)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    text = "".join(
        ch if ord(ch) >= 32 and ord(ch) != 127
        and not 0x202a <= ord(ch) <= 0x202e
        and not 0x2066 <= ord(ch) <= 0x2069 else " "
        for ch in text)
    text = " ".join(text.split())
    return text[:limit] + ("..." if len(text) > limit else "")


def _safe_repr(value, *, secrets=(), limit=120) -> str:
    """Bounded redacted repr for broker/config values in
    logs and errors (feed9a audit); a lying __repr__ is
    still only ever shown flattened, capped and redacted."""
    if type(value) in (int, float):
        return repr(value)
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        # Numeric subclass (feed10a audit): its __repr__ is
        # hostile text — show the stored value only.
        stored = float.__float__(value) \
            if isinstance(value, float) \
            else int.__int__(value)
        return repr(stored)
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - hostile __repr__
        text = f"<{type(value).__name__}>"
    return _safe_text(text, secrets=secrets, limit=limit)


_HOMOGLYPHS = {
    # Cyrillic lookalikes.
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0456": "i", "\u0440": "p", "\u0441": "c",
    "\u0445": "x", "\u0443": "y", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u0455": "s", "\u0458": "j",
    # Greek lookalikes (feed9a audit: b\u03b1lance served;
    # feed10a: \u03b2id / \u03b2alance had no fold at all).
    "\u03b1": "a", "\u03b2": "b", "\u03b3": "r",
    "\u03b4": "d", "\u03b5": "e", "\u03b6": "z",
    "\u03b7": "n", "\u03b8": "o", "\u03b9": "i",
    "\u03ba": "k", "\u03bb": "a", "\u03bc": "u",
    "\u03bd": "v", "\u03be": "e", "\u03bf": "o",
    "\u03c0": "n", "\u03c1": "p", "\u03c3": "o",
    "\u03c4": "t", "\u03c5": "y", "\u03c6": "o",
    "\u03c7": "x", "\u03c8": "y", "\u03c9": "w",
    # Latin small-caps / IPA lookalikes (feed10a audit).
    "\u0251": "a", "\u026a": "i", "\u0299": "b",
    "\u029f": "l",
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0262": "g", "\u029c": "h",
    "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0c": "l", "\u1d0d": "m", "\u0274": "n",
    "\u1d0f": "o", "\u1d18": "p", "\u0280": "r",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
    # Small-caps f and modifier/superscript letters
    # (feed11a audit): margin_ꜰree and ᵇⁱᵈ had no fold.
    "\ua730": "f", "\u1da0": "f", "\u1d4f": "m",
    "\u1d43": "a", "\u1d47": "b", "\u1d9c": "c",
    "\u1d48": "d", "\u1d49": "e",
    "\u1d4d": "g", "\u02b0": "h", "\u2071": "i",
    "\u02b2": "j", "\u1d4e": "n",
    "\u1d52": "o", "\u1d56": "p", "\u02b3": "r",
    "\u02e2": "s", "\u1d57": "t", "\u1d58": "u",
    "\u1d5b": "v", "\u02b7": "w", "\u02e3": "x",
    "\u02b8": "y", "\u1dbb": "z", "\u1d4b": "k",
    "\u02e1": "l",
    "\u2090": "a", "\u2091": "e", "\u2095": "h",
    "\u1d62": "i", "\u2c7c": "j", "\u2096": "k",
    "\u2097": "l", "\u2098": "m", "\u2099": "n",
    "\u2092": "o", "\u209a": "p", "\u1d63": "r",
    "\u209b": "s", "\u209c": "t", "\u1d64": "u",
    "\u1d65": "v", "\u2093": "x",
    # Dotless i (feed12a audit): b<dotless-i>d served.
    "\u0131": "i", "\u017f": "s", "\u2113": "l",
}
_HOMOGLYPHS.update(_CONFUSABLE13)
_HOMOGLYPHS = _MappingProxy(_HOMOGLYPHS)
_LEET = _MappingProxy(
    {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
     "8": "b", "@": "a", "$": "s"})

#: perf21c: _key_variants/_respelled_key are pure functions of
#: the stored key text / canonical set, and the tick path ran
#: both per print (26 variant folds + the alias table rebuilt
#: for every tick).  Bounded caches keyed on the exact plain
#: text / frozenset; a miss computes the original fold whole.
_KEY_VARIANTS_CACHE: dict = {}
# Feed17 sealed caches: checksums keyed by a per-process
# secret, so a planted entry forged with the old public
# formula recomputes instead of widening the judge.
_CACHE_SEAL17 = _secrets17.token_bytes(32)
_RESPELLED_FOLDED_CACHE: dict = {}
#: perf22c: folded sets by canonical-frozenset identity
#: (the tick path passes one constant frozenset); the
#: stored reference pins the id, frozenset is immutable,
#: and only all-exact-str canonical sets are stored.
_RESPELLED_ID_CACHE: dict = {}
_HONEST_TELEMETRY = frozenset(("pinbar", "tokencount"))


def _key_variants(key, _depth13=0,
                  _decoded13=_decoded_spellings13,
                  _untag=_untag13, _strip=_strip_invisible13,
                  _fold=_fold_key_text13,
                  _homoglyphs=_HOMOGLYPHS,
                  _leet=_LEET) -> set:
    """Normalised spellings of one field/column key: NFKC,
    casefold, homoglyph and leet folds (1 reads as i or l),
    separators/zero-width stripped (feed9a audit)."""
    import unicodedata
    if isinstance(key, (bytes, bytearray)):
        key = bytes(key).decode("utf-8", "replace")
    plain = _plain_str(key)
    if plain is None:
        return set()
    # Invisible-tag/bidi dress and encoded dress (feed13a
    # audit): b<tag-i>d / b<bidi>id / ovq / Ymlk beside bid
    # folded onto nothing and served.  Judge every form
    # the key can wear; recursion is one level (decoded
    # spellings are plain words).
    _cache_key = plain if len(plain) <= 128 \
        and _depth13 == 0 else None
    if _cache_key is not None:
        cached = _KEY_VARIANTS_CACHE.get(_cache_key)
        # Key-bound checksum (feed16a audit): a callback
        # poisoning the cache with a benign variant set
        # must not widen the judge; recompute instead.
        if type(cached) is tuple and len(cached) == 2 \
                and type(cached[0]) is frozenset \
                and cached[1] == hashlib.blake2b(
                    _CACHE_SEAL17 + _cache_key.encode()
                    + repr(sorted(cached[0])).encode(),
                    digest_size=16).digest():
            return set(cached[0])
    _pending13 = set()
    if _depth13 == 0:
        _forms13 = {plain, _untag(plain),
                    _strip(plain), _fold(plain)}
        for _form13 in _forms13:
            for _dec13 in _decoded13(_form13):
                _pending13 |= _key_variants(_dec13, 1)
        for _form13 in _forms13 - {plain}:
            _pending13 |= _key_variants(_form13, 1)
    # Encoded spellings (feed10a audit): %62id, %2562id,
    # \u0062id and &#98;id beside bid were ignored twins.
    # Decode bounded rounds before folding; an honest field
    # name carries none of these escapes.
    for _ in range(4):
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), plain)
        decoded = re.sub(
            r"\\U([0-9a-fA-F]{8})",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
            decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"&#[xX]([0-9a-fA-F]{1,6});",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else m.group(0),
            decoded)
        decoded = re.sub(
            r"&#(\d{1,7});",
            lambda m: chr(int(m.group(1)))
            if int(m.group(1)) <= 0x10FFFF else m.group(0),
            decoded)
        try:
            import urllib.parse
            decoded = urllib.parse.unquote(decoded)
        except Exception:  # noqa: BLE001, S110 - prior form
            pass
        if decoded == plain:
            break
        plain = decoded
    norm = unicodedata.normalize("NFKC", plain).casefold()
    # Accented dress (feed13a audit): b<iacute>d had no
    # fold in this organ and served beside bid.
    norm = "".join(
        ch for ch in unicodedata.normalize("NFKD", norm)
        if not unicodedata.combining(ch))
    # Squared / negative-squared / regional-indicator
    # letters (feed12a audit): the squared-BID spelling
    # had no fold and served beside bid.
    _squared = []
    for ch in norm:
        _cp = ord(ch)
        if 0x1F130 <= _cp <= 0x1F149:
            _squared.append(chr(ord("a") + _cp - 0x1F130))
        elif 0x1F170 <= _cp <= 0x1F189:
            _squared.append(chr(ord("a") + _cp - 0x1F170))
        elif 0x1F1E6 <= _cp <= 0x1F1FF:
            _squared.append(chr(ord("a") + _cp - 0x1F1E6))
        else:
            _squared.append(ch)
    norm = "".join(_squared)
    # Punctuation dress (feed14a audit): bid: / (bid) /
    # b:i:d / bid=1.08 beside bid folded onto nothing.
    # Only alphanumerics carry the key's identity.
    norm = "".join(
        _homoglyphs.get(ch, ch) for ch in norm
        if unicodedata.category(ch) not in ("Mn", "Me", "Cf"))
    # Leet symbols @/$ carry identity (p@ssw0rd is
    # password); stripping them before the leet fold
    # below read pssword and served (feed14a audit).
    norm = "".join(ch for ch in norm
                   if ch.isalnum() or ch in "@$")
    variants = {norm}
    for ch, folded in _leet.items():
        variants = {v.replace(ch, folded) for v in variants}
    for ambiguous in ("1", "!", "|"):
        variants = {v.replace(ambiguous, repl)
                    for v in variants for repl in ("i", "l")}
    # balance1 / 1balance: a digit-flanked canonical spelling.
    # Strip the PRE-leet norm too (feed12a audit): bid1 leet-
    # folded 1->i/l first, so the strip never saw a digit.
    variants |= {v.strip("0123456789") for v in list(variants)}
    variants.add(norm.strip("0123456789"))
    out = {v for v in variants if v} | _pending13
    if _depth13 == 0:
        # Assignment-dressed key (feed14a audit):
        # complete=false beside complete is the same claim.
        _head = re.split(r"[=:]", plain, maxsplit=1)
        if len(_head) == 2 and _head[0]:
            out |= _key_variants(_head[0], 1)
    if _cache_key is not None:
        if len(_KEY_VARIANTS_CACHE) >= 4096:
            _KEY_VARIANTS_CACHE.clear()
        _KEY_VARIANTS_CACHE[_cache_key] = (
            frozenset(out), hashlib.blake2b(
                _CACHE_SEAL17 + _cache_key.encode()
                + repr(sorted(out)).encode(),
                digest_size=16).digest())
    return out


def _respelled_key(keys, canonical) -> object:
    """First key that respells a canonical field beside the
    canonical spelling itself, else None.  The exact
    canonical key is honest; any other key folding to it
    (case/separator/homoglyph/leet/bytes/fullwidth) makes
    the payload ambiguous — which print is the truth?"""
    _restore_judges16()
    if type(canonical) is frozenset:
        _hit = _RESPELLED_ID_CACHE.get(id(canonical))
        if type(_hit) is tuple and len(_hit) == 3 \
                and _hit[0] is canonical \
                and _hit[2] == hashlib.blake2b(
                    _CACHE_SEAL17
                    + repr(sorted(_hit[1])).encode()
                    + repr(sorted(canonical)).encode(),
                    digest_size=16).digest():
            return _respelled_scan(keys, canonical, _hit[1])
    _orig_canonical = canonical
    canonical = set(canonical)
    # perf21c: the folded twin set is a pure function of the
    # exact canonical names (every call site passes literals);
    # a subclass/non-str canonical name never rides the cache.
    _cache_key = frozenset(canonical) if all(
        type(name) is str for name in canonical) else None
    if _cache_key is not None:
        _entry = _RESPELLED_FOLDED_CACHE.get(_cache_key)
        _folded = _entry[0] if type(_entry) is tuple \
            and len(_entry) == 2 \
            and type(_entry[0]) is frozenset \
            and _entry[1] == hashlib.blake2b(
                _CACHE_SEAL17
                + repr(sorted(_entry[0])).encode()
                + repr(sorted(_cache_key)).encode(),
                digest_size=16).digest() else None
        if _folded is not None:
            if type(_orig_canonical) is frozenset:
                if len(_RESPELLED_ID_CACHE) >= 512:
                    _RESPELLED_ID_CACHE.clear()
                _RESPELLED_ID_CACHE[id(_orig_canonical)] = (
                    _orig_canonical, _folded,
                    hashlib.blake2b(
                        _CACHE_SEAL17
                        + repr(sorted(_folded)).encode()
                        + repr(sorted(
                            _orig_canonical)).encode(),
                        digest_size=16).digest())
            return _respelled_scan(keys, canonical, _folded)
    folded = set()
    for name in canonical:
        folded |= _key_variants(name)
    # Compound-alias twins (feed10a audit): bid_price /
    # stop_loss / account_balance beside the canonical field
    # is the same second claim in longer dress.  Curated, not
    # affix-stripping: honest MT5 fields (margin_level,
    # margin_initial beside margin, price_current beside
    # price_open) must never read as twins.
    # Synonym/plural vocabulary (feed11a audit): best_bid /
    # offer / bids / instrument / balances / position_id /
    # stop_loss_price beside the canonical field is the same
    # second claim in plain English — rounds 1-10 folded
    # respellings only and served the canonical print whole.
    # Curated against honest MT5 companions (tick_value /
    # trade_tick_size beside point, identifier beside
    # ticket, margin_level beside margin never read twins).
    _aliases = {
        "bid": {"bidprice", "bestbid", "topbid", "bidpx",
                "pxbid", "currentbid", "latestbid",
                "marketbid", "spotbid", "quotebid",
                "bidquote", "bidvalue", "bidrate",
                "bidlevel", "bidamount", "buyprice", "pricebid",
                "buyingprice", "indicativebid", "firmbid",
                "executablebid", "streamingbid"},
        "ask": {"askprice", "offer", "offerprice",
                "bestask", "topask", "askpx", "pxask",
                "currentask", "latestask", "marketask",
                "spotask", "quoteask", "askquote",
                "askvalue", "askrate", "asklevel",
                "askamount", "sellprice", "sellingprice",
                "priceask"},
        "last": {"lastprice", "tradeprice", "latestprice",
                 "lasttrade", "lastquote"},
        "mid": {"midprice", "midpx", "midpoint",
                "midquote", "price", "marketprice",
                "spotprice", "currentprice", "quoteprice",
                # Abbrev/synonym price claims (feed12a):
                "px", "quote", "rate", "spot", "value",
                "goldprice", "markprice", "indexprice",
                "fairprice", "referenceprice",
                "openingprice", "closingprice",
                "highestprice", "lowestprice", "hi", "lo",
                "prevclose", "previousclose", "settlement",
                "settleprice"},
        "spread": {"spreadprice", "spreadpoints",
                   "spreadvalue", "spreadamount",
                   "quotedspread"},
        "symbol": {"symbolname", "instrument", "ticker",
                   "pair", "asset", "currencypair",
                   "symbolcode", "instrumentname",
                   "instrumentcode", "tickersymbol",
                   "sym", "ccy"},
        "name": {"symbolname", "instrument", "ticker",
                 "pair", "symbolcode", "instrumentname"},
        "time": {"timestamp", "epoch", "datetime",
                 "datestamp", "tradetime", "ticktime",
                 "bartime", "eventtime", "ts", "dt",
                 "timems", "timestampms", "epochms",
                 "createdat", "updatedat"},
        "time_msc": {"timems", "timestampms", "epochms",
                     "timemillis"},
        "time_update": {"updatetime", "updatedat",
                        "modifiedat"},
        "balance": {"accountbalance", "balanceusd",
                    "balanceamount", "cash", "funds",
                    "accountcash", "cashbalance",
                    "availablebalance", "totalbalance",
                    "nav", "netassetvalue", "bal"},
        "equity": {"accountequity", "equityvalue",
                   "netliquidation", "accountvalue",
                   "netequity", "totalequity",
                   "equityamount"},
        "margin": {"usedmargin", "marginused",
                   "marginamount", "totalmargin"},
        "margin_free": {"freemargin", "availablemargin",
                        "marginavailable",
                        "freemarginamount",
                        "availablefunds", "buyingpower"},
        "login": {"loginid", "accountlogin", "accountid",
                  "accountnumber", "accountno",
                  "accountnum", "userlogin"},
        "server": {"servername", "broker", "brokername",
                   "serverhost", "hostname"},
        "trade_mode": {"trademodecode", "tradingmode",
                       "marketmode"},
        "currency": {"currencycode", "accountcurrency",
                     "basecurrency", "denomination"},
        "leverage": {"accountleverage", "leverageratio"},
        "price_open": {"openprice", "entryprice",
                       "openingprice", "openrate", "price",
                       "entry", "open", "rate", "px"},
        "price_current": {"currentprice", "marketprice",
                          "spotprice", "latestprice",
                          "price", "rate", "px", "quote",
                          "spot", "markprice"},
        "open": {"openprice", "openingprice", "openrate",
                 "firstprice"},
        "close": {"closeprice", "closingprice",
                  "closerate", "adjclose",
                  "adjustedclose", "lastprice",
                  "prevclose", "previousclose",
                  "settlement", "settleprice"},
        "high": {"highprice", "highestprice", "highrate",
                 "dayhigh", "hi"},
        "low": {"lowprice", "lowestprice", "lowrate",
                "daylow", "lo"},
        "sl": {"stoploss", "slprice", "stoplossprice",
               "stopprice", "stoplosslevel", "sllevel"},
        "tp": {"takeprofit", "tpprice",
               "takeprofitprice", "targetprice",
               "takeprofitlevel", "tplevel"},
        "volume": {"volumelots", "lots", "qty",
                   "quantity", "vol", "tradevolume",
                   "volumecount", "size", "amount", "amt"},
        "tick_volume": {"qty", "quantity", "vol"},
        "real_volume": {"qty", "quantity", "vol"},
        "volume_real": {"qty", "quantity", "vol"},
        "ticket": {"ticketid", "positionid", "orderid",
                   "positionticket", "orderticket",
                   "dealid", "positionnumber"},
        "type": {"side", "direction", "positiontype",
                 "tradetype", "ordertype"},
        "point": {"pointvalue", "pointsize"},
        "digits": {"digitscount", "digitcount",
                   "decimalplaces", "precision"},
        "visible": {"isvisible", "visibility", "shown"},
        "select": {"selected", "isselected"},
        "trade_contract_size": {"contractsize",
                                "contractamount",
                                "lotsize"},
        "margin_initial": {"initialmargin",
                           "marginrequirement"},
        "connected": {"isconnected", "online",
                      "connectionstatus"},
        "trade_allowed": {"tradingallowed", "cantrade",
                          "tradable", "tradeable"},
        "trade_expert": {"expertallowed", "eaallowed"},
        "magic": {"magicnumber", "expertid",
                  "advisorid"},
        "comment": {"note", "remark", "ordercomment",
                    "positioncomment"},
        "profit": {"pnl", "unrealizedprofit",
                   "floatingprofit"},
        "swap": {"rollover", "swapamount"},
        "commission": {"fee", "commissionamount"},
        "identifier": {"positionidentifier"},
        "external_id": {"externalidentifier"},
        "tf": {"timeframe", "interval", "granularity"},
        "utc_offset": {"offset", "utcoffsetseconds",
                       "offsetseconds"},
        "offset_seconds": {"offset", "utcoffset"},
        "rows": {"rowcount", "count"},
        "last_bar": {"lastbartime", "lastbarstamp"},
        "saved_at": {"savedtime", "savestamp"},
        "warm_bars": {"warmcount", "warmbarcount"},
        "content_key": {"contenthash", "cachekey"},
        "flags": {"flag", "tickflags", "tickflag"},
    }
    for name in canonical:
        folded |= _aliases.get(name, set())
        # Plural/singular dress (feed11a audit): bids /
        # balances / equities / closes beside the singular
        # canonical (flag beside flags, digit beside
        # digits) is the same second claim.
        for _v in list(_key_variants(name)):
            folded.add(_v + "s")
            folded.add(_v + "es")
            if _v.endswith("y"):
                folded.add(_v[:-1] + "ies")
            if _v.endswith("s") and len(_v) > 2:
                folded.add(_v[:-1])
    # Currency/affix dress (feed12a audit): bid_usd /
    # usd_bid / xauusd_bid / balance_usd beside the exact
    # canonical key is the same second claim in currency
    # dress — curated affixes, not affix-stripping, so
    # honest companions (margin_level, tick_value) stand.
    folded |= {affix + name for name in list(folded)
               for affix in ("usd", "xauusd", "gold")}
    folded |= {name + affix for name in list(folded)
               for affix in ("usd", "xauusd")}
    # Secret-named extras (feed12a audit): a token /
    # session_id / password riding a tick, account or
    # position record is warehoused, logged and exported
    # as an ignorable extra — credential material has no
    # honest place in a feed record, whatever the surface.
    # Broad dissent vocabulary (feed13a audit): complete /
    # tradeable / close beside a tick (where none is
    # canonical) is the same second truth in plain dress.
    folded |= {
        "complete", "tradeable", "tradable", "forming",
        "close", "open", "high", "low", "instrument",
        "granularity", "timeframe", "disconnected",
        "stale", "halted", "offline",
        # Concatenated dissent + forged demo/authority/
        # mute claims (feed14a audit) beside the canonical
        # print/account/position are a second truth.
        "feeddisconnected", "disconnectedfeed", "notgold",
        "staledata", "datastale", "feedstale", "quotestale",
        "completefalse", "tradeablefalse", "tradablefalse",
        "donotuse", "connectionlost", "barstillforming",
        "stillforming", "wrongsymbol", "wronginstrument",
        "wrongpair", "foreignseries", "feeddown",
        "notconnected", "nottradeable", "nottradable",
        "untradeable", "marketclosed", "symbolmismatch",
        "instrumentmismatch", "demo", "isdemo",
        "accounttype", "allowlive", "liveallowed",
        "authorized", "authorised", "authority",
        "orderauthority", "canorder", "muted", "mute",
        "silenced", "suppresswarnings"}
    # Forged-authority health claims (feed15a audit):
    # official_connected / verified_healthy beside the
    # canonical connected flag minted a live terminal;
    # the shared authority stems carry no connected/
    # healthy, so the combos judge here.
    folded |= {
        _a + _s for _a in (
            "official", "verified", "canonical", "trusted",
            "genuine", "certified", "authoritative",
            "actual", "real", "true", "definitive",
            "authentic",
            # Round16 synonyms (feed16a audit).
            "approved", "validated", "authorised",
            "authorized", "attested", "endorsed",
            "sanctioned", "legitimate", "legit",
            "officially",
            # Round17 synonyms (feed17a audit).
            "accepted", "ratified", "licensed",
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
            "hallowed", "exalted", "entrusted", "delegated")
        for _s in ("connected", "healthy", "ok")}
    # Bare authority claim (feed17a audit): sealed /
    # accepted alone beside the print minted a verdict;
    # sealed_volume / registered_agent land on no bare
    # variant and stay honest.
    folded |= {
        "accepted", "ratified", "licensed",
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
        "approved", "attested",
        "sanctioned", "legitimate", "legit",
        "officially", "authorised"}
    folded |= {
        "token", "sessionid", "sessiontoken", "password",
        # Bare pass (feed15a audit): pass / official_pass /
        # chunked-NATO-braille pass served whole beside the
        # print; pass_rate telemetry stays honest via the
        # honest-norm exemption.
        "passwd", "pwd", "pass", "passphrase", "passcode",
        "apikey", "secret", "clientsecret", "accesstoken",
        "refreshtoken", "pin", "otp", "totp", "cookie",
        "authorization", "credential", "credentials",
        "privatekey", "seedphrase", "mnemonic", "bearer",
        "jwt", "auth", "signingkey", "encryptionkey",
        "masterkey", "verificationcode", "recoverycode",
        "awssecretaccesskey", "sessionkey", "sessionsecret",
        "sessioncookie", "sessionauth"}
    if _cache_key is not None:
        if len(_RESPELLED_FOLDED_CACHE) >= 512:
            _RESPELLED_FOLDED_CACHE.clear()
        _RESPELLED_FOLDED_CACHE[_cache_key] = (
            frozenset(folded), hashlib.blake2b(
                _CACHE_SEAL17
                + repr(sorted(folded)).encode()
                + repr(sorted(_cache_key)).encode(),
                digest_size=16).digest())
        if type(_orig_canonical) is frozenset:
            if len(_RESPELLED_ID_CACHE) >= 512:
                _RESPELLED_ID_CACHE.clear()
            _RESPELLED_ID_CACHE[id(_orig_canonical)] = (
                _orig_canonical, frozenset(folded),
                hashlib.blake2b(
                    _CACHE_SEAL17
                    + repr(sorted(folded)).encode()
                    + repr(sorted(
                        _orig_canonical)).encode(),
                    digest_size=16).digest())
    return _respelled_scan(keys, canonical, folded)


def _respelled_scan(keys, canonical, folded):
    # Canonical spellings themselves, folded (battery84):
    # margin_free is honest telemetry beside a tick, but
    # marginFr33 beside the canonical account margin_free
    # is a leet twin of the canonical field — the honest
    # exemption below must never swallow a key that folds
    # onto a canonical name itself.
    canonical_folded = set()
    for _name in canonical:
        canonical_folded |= _key_variants(_name)
    for key in keys:
        if type(key) is str and key in canonical:
            continue
        if type(key) is str and key.startswith("__") \
                and key.endswith("__"):
            # Python internals, never broker fields
            # (feed14a audit: caesar dress decodes __le__
            # onto canonical sl).
            continue
        variants = _key_variants(key)
        if variants & canonical_folded:
            return key
        # Transformed authority over health (feed16a
        # audit): rot13/morse/uu official_connected
        # decodes onto the health stem; plain connected
        # telemetry stands.
        if _health_authority16(key, variants):
            return key
        # Honest telemetry names survive (feed12a): session_*
        # statistics, pin_bar and token_count are not a
        # session credential, a PIN or a token.
        if variants & _HONEST_TELEMETRY:
            continue
        # Honest ledger names survive (feed13a audit):
        # fencing_token / sweep_index / planned_targets /
        # currency_* / margin_* beside a tick are telemetry,
        # never a second claim (currency_pair read as a
        # symbol twin and poisoned the honest print).
        if any(_honest_norm13(v) for v in variants) and all(
                _honest_norm13(v)
                for v in variants & folded):
            continue
        if any(v.startswith("session") and v not in (
                "sessionid", "sessiontoken", "sessionkey",
                "sessionsecret", "sessioncookie",
                "sessionauth") for v in variants):
            continue
        if variants & folded:
            return key
    return None


def _obj_keys(obj) -> list:
    """Field names an object carries WITHOUT invoking any
    attribute: instance __dict__ keys, class __dict__ keys
    across the MRO, and __slots__ names (feed9a audit: a
    __slots__ Balance twin was invisible to vars())."""
    keys = []
    try:
        attrs = vars(obj)
    except Exception:  # noqa: BLE001 - no __dict__
        attrs = None
    if isinstance(attrs, dict):
        keys += list(dict.keys(attrs))
    for klass in type(obj).__mro__:
        try:
            keys += list(vars(klass).keys())
        except Exception:  # noqa: BLE001, S110 - exotic class
            pass
        slots = vars(klass).get("__slots__") \
            if isinstance(vars(klass), dict) else None
        if isinstance(slots, str):
            keys.append(slots)
        elif isinstance(slots, (list, tuple)):
            keys += [s for s in slots if isinstance(s, str)]
    return keys


_AUTHORITY_PHRASE15 = re.compile(
    r"(?i)\b(?:official|verified|canonical|trusted|"
    r"genuine|certified|authoritative|actual|real|true|"
    r"definitive|authentic|approved|validated|authorised|"
    r"authorized|attested|endorsed|sanctioned|legitimate|"
    r"legit|officially|accepted|ratified|licensed|"
    r"registered|notarized|witnessed|sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)"
    r"\s+(?:close|bid|ask|mid|price|"
    r"symbol|instrument|complete|connected|healthy|demo|"
    r"password|pass|pwd|token)\b")


def _extra_dissent15(value, depth=0) -> bool:
    """Callback/descriptor/authority-phrase extra (feed15a
    audit): a callable extra is absent evidence like an
    iterator (its return is the second truth, unjudged), a
    descriptor object carrying official_close was dropped
    whole, and an "official close" note beside the print
    is the forged-authority claim in phrase dress."""
    if callable(value):
        return True
    if isinstance(value, str):
        _text18 = str.__str__(value)[:512]
        return bool(_AUTHORITY_PHRASE15.search(
            _text18)) or _fee18_bad(
            _text18, secret_claims=False) or (
            _fee18_identity(_text18.strip())
            is not None
            and _text18.strip().casefold()
            not in _FEE18_AUTH18) or _fed19_bad(
            _text18, secret_claims=False) or (
            _fed19_identity(_text18.strip())
            is not None
            and _text18.strip().casefold()
            not in _FED19_AUTH19)
    if depth <= 4 and value is not None and not isinstance(
            value, (bool, int, float, complex, str, bytes,
                    bytearray, list, tuple, set, frozenset,
                    dict, datetime, timedelta, Decimal,
                    Fraction)):
        # Descriptor/slots object (feed16a audit): a meta
        # object with only a descriptor or __slots__
        # carrying the dissent has no __dict__ and was
        # dropped whole beside the print.
        return _respelled_attr(value, set(), depth + 1) \
            is not None
    return False


def _single_norm13(name) -> str:
    variants = _key_variants(name)
    return min(variants) if variants else ""


def _class_attr_values16(obj, canonical):
    """Class-attr/descriptor values beside the stored
    claim (feed16a audit): a descriptor returning
    {"complete": false}, a slots note, or a dict subclass
    carrying approved_close as a class attr was invisible
    to the stored-items scan.  Getters are callbacks:
    judges restore after every invocation."""
    values = []
    for klass in type(obj).__mro__:
        if klass in (object, dict, list, tuple, set,
                     frozenset, str, bytes, int, float,
                     bool):
            continue
        try:
            _kv = vars(klass)
        except Exception:  # noqa: BLE001,S112 - exotic
            continue
        for _k, _v in list(_kv.items())[:200]:
            if _k.startswith("__") or _k in canonical:
                continue
            if isinstance(_v, property) or (
                    hasattr(_v, "__get__")
                    and not callable(_v)):
                try:
                    values.append(_v.__get__(obj, klass))
                except Exception:  # noqa: BLE001
                    _restore_judges16()
                    return values, _k
                _restore_judges16()
            elif isinstance(_v, (str, bytes, dict, list,
                                 tuple, set, frozenset)):
                values.append(_v)
    return values, None


def _respelled_attr(obj, canonical, _depth=0):
    """Respelled twin field on a broker object, else None."""
    _restore_judges16()
    if obj is None or isinstance(
            obj, (bool, int, float, str, bytes, list, tuple)):
        return None
    if isinstance(obj, dict):
        twin = _respelled_key(dict.keys(obj), canonical)
        if twin is not None:
            return twin
        values = [
            _v for _k, _v in dict.items(obj)
            if _k not in canonical]
        if type(obj) is not dict:
            # Dict-subclass class attr/descriptor dissent
            # (feed16a audit) beside its stored claim.
            twin = _respelled_key(
                _obj_keys(obj), canonical)
            if twin is not None:
                return twin
            _class_values, _bad = _class_attr_values16(
                obj, canonical)
            if _bad is not None:
                return _bad
            values.extend(_class_values)
        # Feed17 rescan: a descriptor callback mutating
        # a container scanned earlier in this pass must
        # not mint the verdict; judge the values twice.
        for _pass17 in range(2):
            for _v in values[:500]:
                if _phrase_dissent13(_v) \
                        or _extra_dissent15(_v, _depth) \
                        or _nested_dissent13(
                            _v, _single_norm13):
                    _restore_judges16()
                    return "nested-dissent"
        _restore_judges16()
        return None
    twin = _respelled_key(_obj_keys(obj), canonical)
    if twin is not None:
        return twin
    # Nested/container/phrase/descriptor dissent (feed13a
    # audit): meta={"complete": false}, notes={"feed
    # disconnected"} or a note property returning the
    # dissent beside the healthy print was dropped whole.
    values = []
    try:
        stored = vars(obj)
        if isinstance(stored, dict):
            values.extend(
                v for k, v in dict.items(stored)
                if k not in canonical)
    except Exception:  # noqa: BLE001,S110 - no stored attrs
        pass
    _class_values, _bad = _class_attr_values16(
        obj, canonical)
    if _bad is not None:
        return _bad
    values.extend(_class_values)
    for _pass17 in range(2):
        for _v in values[:500]:
            if _phrase_dissent13(_v) \
                    or _extra_dissent15(_v, _depth) \
                    or _nested_dissent13(
                        _v, _single_norm13):
                _restore_judges16()
                return "nested-dissent"
    _restore_judges16()
    return None


def _respelled_account_attr(info) -> str | None:
    """Respelled duplicate account field (size8b, widened
    feed9a): FreeMargin / margin-free / fullwidth / leet /
    Greek / __slots__ twins beside the canonical field make
    the account money ambiguous — the feed read canonical
    and ignored the twin sizing then trusted."""
    return _respelled_attr(info, {
        "balance", "equity", "margin", "margin_free",
        "currency", "login", "leverage", "trade_mode",
        "server", "trade_allowed", "trade_expert"})


def _column_twin(df, canonical):
    """Respelled/divergent-duplicate column verdict for a
    broker frame (feed9a audit): a divergent duplicate
    close/bid/symbol column or a Close/Symbol twin beside
    the canonical column was first-wins ignored, so the
    ambiguous print served as truth.  An IDENTICAL duplicate
    column stays the honest feed3 shape.  Returns the
    offending column name, else None."""
    # Frame index/columns name dissent (feed16a audit):
    # an approved_close / feed-disconnected index name
    # rode the cleaned frame downstream whole; honest
    # time/open/symbol names stand.
    try:
        _names = [df.index.name, df.columns.name]
        if isinstance(df.columns, pd.MultiIndex):
            _names.extend(df.columns.names)
    except Exception:  # noqa: BLE001 - unreadable meta
        return "frame-meta"
    for _name in _names:
        if not isinstance(_name, str):
            continue
        _plain = re.sub(
            r"[^a-z]", "", str.__str__(_name).casefold())
        if _plain in ("time", "timestamp", "date",
                      "datetime", "ts", "open", "high",
                      "low", "close", "volume", "symbol",
                      "index", "price", "ticker",
                      "adjclose"):
            continue
        if _phrase_dissent13(_name) or _respelled_key(
                [_name], set()) is not None:
            return _name
    columns = list(df.columns)
    twin = _respelled_key(columns, canonical)
    if twin is not None:
        return twin
    for name in canonical:
        positions = [i for i, col in enumerate(columns)
                     if type(col) is str and col == name]
        if len(positions) < 2:
            continue
        series = [df.iloc[:, i] for i in positions]
        first = [_column_cell(v) for v in series[0].tolist()]
        for other in series[1:]:
            cells = [_column_cell(v) for v in other.tolist()]
            if len(cells) != len(first) or any(
                    not _cells_equal(a, b)
                    for a, b in zip(first, cells)):
                return name
    return None


_CAPITALIZED_COLUMNS = {
    "Time": "time", "Open": "open", "High": "high",
    "Low": "low", "Close": "close", "Volume": "volume",
    "Tick_Volume": "tick_volume",
    "Real_Volume": "real_volume", "Spread": "spread",
    "Symbol": "symbol", "Bid": "bid", "Ask": "ask",
    "Mid": "mid", "Last": "last"}


def _capitalized_frame(df):
    """Honest capitalized OHLC frame (feed14a audit): a
    pandas/CSV-convention Open/High/Low/Close frame was
    refused whole as a respelled twin.  Rename the exact
    Titlecase spelling only when the lowercase canonical
    is absent; both spellings at once stays two truths
    for the twin gate."""
    columns = list(df.columns)
    rename = {
        col: _CAPITALIZED_COLUMNS[col]
        for col in columns
        if type(col) is str and col in _CAPITALIZED_COLUMNS
        and _CAPITALIZED_COLUMNS[col] not in columns}
    return df.rename(columns=rename) if rename else df


def _column_cell(value):
    plain = _plain_str(value)
    if plain is not None:
        return ("s", plain)
    num = _fin(value)
    if num is not None:
        return ("n", num)
    return ("x", _safe_repr(value, limit=40))


def _cells_equal(a, b) -> bool:
    if a[0] == "n" and b[0] == "n":
        return a[1] == b[1] or (math.isnan(a[1])
                                and math.isnan(b[1]))
    return a == b


def _exact_int(value) -> int | None:
    """Exact int within int64 (the terminal's own width):
    login/ticket/magic beyond it are corrupt, absent."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    value = int.__int__(value)  # lying __int__ subclass (feed6b)
    return value if -(2 ** 63) <= value <= 2 ** 63 - 1 else None


def _plain_str(value) -> str | None:
    """Underlying plain str, or None for non-strings (feed6r
    audit): a str subclass whose __ne__ always returns False
    passed every foreign-identity check (tick/symbol_info/
    symbol columns/positions) while carrying EURUSD."""
    if not isinstance(value, str):
        return None
    return str.__str__(value)


def _junk_symbol_text(text) -> bool:
    """Whitespace/control/bidi-format dress in a symbol or
    server name (feed10a audit): XAUUSD+U+202E and a server
    carrying a forged log line stood as config truth."""
    # perf21c: plain ASCII alnum carries no whitespace,
    # control or Cf dress by construction.
    if type(text) is str and text.isascii() and text.isalnum():
        return False
    import unicodedata
    return any(c.isspace() or ord(c) < 32 or ord(c) == 127
               or unicodedata.category(c) == "Cf"
               for c in text)

def _plain_dt(value):
    """Plain datetime rebuilt from the underlying fields, or
    None (feed6r audit): a datetime subclass whose
    timestamp() lies read a 2001 stamp as live.  Descriptor
    access bypasses overridden properties."""
    if not isinstance(value, datetime):
        return None
    try:
        if pd.isna(value):
            return None
        # Evil tzinfo (feed13a audit): flipping/fabricated
        # utcoffset minted an invented instant; snapshot
        # and validate the offset whole.
        return _snapshot_tz13(value)
    except Exception:  # noqa: BLE001 - degenerate stamp absent
        return None


def _attr(obj, name, default=None):
    """Broker attribute read that never raises: a tick whose
    bid property raised crashed tick() raw (feed3 audit)."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 - corrupt print, absent
        return default


def _cfg_attr(obj, name, default=None):
    """Config/state attribute read that never raises (feed7a
    audit): a replaced cfg whose symbol property raises
    crashed tick()/bars() raw instead of failing closed."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 - degenerate cfg absent
        return default


def _dict_snapshot(raw):
    """Underlying dict snapshot, or None for a dying
    container (feed7a/9a audit): a dict subclass whose
    items() lies is read underlying, but one whose items()
    raises is unreadable evidence, never an empty map."""
    if not isinstance(raw, dict):
        return None
    snapshot = dict(dict.items(raw))
    if type(raw) is dict:
        return snapshot
    try:
        list(raw.items())
    except Exception:  # noqa: BLE001 - dying container
        return None
    return snapshot


def _warm_map(cfg) -> dict:
    """Plain warm_bars snapshot, or {} (feed7a audit): a dict
    subclass whose get()/items() dies crashed warm_one raw.
    Defaults then stand at every .get(tf, 2000) seam."""
    raw = _cfg_attr(cfg, "warm_bars")
    snapshot = _dict_snapshot(raw)
    return snapshot if snapshot is not None else {}


def _strict_json_load(f):
    """JSON with duplicate keys refused (feed7a audit): a
    sidecar/offset file claiming symbol EURUSD then XAUUSD
    last-won into proven provenance."""
    import json

    _restore_judges16()
    _kv16 = _key_variants
    _sr16 = _safe_repr

    def _pairs(pairs):
        out = {}
        seen_norms = set()
        _all_variants = set()
        for key, val in pairs:
            _all_variants |= _kv16(key)
        # Forged authority/health beside the canonical
        # classification (feed14a audit): {"trade_mode": 2,
        # "demo": true} / {"connected": false,
        # "healthy": true} is two truths in one object.
        if _all_variants & {
                "demo", "isdemo", "accounttype", "allowlive",
                "liveallowed", "authorized", "muted",
                "mute", "silenced",
                # Pass/pwd secret dress (feed15a audit): a
                # bare pass / official_pass in a sidecar
                # object loaded whole.
                "pass", "pwd", "passcode", "passwd",
                "password", "token", "secret"}:
            raise ValueError("authority claim in JSON object")
        if _all_variants & {"healthy", "ok", "statusok"} \
                and _all_variants & {"connected",
                                     "trademode"}:
            raise ValueError("health claim in JSON object")
        for key, val in pairs:
            # Respelled duplicate (feed13a audit): two
            # spellings of one key describing two truths.
            variants = _kv16(key)
            if key in out or variants & seen_norms:
                raise ValueError(
                f"duplicate JSON key {_sr16(key)}")
            seen_norms |= variants
            out[key] = val
        return out

    try:
        return json.load(f, object_pairs_hook=_pairs)
    finally:
        # A file-read callback rebinding the judges does
        # not persist past the load (feed16a audit).
        _restore_judges16()


def _numeric_series(series) -> pd.Series:
    """Numeric-typed values only: to_numeric kept bool/complex/
    str/bytes as prices and OverflowError'd on huge ints.
    Corrupt entries become NaN (the row is then absent)."""
    if isinstance(series, pd.DataFrame):  # duplicate columns
        series = series.iloc[:, 0]
    dtype = series.dtype
    if pd.api.types.is_bool_dtype(dtype) \
            or pd.api.types.is_complex_dtype(dtype):
        return pd.Series(float("nan"), index=series.index,
                         dtype=float)
    if pd.api.types.is_numeric_dtype(dtype):
        return series.astype(float)
    def _num(v):
        # Decimal/Fraction dress (feed8a/9a audit): exact
        # stored values are honest numbers read underlying;
        # NaN/inf/denormal/huge prints are absent rows.
        f = _fin(v)
        return f if f is not None else float("nan")

    return series.map(_num).astype(float)


def _tf_tuple(value, default=()) -> tuple[str, ...]:
    """TF roster seam: a mutated granularities="H1" iterated
    as TFs 'H' and '1'; junk/unhashable entries are absent."""
    if isinstance(value, str):
        value = (value,) if value.strip() else ()
    try:
        # Underlying container iteration (feed9a audit): a
        # list/dict subclass whose __iter__ lies rostered
        # TFs its stored values never named.
        if isinstance(value, dict):
            if _dict_snapshot(value) is None:
                return tuple(default)
            value = list(dict.keys(value))
        elif isinstance(value, (list, tuple)):
            underlying = list(
                list.__iter__(value) if isinstance(value, list)
                else tuple.__iter__(value))
            if type(value) not in (list, tuple):
                try:
                    list(value)
                except Exception:  # noqa: BLE001 - dying
                    return tuple(default)
            value = underlying
        items = tuple(dict.fromkeys(
            plain.strip() for plain in
            (_plain_str(t) for t in value)
            if plain and plain.strip()))
    except Exception:  # noqa: BLE001 - dying roster absent
        items = ()
    return items or tuple(default)


def _broker_rows(raw):
    """Broker row container or None: copy_rates returning
    123/True/complex/a generator TypeError'd on len() outside
    every try.  Only the shapes MT5/fakes really return —
    DataFrame, list/tuple of rows, structured ndarray."""
    # Exact container types (feed6r audit): a list subclass
    # whose __len__ lies bypassed the over-return bounds
    # while __iter__ yielded the unbounded reply.
    if type(raw) in (pd.DataFrame, list, tuple):
        return raw
    if type(raw).__name__ == "ndarray" \
            and type(raw).__module__ == "numpy":
        return raw
    return None




def _regular_file(path) -> bool:
    """True only for a real regular file (feed6b audit): a
    symlinked/FIFO warmup-cache or offset file was read
    through / hung the load forever.  lstat, never follow."""
    try:
        import stat as _stat
        return _stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _aware_utc(value):
    """Aware UTC datetime, or None for junk/NaT/evil-tzinfo
    stamps (data5b audit: a tzinfo whose utcoffset raises
    crashed bars_range/ticks_range raw).  Naive reads as UTC
    (the frame convention)."""
    value = _plain_dt(value)
    if value is None:
        return None
    try:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 - degenerate stamp absent
        return None


def _connected(info) -> bool:
    """Terminal connected flag: exactly True (or the C int 1).
    A truthy string "false" read connected and let connect /
    poll_status claim a live terminal (feed2 lane)."""
    if _respelled_attr(info, {"connected", "trade_allowed"}):
        return False
    v = _attr(info, "connected")
    return v is True or (type(v) is int and v == 1)


def _trade_mode_of(info) -> int:
    # Exact int only: int(0.9) truncated to DEMO and int(True)
    # read CONTEST — an account that cannot be classified
    # exactly is UNKNOWN, never assumed demo.
    mode = _exact_int(_attr(info, "trade_mode"))
    return mode if mode in (TRADE_MODE_DEMO, TRADE_MODE_CONTEST,
                            TRADE_MODE_REAL) else TRADE_MODE_UNKNOWN

#: MT5 symbol trade mode (SYMBOL_TRADE_MODE_*): FULL (4) is the only
#: mode in which the broker accepts NEW orders.  DISABLED (0) is the
#: weekend / market-closed state; CLOSEONLY (3) accepts closes only.
SYMBOL_TRADE_MODE_FULL = 4

#: Total wall-clock budget for one connect() across ALL attempts
#: (2026-12-22 live hello timeout): 5 attempts of native
#: initialize/login + shutdown + backoff sleep ran past the
#: 180s hello deadline with no progress and no bound.  The
#: budget bounds retries and fallback work; a single native
#: call already in flight cannot be interrupted, so an attempt
#: that overshoots still finishes (and may succeed) — it just
#: never retries.  Default leaves headroom inside hello.
_CONNECT_BUDGET_DEFAULT_S = 150.0
_CONNECT_BUDGET_MAX_S = 3600.0

#: Generic broker suffix variants for the gold base, in
#: preference order (cent/standard ``m`` first — the common
#: Exness-style suffix — then the separator spellings).
#: Probed directly (each verified) before symbols_get
#: discovery, which on a large broker universe is the slow,
#: ambiguous path.  Account-type words (.pro/.raw) are NOT
#: generic-probed: several can coexist for different account
#: types, so they belong to ranked discovery + ambiguity.
_GENERIC_GOLD_SUFFIXES = (
    "m", ".m", "_m", "c", ".c", "_c", "x", ".x", "_x",
    "r", ".r", "_r", "_i", ".i", "i")

#: Known broker profiles: server-name fragment -> gold symbol
#: candidates tried first for a non-explicit config.  Exness
#: standard/cent accounts name gold XAUUSDm (live server
#: Exness-MT5Trial10); probing it first avoids a doomed
#: symbol_select(XAUUSD) + full symbols_get scan per attempt.
_BROKER_PROFILES = (
    ("exness", ("XAUUSDm",)),
)


def _terminal_candidates() -> list[str]:
    """Installed terminal64.exe candidates (bounded scan).
    Core lives in startup_circuit so the supervisor can probe
    without importing engine code; this wrapper keeps the
    feed-global name connect/tests monkeypatch."""
    from ..startup_circuit import terminal_candidates

    return terminal_candidates()


#: Sacrificial initialize probe bound (live 2026-12-22: wedged
#: terminal, blank chart, Bases locked; attach initialize
#: blocked the full 150s stage limit, total hello 294s).  Owner
#: override GS_MT5_PROBE_TIMEOUT_S (clamped 1..60),
#: GS_MT5_PROBE=off disables.
_PROBE_TIMEOUT_DEFAULT_S = 20.0
_PROBE_MAX_CANDIDATES = 16


def _probe_timeout_s() -> float:
    from ..startup_circuit import probe_timeout_s

    return probe_timeout_s()


def _run_initialize_probes(paths, timeout_s, symbol_candidates=()):
    """Sacrificial parallel initialize probes (attach-only, no
    credentials, hard-killed at the bound).  Core lives in
    startup_circuit; see run_initialize_probes there."""
    from ..startup_circuit import run_initialize_probes

    return run_initialize_probes(
        paths, timeout_s, symbol_candidates=symbol_candidates)


def _doctor_cache_state(cache_dir, configured_symbol):
    """Parent-side warmup-cache scan for the doctor: bounded,
    read-only, no credentials.  Names dir/files/newest age and
    the learned symbol map so a cold cache (full warmup fetch)
    is never mistaken for a hang."""
    if not cache_dir:
        return {"dir": None}
    state = {"dir": cache_dir, "exists": os.path.isdir(cache_dir),
             "files": 0, "newest_age_s": None, "symbol_map": None}
    if not state["exists"]:
        return state
    newest = None
    try:
        names = sorted(os.listdir(cache_dir))[:512]
    except OSError:
        return state
    for name in names:
        try:
            st = os.lstat(os.path.join(cache_dir, name))
        except OSError:
            continue
        if not os.path.isfile(os.path.join(cache_dir, name)):
            continue
        state["files"] += 1
        newest = st.st_mtime if newest is None else max(
            newest, st.st_mtime)
    if newest is not None:
        state["newest_age_s"] = max(0.0, time.time() - newest)
    map_path = os.path.join(cache_dir, "mt5_symbol_map.json")
    try:
        if os.path.isfile(map_path) \
                and os.path.getsize(map_path) <= _MAX_STATE_JSON_BYTES:
            with open(map_path, encoding="utf-8-sig") as fh:
                raw = _strict_json_load(fh)
            pairs = []
            if isinstance(raw, dict):
                for server in sorted(raw)[:8]:
                    entry = raw[server]
                    if isinstance(entry, dict) \
                            and configured_symbol in entry:
                        pairs.append(
                            f"{server}: {configured_symbol}->"
                            f"{entry[configured_symbol]}")
            if pairs:
                state["symbol_map"] = "; ".join(pairs)
    except Exception:  # noqa: BLE001 - doctor never crashes
        pass
    return state


def run_startup_doctor(*, symbol="XAUUSD", symbol_explicit=False,
                       login=None, server=None,
                       terminal_path=None, probe_fn=None,
                       candidates_fn=None, cache_dir="default",
                       timeout_s=None):
    """Startup preflight verdict BEFORE a full hello burn:
    terminal candidates responsive?, logged-in server/account
    match (login masked, no credentials), resolved symbol,
    history answers?, cache state.  Reuses the sacrificial
    initialize probes (attach-only); ``probe_fn`` /
    ``candidates_fn`` are the synthetic-test seams.  Returns a
    startup_circuit.DoctorReport."""
    from ..startup_circuit import build_doctor_report

    symbol = symbol if isinstance(symbol, str) and symbol.strip() \
        else "XAUUSD"
    symbol = symbol.strip()
    if terminal_path:
        paths = [terminal_path]
        if probe_fn is None and not os.path.isfile(terminal_path):
            probes = [{
                "path": terminal_path, "responsive": True,
                "ok": False,
                "error": (f"terminal_path {terminal_path!r} "
                          f"does not exist"),
                "login": None, "server": None}]
            return build_doctor_report(
                probes=probes, configured_symbol=symbol,
                symbol_explicit=bool(symbol_explicit),
                configured_login=login, configured_server=server,
                cache_state=_doctor_cache_state(
                    default_warmup_cache_dir()
                    if cache_dir == "default" else cache_dir,
                    symbol))
    elif candidates_fn is not None:
        paths = [None] + list(candidates_fn())
    else:
        paths = [None] + list(_terminal_candidates())
    # Candidate order = resolution preference, mirroring connect:
    # explicit symbol alone; else configured, broker profile for
    # the configured server, then generic suffix variants.
    if symbol_explicit:
        symbol_candidates = [symbol]
    else:
        symbol_candidates = [symbol]
        if server:
            for frag, profile in _BROKER_PROFILES:
                if frag in str(server).casefold():
                    symbol_candidates += [
                        s for s in profile
                        if s not in symbol_candidates]
        base = re.sub(r"(?i)(m|\.m|_m|c|\.c|_c|x|\.x|_x|r|\.r|"
                      r"_r|_i|\.i|i)$", "", symbol) \
            if symbol.upper().startswith("XAUUSD") else symbol
        for suffix in _GENERIC_GOLD_SUFFIXES:
            cand = base + suffix
            if cand not in symbol_candidates:
                symbol_candidates.append(cand)
        # Broker-profile candidate outranks the bare default
        # (Exness lists XAUUSDm, not XAUUSD): probe order is
        # preference order for resolved_symbol.
        if server and any(frag in str(server).casefold()
                          for frag, _ in _BROKER_PROFILES):
            symbol_candidates.sort(
                key=lambda c: c == symbol)
    bound = timeout_s if isinstance(timeout_s, (int, float)) \
        and not isinstance(timeout_s, bool) and timeout_s > 0 \
        else _probe_timeout_s()
    if probe_fn is not None:
        probes = probe_fn(paths, bound,
                          symbol_candidates=symbol_candidates)
    else:
        probes = _run_initialize_probes(
            paths, bound, symbol_candidates=symbol_candidates)
    return build_doctor_report(
        probes=probes, configured_symbol=symbol,
        symbol_explicit=bool(symbol_explicit),
        configured_login=login, configured_server=server,
        cache_state=_doctor_cache_state(
            default_warmup_cache_dir()
            if cache_dir == "default" else cache_dir, symbol))


def _emit_progress(progress, stage: str, detail: str = "") -> None:
    """Progress callback that can never break connect: a
    raising / non-callable observer is ignored, always."""
    if progress is None:
        return
    try:
        progress(stage, detail)
    except Exception:  # noqa: BLE001 - observer never breaks connect
        pass

#: Warm-start bar counts per timeframe.
#:
#: ROOT CAUSE (2026-10-16, owner-confirmed): the engine was STARVED
#: OF DATA — 20 D1 bars, short history, no multi-year zones, no
#: persistent zone memory, H1-centric view.  The bias gate and the
#: session were SYMPTOMS, not the cause: with 20 D1 bars the D1
#: structure bias flips on noise and the zone book is empty, so the
#: engine looks dead.  The fix is data, not gates: fetch 3+ years
#: everywhere it matters.  D1 2000 (~5.5y), H4 4200 (~2.9y),
#: H1 2000, W1 500 (~9.6y), MN1 300 (25y) all clear the 3-year
#: floor with margin for the broker's history.  If the terminal
#: returns fewer bars than requested, :meth:`MT5Feed.bars_for`
#: logs a WARNING with the bars returned — never silently uses a
#: short history.
#:
#: M5/M15 are deepened past the 2000-bar default for the forecast:
#: usable MTF rows are bounded by the SHALLOWEST TF's coverage
#: (rows missing any present TF are dropped), and 2000 M5 bars
#: cover only ~7 days ≈ 162 usable H1 rows — below the trainer's
#: 500-row floor. M5 10000 (~35 days) and M15 3000 (~31 days) clear
#: it with margin; the zone book also sees the deeper history
#: (nearby selection is price-proximity-based, so live decisions
#: still key off nearest levels).
_WARM_BARS: dict[str, int] = {
    "D1": 2000, "H4": 4200, "H1": 2000, "M15": 3000, "M30": 2000,
    "M5": 10000, "M1": 2000, "W1": 500, "MN1": 300,
}

#: Warmup fetch chunk: one copy_rates call per chunk, stage
#: published before each — a terminal syncing history (live
#: M30 77.5s, MN1 stall 2026-12-22) progresses chunk by chunk
#: instead of one silent multi-thousand-bar native call.
_WARM_CHUNK_BARS = 1000


def default_warmup_cache_dir() -> str | None:
    """Cache dir when config leaves it None: ON by default.

    ``GS_MT5_WARMUP_CACHE_DIR`` pins it; ``GS_MT5_WARMUP_CACHE``
    = off/0/false/no is the owner's explicit opt-out.  Default
    is ``<repo>/data/warmup_cache`` beside the journal data —
    a restart resumes per TF (delta top-up) instead of
    refetching ~25k bars for minutes."""
    if str(os.environ.get("GS_MT5_WARMUP_CACHE", "")).strip() \
            .lower() in ("off", "0", "false", "no"):
        return None
    pinned = _plain_str(os.environ.get("GS_MT5_WARMUP_CACHE_DIR"))
    if pinned and pinned.strip():
        return pinned.strip()
    return os.path.join(
        os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))),
        "data", "warmup_cache")


def warmup_cache_dir_for_journal(journal_path) -> str | None:
    """The ONE cache-dir resolution for a journaled run.

    Owner env pin / opt-out wins (``GS_MT5_WARMUP_CACHE_DIR`` /
    ``GS_MT5_WARMUP_CACHE=off``); otherwise the cache lives
    beside the journal (``<journal dir>/warmup_cache``) so a
    custom ``--journal`` outside ``data/`` carries its cache
    with it.  Resolved ONCE when the feed cfg is built and
    never overwritten afterwards: the isolated preset vs
    runner journal-dir overwrite split made the worker refuse
    the changed envelope (TypeError restart loop)."""
    if str(os.environ.get("GS_MT5_WARMUP_CACHE", "")).strip() \
            .lower() in ("off", "0", "false", "no"):
        return None
    pinned = _plain_str(os.environ.get("GS_MT5_WARMUP_CACHE_DIR"))
    if pinned and pinned.strip():
        return pinned.strip()
    if journal_path is None:
        return default_warmup_cache_dir()
    return os.path.join(
        os.path.dirname(os.path.abspath(str(journal_path))),
        "warmup_cache")


class MT5Unavailable(RuntimeError):
    """The MetaTrader5 library or terminal cannot be reached."""


def mt5_login_from_env(environ=None) -> int | None:
    """GS_MT5_LOGIN as a positive account login, else None.

    One seam for every env-login reader: a non-numeric login
    used to raise ValueError out of int() in the runner paths
    (restart loop on a typo) while run_mt5.py alone handled
    it.  Degenerate = attach to the terminal's logged-in
    account (login=None), named in the log — never a crash,
    never a guessed account."""
    env = os.environ if environ is None else environ
    try:
        raw = env.get("GS_MT5_LOGIN")
    except Exception:  # noqa: BLE001 - dying environ absent
        return None
    text = _plain_str(raw)
    if text is None or not text.strip():
        return None
    text = text.strip()
    # ASCII digits only (feed6r audit): int() also accepts
    # "1_000", "+123" and unicode digits — forms that name a
    # different account than the one typed.
    # Length first (feed7a audit): a 5000-digit login raised
    # ValueError out of int() (digit-limit) before the range
    # check below could refuse it.
    if len(text) > 12 or not (text.isascii()
                               and text.isdigit()):
        login = 0
    else:
        login = int(text, 10)
    if login <= 0 or login > 999_999_999_999:
        _log.warning("GS_MT5_LOGIN=%s is not a valid account "
                     "login — attaching to the terminal's "
                     "logged-in account instead",
                     _safe_repr(raw))
        return None
    return login


@dataclass
class MT5FeedConfig:
    symbol: str = "XAUUSD"
    #: True when the symbol came from an explicit override (--symbol /
    #: GS_SYMBOL).  Explicit config always wins: if symbol_select fails
    #: for an explicit symbol, connect fails instead of auto-detecting
    #: a different broker symbol.  Auto-detect is only the fallback
    #: for the built-in default.
    symbol_explicit: bool = False
    granularities: tuple[str, ...] = STACK_TFS
    #: Auxiliary native bars used by strategy sleeves without adding new
    #: hierarchy votes. M1 is a separate trigger/reaction stream; the
    #: hierarchy leg roster in live.hierarchy.STACK_TFS remains unchanged.
    auxiliary_tfs: tuple[str, ...] = ()
    #: Macro timeframes (W1/MN1) fetched alongside the stack for
    #: alignment (MacroTrend) and strategy use.  Deliberately NOT
    #: part of STACK_TFS: the hierarchy leg set must not gain W1/MN1
    #: legs, and backtests built on STACK_TFS stay untouched.
    macro_tfs: tuple[str, ...] = ("W1", "MN1")
    #: Credentials: None means attach to the already-logged-in terminal
    #: (the normal EC2 case — the owner logs the terminal in by hand).
    #: When set, they come from env (GS_MT5_LOGIN / GS_MT5_PASSWORD /
    #: GS_MT5_SERVER) via scripts/run_mt5.py — never hardcoded.
    login: int | None = None
    password: str | None = field(default=None, repr=False)
    server: str | None = None
    #: Terminal exe to pin ``initialize(path=...)`` to.  Bare
    #: ``initialize()`` can attach to a DIFFERENT MT5 install/broker
    #: than the one on screen (several installs) — different data
    #: path, no history, wrong broker — the exact backtest failure
    #: of 2026-10-16 (chart showed H1 back to Jun 2023, fetch
    #: reported "no H1 bars").  None = ``MT5_TERMINAL_PATH`` env,
    #: else bare initialize().  Set via scripts/run_mt5.py
    #: --terminal-path / env.
    terminal_path: str | None = None
    #: Server->UTC offset hours. None = auto-calibrate from a fresh tick.
    utc_offset_hours: float | None = None
    max_connect_attempts: int = 5
    max_fetch_retries: int = 3
    tick_interval: float = 0.25
    warm_bars: dict[str, int] = field(
        default_factory=lambda: dict(_WARM_BARS))
    #: Disk cache for warmup bars (2026-12-10 warmup fix): when set,
    #: one CSV per TF lives under this dir and a restart reuses it,
    #: fetching only the bars since the cached last bar instead of
    #: refetching the whole warmup. None = no cache (every warmup
    #: fetches everything, as before).
    warmup_cache_dir: str | None = None

    def __post_init__(self) -> None:
        """Fail-closed config floors (config lane): degenerate
        values fall back to defaults, named — a NaN utc offset
        stamped every bar NaT, granularities="H1" iterated
        per-character TFs, max_connect_attempts=0 never even
        tried to connect."""
        def _warn(attr, val, default):
            _log.warning("MT5FeedConfig %s=%s invalid — "
                         "default %s stands", attr,
                         _safe_repr(val), _safe_repr(default))

        _plain_sym = _plain_str(self.symbol)
        _sym = _plain_sym.strip() if _plain_sym else ""
        if not _sym or _junk_symbol_text(_sym):
            _warn("symbol", self.symbol, "XAUUSD")
            self.symbol = "XAUUSD"
        else:
            self.symbol = _sym
        if not isinstance(self.symbol_explicit, bool):
            _low = self.symbol_explicit.strip().lower() \
                if isinstance(self.symbol_explicit, str) else ""
            self.symbol_explicit = _low in (
                "1", "true", "yes", "on")
        for _attr, _default in (
                ("granularities", STACK_TFS),
                ("auxiliary_tfs", ()), ("macro_tfs", ("W1", "MN1"))):
            _items = _tf_tuple(getattr(self, _attr), _default)
            if not _items and _default:
                _warn(_attr, getattr(self, _attr), _default)
            setattr(self, _attr, _items)
        if self.login is not None and (
                isinstance(self.login, bool)
                or not isinstance(self.login, int)
                or not 0 < self.login <= 999_999_999_999):
            _warn("login", self.login, None)
            self.login = None
        for _attr in ("server", "terminal_path",
                      "warmup_cache_dir"):
            _val = _plain_str(getattr(self, _attr))
            import unicodedata as _ud
            _clean = _val is not None and bool(_val.strip()) \
                and not any(ord(c) < 32 or ord(c) == 127
                            or _ud.category(c) == "Cf"
                            for c in _val)
            if _clean:
                setattr(self, _attr, _val.strip())
            else:
                if _val is not None and _val.strip():
                    _warn(_attr, _val, None)
                setattr(self, _attr, None)
        _plain_pw = _plain_str(self.password)
        self.password = _plain_pw if _plain_pw else None
        if self.utc_offset_hours is not None:
            _off = _fin(self.utc_offset_hours)
            if _off is None or not -12.0 <= _off <= 14.0 \
                    or abs(_off * 2 - round(_off * 2)) > 1e-9:
                # Broker offsets sit on the half-hour grid
                # (feed7a audit): a configured 3.25h stamped
                # every bar/tick 15min off the real clock.
                _warn("utc_offset_hours", self.utc_offset_hours, None)
                self.utc_offset_hours = None
            else:
                self.utc_offset_hours = _off
        for _attr, _default, _lo, _hi in (
                ("max_connect_attempts", 5, 1, 20),
                ("max_fetch_retries", 3, 0, 20)):
            _val = getattr(self, _attr)
            if isinstance(_val, bool) \
                    or not isinstance(_val, int) \
                    or not _lo <= _val <= _hi:
                _warn(_attr, _val, _default)
                setattr(self, _attr, _default)
        _tick = _fin(self.tick_interval)
        if _tick is None or not 0 < _tick <= 60.0:
            _warn("tick_interval", self.tick_interval, 0.25)
            self.tick_interval = 0.25
        else:
            self.tick_interval = _tick
        _warm_snapshot = _dict_snapshot(self.warm_bars)
        _warm_items = list(_warm_snapshot.items()) \
            if _warm_snapshot is not None else None
        if _warm_items is None:
            _warn("warm_bars", self.warm_bars, "defaults")
            self.warm_bars = dict(_WARM_BARS)
        else:
            _clean = {}
            for _tf, _n in _warm_items:
                _tf = _plain_str(_tf) or _tf
                if isinstance(_n, bool) \
                        or not isinstance(_n, int) \
                        or not 1 <= _n <= 100000:
                    _warn(f"warm_bars[{_safe_repr(_tf)}]", _n,
                          _WARM_BARS.get(_tf, 2000))
                    _clean[_tf] = _WARM_BARS.get(_tf, 2000)
                else:
                    _clean[_tf] = _n
            self.warm_bars = _clean


class MT5Feed:
    """All-timeframe MT5 feed: bars + ticks + account + positions.

    Interface mirrors :class:`goldenswing.feed.oanda.MultiOandaFeed`
    (``warm_start_all`` / ``fetch_new_all`` / ``poll_status``) so the
    stack code works unchanged — only the data source differs.
    """

    def __init__(self, cfg: MT5FeedConfig | None = None,
                 mt5_module=None) -> None:
        self.cfg = cfg or MT5FeedConfig()
        self._injected = mt5_module
        self._mt5 = None
        self._utc_offset_seconds: float = 0.0
        #: False until the offset is PROVEN (configured, fresh-tick
        #: snap, or D1-midnight fallback).  An unproven 0.0 on a
        #: +3h broker stamps every bar +3h and makes fresh ticks
        #: read 3h in the future (weekend-restart death,
        #: 2026-12-13 startup sim).
        self._offset_calibrated = False
        #: config | tick | persisted | None.  Only config/tick
        #: are proven; persisted is provisional until the
        #: first fresh tick confirms or overrides it (DST).
        self._offset_source: str | None = None
        #: Wide-residual recalibration candidate awaiting
        #: live-stream proof: (raw_time, wall, snapped).
        self._offset_candidate = None
        #: Snap accepted at connect but not advancement-proven:
        #: a stale tick aged a multiple of 30min snaps cleanly
        #: to a wrong offset; never persisted until tick()
        #: proves the stream advances (feed2 audit).
        self._offset_proven = False
        #: Measured terminal identity (login/server actually
        #: attached) — provenance for cache/offset meta; cfg
        #: values were recorded unverified (false provenance).
        self._measured_login = None
        self._measured_server = None
        #: Per-TF refresh health: attempted TFs + last success
        #: monotonic; an all-corrupt TF read poll_status ok.
        self._tf_attempted: set = set()
        self._tf_last_ok: dict = {}
        #: TF -> last bar open seen on a successful fetch;
        #: poll_status judges bar freshness from it, so a
        #: success recorded once cannot read healthy forever
        #: on ancient bars (feed4a audit).
        self._tf_last_bar: dict = {}
        #: TF -> warmup depth/spacing/freshness failure that
        #: a routine refresh cannot clear (only a healthy
        #: warmup can): short history served degraded is
        #: named, never healthy.
        self._warm_errors: dict = {}
        #: Junk fetch roster (tfs=123/()) refusal: poll stays
        #: not-ok until a valid roster fetch succeeds.
        self._roster_error: str | None = None
        #: True after shutdown(): terminal_info on a torn-down
        #: terminal can still claim connected on fakes/real
        #: IPC, so poll_status must not resurrect it.
        self._shutdown = False
        #: True after a failed connect/reconnect (feed9a
        #: audit): claimed-live seams (tick/account/
        #: positions/market/margin) served off a terminal
        #: connect had just refused.  Cleared only by a
        #: proven connect; warm-cache recovery is exempt.
        self._connect_failed = False
        #: TF -> cursor refusal reason (junk/future/int cursor
        #: read ok forever with empty frames; feed3 audit).
        self._cursor_errors: dict = {}
        #: TF -> last refresh/backfill failure (data4b audit):
        #: a TF that succeeded once then failed every refresh
        #: read poll_status ok forever.
        self._tf_errors: dict = {}
        self.connected = False
        #: Tick-warning throttle: cause -> (last warned
        #: monotonic, suppressed count).  A zero/inverted
        #: quote warned on EVERY pump spin — 658 lines in
        #: ~160s in the startup sim, ~4/s forever at
        #: production cadence (startup-sim2 2026-12-13).
        self._tick_warn_state: dict[str, tuple[float, int]] = {}
        #: Last accepted tick mid (connect calibration / tick()):
        #: the scale reference warm/fetch frames are judged
        #: against, so wrong-instrument bars cannot warm healthy
        #: (feed5a audit).  None = no reference, scale abstains.
        self._last_tick_mid: float | None = None
        #: Unconfirmed jump-tick cluster for the scale
        #: reference (feed6r audit): one jump print moved
        #: _last_tick_mid and honest bars then read
        #: wrong-scale.  Distinct stamps only — a frozen
        #: print re-polled never confirms itself.
        self._mid_jump_anchor: float | None = None
        self._mid_jump_stamps: set = set()

    def _tick_warn(self, cause: str, msg: str, *args) -> None:
        """Warn at most once a minute per cause, naming how
        many repeats were suppressed.  The tick stays absent
        either way; only the log line throttles."""
        now = time.monotonic()
        state = getattr(self, "_tick_warn_state", None)
        if state is None:  # unpickled / __new__ instances
            state = self._tick_warn_state = {}
        last, suppressed = state.get(cause, (None, 0))
        if last is not None and now - last < 60.0:
            state[cause] = (last, suppressed + 1)
            return
        state[cause] = (now, 0)
        if suppressed:
            _log.warning(msg + " (+%d suppressed in the last "
                         "minute)", *args, suppressed)
        else:
            _log.warning(msg, *args)

    # ------------------------------------------------------------- library
    def _lib(self):
        if self._mt5 is not None:
            return self._mt5
        if self._injected is not None:
            self._mt5 = self._injected
            return self._mt5
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise MT5Unavailable(
                "the MetaTrader5 Python package is not importable here — "
                "live MT5 feed requires a Windows host with the package "
                "installed and an MT5 terminal logged in and active "
                f"(import error: {_safe_text(exc)})") from exc
        self._mt5 = mt5
        return mt5

    def available(self) -> bool:
        """True iff the library imports AND the terminal is
        connected — and this feed was not shut down / refused
        at connect (feed9a audit: a torn-down terminal still
        claiming connected read available)."""
        if self._is_dead():
            return False
        try:
            mt5 = self._lib()
            info = mt5.terminal_info()
            return info is not None and _connected(info) \
                and not self._is_dead()
        except Exception:
            return False

    def _is_shutdown(self) -> bool:
        return bool(getattr(self, "_shutdown", False))

    def _is_dead(self) -> bool:
        """Shut down or connect-refused: no claimed-live seam
        may serve until a proven connect clears it."""
        return self._is_shutdown() or bool(
            getattr(self, "_connect_failed", False))

    def _feed_symbol(self) -> str | None:
        """The configured symbol as a plain str, or None when
        it may not serve as this feed's series (feed6r audit):
        a cfg.symbol mutated to a non-explicit foreign symbol
        (or symbol_explicit mutated to the truthy string
        "false") became the gold feed on every live path
        without connect ever re-checking it.  Only an exact
        True explicit override may name a non-gold series."""
        symbol = _plain_str(_cfg_attr(self.cfg, "symbol"))
        if not symbol or symbol != symbol.strip() \
                or _junk_symbol_text(symbol):
            return None
        if _cfg_attr(self.cfg, "symbol_explicit", False) \
                is not True and not _gold_symbol_name(symbol):
            return None
        return symbol

    def _offset_seconds(self) -> float | None:
        """Validated UTC offset, or None (feed6r audit): a
        mutated NaN/huge offset crashed tick()/bars() raw in
        timedelta arithmetic.  Broker offsets live in
        [-12h, +14h]; anything else is unproven stamps."""
        offset = _fin(getattr(self, "_utc_offset_seconds", 0.0))
        if offset is None or not -12 * 3600 <= offset <= 14 * 3600:
            return None
        # Half-hour grid (feed7a audit): a mutated +15min
        # offset stamped live ticks a quarter-hour off while
        # every other gate read healthy.
        if abs(offset - round(offset / 1800.0) * 1800.0) > 1.0:
            return None
        return offset

    def _note_tick_mid(self, mid: float, stamp: float) -> None:
        """Scale-reference update with jump confirmation
        (feed6r audit): a print beyond the tick-jump band
        from the reference does not move it until a cluster
        of distinct-stamp prints at the new level confirms."""
        current = _fin(getattr(self, "_last_tick_mid", None))
        if current is None or current <= 0 or abs(
                mid - current) <= _MAX_TICK_JUMP_FRACTION * current:
            self._last_tick_mid = mid
            self._mid_jump_anchor = None
            self._mid_jump_stamps = set()
            return
        anchor = getattr(self, "_mid_jump_anchor", None)
        stamps = getattr(self, "_mid_jump_stamps", None)
        if anchor is None or stamps is None or abs(
                mid - anchor) > _MAX_TICK_JUMP_FRACTION * anchor:
            anchor = mid
            stamps = set()
        stamps.add(stamp)
        if len(stamps) >= _JUMP_CONFIRM_PRINTS:
            self._last_tick_mid = mid
            self._mid_jump_anchor = None
            self._mid_jump_stamps = set()
        else:
            self._mid_jump_anchor = anchor
            self._mid_jump_stamps = stamps

    # ------------------------------------------------------------ connect
    def connect(self, progress=None,
                budget_seconds=None) -> tuple[bool, str]:
        """initialize -> login -> symbol_select, old-bot retry pattern.

        With no credentials it attaches to the terminal as-is (the
        normal case).  Calibrates the server->UTC offset from a fresh
        tick so bars are stamped in UTC.

        Broker symbol names differ (Exness calls gold ``XAUUSDm``,
        not ``XAUUSD``).  For a non-explicit config, resolution tries
        the learned per-server mapping, then broker-profile
        candidates (Exness -> ``XAUUSDm``), then the requested
        symbol, then generic suffix variants, then ranked
        ``symbols_get()`` discovery — each candidate verified
        (symbol_select + symbol_info claim/spec + tick sanity).
        An explicit symbol (--symbol / GS_SYMBOL) is never
        second-guessed: if it fails, connect fails with a clear
        error.

        ``progress(stage, detail)`` is called at stages
        initialize (attempt k/n), terminal_info, symbol_resolve,
        identity_verify, calibrate, retry_wait, done and failed;
        a raising callback never breaks connect.
        ``budget_seconds`` bounds the TOTAL time across attempts
        (default 150s): retries stop and backoff sleeps are capped
        when it is exhausted.  A native call already in flight
        cannot be interrupted, so an overshooting attempt still
        finishes — it just never retries.
        """
        if budget_seconds is None:
            budget = _CONNECT_BUDGET_DEFAULT_S
        else:
            budget = _fin(budget_seconds)
            if budget is None or not 0.0 < budget \
                    <= _CONNECT_BUDGET_MAX_S:
                msg = ("MT5 connect failed at stage budget: "
                       f"budget_seconds={_safe_repr(budget_seconds)} "
                       "invalid — must be a finite number in "
                       f"(0, {_CONNECT_BUDGET_MAX_S:g}] seconds "
                       f"(default {_CONNECT_BUDGET_DEFAULT_S:g})")
                self.connected = False
                self._connect_failed = True
                _emit_progress(progress, "failed", msg)
                return False, msg
        started = time.monotonic()
        deadline = started + budget
        try:
            mt5 = self._lib()
        except Exception as exc:
            _emit_progress(
                progress, "failed",
                f"stage initialize: {_safe_text(exc)}")
            raise
        last_err = ""
        stage = "initialize"
        # Pin the terminal: cfg wins, else MT5_TERMINAL_PATH env,
        # else bare initialize() (can attach to the wrong install).
        _tp = _cfg_attr(self.cfg, "terminal_path")
        terminal_path = (_tp.strip() if isinstance(_tp, str)
                         and _tp.strip() else None) \
            or (os.environ.get("MT5_TERMINAL_PATH") or "").strip() \
            or None
        # Terminal discovery BEFORE the first blocking native
        # call, stage-named with candidates: a pinned path
        # that does not exist fast-fails here instead of
        # hanging inside initialize(); an unset path names
        # the installed candidates a bare initialize() may
        # attach to.
        _candidates = _terminal_candidates()
        _cand_text = ("; ".join(_candidates[:8])
                      if _candidates else "none found")
        _emit_progress(
            progress, "terminal_discover",
            f"terminal_path={terminal_path or 'unset'}; "
            f"candidates: {_cand_text}")
        if terminal_path and not os.path.isfile(terminal_path):
            msg = (f"MT5 connect failed at stage "
                   f"terminal_discover: terminal_path "
                   f"{terminal_path!r} does not exist; "
                   f"installed candidates: {_cand_text}")
            self.connected = False
            self._connect_failed = True
            _emit_progress(progress, "failed", msg)
            return False, msg
        # Re-validated at use: a mutated login="abc" ValueError'd
        # in int() outside the retry try; junk login = attach to
        # the terminal's account (env-login shape), named.
        _cfg_login = _cfg_attr(self.cfg, "login")
        _login = _exact_int(_cfg_login)
        if _login is not None and not 0 < _login <= 999_999_999_999:
            _login = None
        if _cfg_login is not None and _login is None:
            _log.warning("MT5 cfg login=%s invalid — attaching "
                         "to the terminal's account",
                         _safe_repr(_cfg_login))
        _cfg_password = _plain_str(
            _cfg_attr(self.cfg, "password"))
        # Identity snapshot (feed9a audit): a broker callback
        # flipping cfg login/server/explicit mid-connect
        # rewrote the identity being proven to match itself.
        _snap_symbol = _plain_str(_cfg_attr(self.cfg, "symbol"))
        _snap_explicit = _cfg_attr(
            self.cfg, "symbol_explicit") is True
        _snap_login = _exact_int(_cfg_attr(self.cfg, "login"))
        _snap_server = _plain_str(_cfg_attr(self.cfg, "server"))
        _server_plain = _plain_str(_cfg_attr(self.cfg, "server"))
        _server = _server_plain.strip() \
            if _server_plain and _server_plain.strip() else None
        # Re-validated at use: a mutated attempts=0/NaN made
        # connect try zero times / raise, never connect.
        attempts = _exact_int(
            _cfg_attr(self.cfg, "max_connect_attempts"))
        if attempts is None or not 1 <= attempts <= 20:
            attempts = 5
        # After a resolved-symbol attempt fails later (identity),
        # the retry must expect the RESOLVED symbol, not re-refuse
        # it as a cfg flip against the original request.
        expected_symbol = _snap_symbol
        made = 0
        budget_exhausted = False
        _fatal_connect = False
        _ipc_failures = 0
        # Attach-first / auth-fallback (live 2026-12-22: creds
        # off, terminal already logged in, engine FAILED on
        # -6 instead of attaching).  With configured creds:
        # first probe attach — if the terminal is already on
        # the configured login+server, no credential login is
        # needed at all.  If the probe doesn't match, log in
        # with creds; if THAT is rejected (-6), fall back to
        # attach and warn plainly if the terminal account
        # differs.  Only fail when attach also fails, with
        # both diagnoses named.
        _mode = "attach_probe" if _login is not None else "attach"
        _auth_err = ""
        _attach_note = ""
        # Multiple terminal instances: bare initialize() may
        # attach the wrong one (portable installs each have
        # their own IPC).  Attach modes walk bare + every
        # installed candidate, matching server/account,
        # before giving up; a pinned terminal_path is the
        # only candidate.
        _attach_paths = [terminal_path] if terminal_path else \
            [None] + list(_candidates)
        _path_idx = 0
        _cur_path = _attach_paths[0]
        # Sacrificial initialize probes (live 2026-12-22:
        # wedged terminal blocked attach initialize 150s,
        # hello total 294s).  Probe every candidate in
        # parallel subprocesses with a short hard kill BEFORE
        # the worker's own initialize can block; only
        # responsive terminals enter the attempt loop, and
        # the probe bound comes out of the same connect
        # budget — no serial 150s burns.  Real library only
        # (injected fakes have no subprocess to sacrifice);
        # GS_MT5_PROBE=on forces, =off disables.
        _probe_mode = str(os.environ.get(
            "GS_MT5_PROBE", "")).strip().lower()
        _probe_on = _probe_mode == "on" or (
            _probe_mode != "off"
            and getattr(mt5, "__name__", None)
            == "MetaTrader5")
        if _probe_on:
            _remaining = deadline - time.monotonic()
            _probe_bound = min(_probe_timeout_s(),
                               max(0.0, _remaining))
            if _probe_bound >= 1.0:
                stage = "initialize_probe"
                _emit_progress(
                    progress, stage,
                    f"probing {len(_attach_paths)} terminal "
                    f"candidate(s) in parallel, hard kill at "
                    f"{_probe_bound:g}s; budget {budget:g}s, "
                    f"{_remaining:.1f}s left")
                _probes = _run_initialize_probes(
                    _attach_paths, _probe_bound)
                _responsive = [p for p in _probes
                               if p["responsive"]]
                for _p in _probes:
                    if not _p["responsive"]:
                        _emit_progress(
                            progress, stage,
                            f"terminal {_p['path'] or 'bare'} "
                            f"unresponsive: {_p['error']}")
                if not _responsive:
                    _names = "; ".join(
                        str(p["path"] or "bare initialize()")
                        for p in _probes) or _cand_text
                    msg = _safe_text(
                        f"MT5 connect failed at stage "
                        f"initialize_probe: terminal "
                        f"unresponsive — initialize blocked "
                        f"past the {_probe_bound:g}s probe "
                        f"bound on every candidate ({_names}) "
                        f"and the probe was killed. The "
                        f"terminal itself is wedged (blank "
                        f"chart / locked history files are "
                        f"the same symptom): restart MT5 — "
                        f"kill terminal64.exe if it will not "
                        f"close — log back in, and check the "
                        f"Journal tab for history/IPC errors. "
                        f"Budget {budget:g}s, "
                        f"{time.monotonic() - started:.1f}s "
                        f"elapsed; the worker never blocked "
                        f"inside initialize.",
                        secrets=(_cfg_password,), limit=1400)
                    self.connected = False
                    self._connect_failed = True
                    _emit_progress(progress, "failed", msg)
                    return False, msg
                # Responsive only, matching account/server
                # first, then initialize-ok, original order
                # otherwise.  Login leg pins the first
                # responsive candidate, never a wedged one.
                def _probe_rank(p):
                    match = (
                        _login is not None
                        and p["login"] == _login
                        and (not _server
                             or p["server"] == _server))
                    return (0 if match else 1,
                            0 if p["ok"] else 1)
                _responsive.sort(key=_probe_rank)
                _attach_paths = [p["path"]
                                 for p in _responsive]
                _path_idx = 0
                _cur_path = _attach_paths[0]
                if not terminal_path:
                    terminal_path = next(
                        (p for p in _attach_paths if p), None)
                _emit_progress(
                    progress, stage,
                    "responsive terminal(s): "
                    + "; ".join(
                        str(p["path"] or "bare initialize()")
                        + (" (initialize ok)" if p["ok"]
                           else f" (answered: {p['error']})")
                        for p in _responsive))
        # Ordinary failures count against max_connect_attempts;
        # mode switches (probe->login->fallback) and terminal
        # path walks are the extra iterations the range allows
        # and `continue` past the counter.  Without the counter
        # the widened range itself became the attempt count
        # (attempts=3 burned 7 initialize calls).
        _failures = 0
        for attempt in range(attempts + 2 + 2 * len(_attach_paths)):
            if attempt and time.monotonic() >= deadline:
                budget_exhausted = True
                break
            made = min(attempt + 1, attempts)
            kwargs: dict = {}
            if _cur_path:
                kwargs["path"] = _cur_path
            if _mode == "login":
                kwargs.update(login=_login,
                              password=_cfg_password,
                              server=_server)
            stage = "initialize"
            _emit_progress(
                progress, stage,
                f"attempt {made}/{attempts}: initialize"
                + (" with login" if _mode == "login"
                   else " (attach to logged-in terminal"
                        + ("; credentials rejected, falling back"
                           if _mode == "attach_fallback" else "")
                        + ")")
                + f"; terminal={_cur_path or 'bare initialize()'}"
                + f"; budget {budget:g}s, "
                f"{max(0.0, deadline - time.monotonic()):.1f}s left")
            try:
                # initialize/terminal_info/symbol_select RAISING
                # (IPC death mid-connect) used to propagate out
                # of connect/reconnect with no retry at all.
                if mt5.initialize(**kwargs) is True:
                    stage = "terminal_info"
                    _emit_progress(
                        progress, stage,
                        f"attempt {made}/{attempts}: "
                        "checking terminal connection")
                    info = mt5.terminal_info()
                    if info is not None and _connected(info):
                        if _mode in ("attach_probe",
                                     "attach_fallback"):
                            try:
                                _acct = mt5.account_info()
                            except Exception:  # noqa: BLE001
                                _acct = None
                            _a_login = _exact_int(
                                _attr(_acct, "login"))
                            _a_server = _plain_str(
                                _attr(_acct, "server"))
                            _a_server = _a_server.strip() \
                                if _a_server and _a_server.strip() \
                                else None
                            if _mode == "attach_probe" and not (
                                    _a_login == _login and (
                                        not _server
                                        or _a_server == _server)):
                                # Wrong instance / another
                                # account: try the next
                                # installed terminal, else
                                # credential login is intended.
                                try:
                                    mt5.shutdown()
                                except Exception:  # noqa: BLE001
                                    pass
                                if _path_idx + 1 < len(
                                        _attach_paths):
                                    _path_idx += 1
                                    _cur_path = _attach_paths[
                                        _path_idx]
                                    _emit_progress(
                                        progress, "terminal_discover",
                                        "attach probe matched "
                                        "another account/server; "
                                        f"trying terminal "
                                        f"{_cur_path}")
                                    continue
                                _mode = "login"
                                _cur_path = terminal_path
                                continue
                            if _mode == "attach_fallback":
                                if (_server and _a_server
                                        and _a_server != _server
                                        and _path_idx + 1 < len(
                                            _attach_paths)):
                                    # Wrong instance: another
                                    # installed terminal may be
                                    # the configured server.
                                    try:
                                        mt5.shutdown()
                                    except Exception:  # noqa: BLE001
                                        pass
                                    _path_idx += 1
                                    _cur_path = _attach_paths[
                                        _path_idx]
                                    _emit_progress(
                                        progress, "terminal_discover",
                                        "attach fallback on "
                                        f"{_a_server}, configured "
                                        f"{_server}; trying "
                                        f"terminal {_cur_path}")
                                    continue
                                if _acct is None or not (
                                        _a_login and 0 < _a_login
                                        <= 999_999_999_999):
                                    if _path_idx + 1 < len(
                                            _attach_paths):
                                        try:
                                            mt5.shutdown()
                                        except Exception:  # noqa: BLE001
                                            pass
                                        _path_idx += 1
                                        _cur_path = _attach_paths[
                                            _path_idx]
                                        continue
                                    last_err = (
                                        f"{_auth_err} | attach "
                                        "fallback also failed: "
                                        "terminal has no logged-in "
                                        "account (account_info "
                                        "absent/invalid)")
                                    _fatal_connect = True
                                    break
                                _diffs = []
                                if _a_login != _login:
                                    _diffs.append(
                                        f"login {_a_login} "
                                        f"(configured {_login})")
                                if _server and _a_server != _server:
                                    _diffs.append(
                                        f"server "
                                        f"{_safe_repr(_a_server)} "
                                        f"(configured "
                                        f"{_safe_repr(_server)})")
                                _attach_note = (
                                    "configured credentials "
                                    "rejected; attached to the "
                                    "terminal's logged-in account"
                                    + (" — WARNING differs: "
                                       + ", ".join(_diffs)
                                       if _diffs else
                                       f" login {_a_login}"))
                                _emit_progress(
                                    progress, "attach_fallback",
                                    _attach_note)
                            elif _mode == "attach_probe":
                                _attach_note = (
                                    "attached to terminal already "
                                    f"logged in as {_a_login}"
                                    + (f" on {_a_server}"
                                       if _a_server else "")
                                    + "; credential login skipped")
                        stage = "symbol_resolve"
                        _emit_progress(
                            progress, stage,
                            f"attempt {made}/{attempts}: resolving "
                            f"symbol {_safe_text(expected_symbol)}")
                        ok, msg = self._select_symbol(
                            mt5, expected_symbol=expected_symbol,
                            progress=progress, deadline=deadline,
                            server_hint=_attr(info, "server"))
                        if ok:
                            expected_symbol = _plain_str(
                                _cfg_attr(self.cfg, "symbol")) \
                                or expected_symbol
                            stage = "identity_verify"
                            _emit_progress(
                                progress, stage,
                                f"attempt {made}/{attempts}: "
                                "verifying account/server identity")
                            ident_err = self._verify_identity(mt5)
                            if _mode == "attach_fallback" and (
                                    "identity mismatch"
                                    in ident_err):
                                # Creds rejected; terminal
                                # account is the session, warned
                                # plainly in _attach_note.
                                ident_err = ""
                            if not ident_err and (
                                    (_cfg_attr(self.cfg,
                                               "symbol_explicit")
                                     is True) != _snap_explicit
                                    or _exact_int(_cfg_attr(
                                        self.cfg, "login"))
                                    != _snap_login
                                    or _plain_str(_cfg_attr(
                                        self.cfg, "server"))
                                    != _snap_server):
                                ident_err = (
                                    "cfg identity changed "
                                    "during connect")
                            if ident_err:
                                last_err = ident_err
                            else:
                                stage = "calibrate"
                                _emit_progress(
                                    progress, stage,
                                    f"attempt {made}/{attempts}: "
                                    "calibrating UTC offset")
                                self.connected = True
                                self._shutdown = False
                                self._connect_failed = False
                                self._calibrate_utc_offset()
                                done_msg = _safe_text(
                                    msg + (f" ({_attach_note})"
                                           if _attach_note else ""),
                                    secrets=(_cfg_password,))
                                _emit_progress(
                                    progress, "done", done_msg)
                                return True, done_msg
                        else:
                            last_err = msg
                    else:
                        last_err = ("terminal not connected to a "
                                    "broker server")
                else:
                    try:
                        _err = mt5.last_error()
                        last_err = (f"initialize failed: "
                                    f"{_safe_text(_err, secrets=(_cfg_password,))}")
                    except Exception:  # noqa: BLE001
                        _err = None
                        last_err = "initialize failed"
                    # Classify config/terminal failures at the
                    # root (live 2026-12-22: -6 Terminal
                    # Authorization failed burned all 5
                    # attempts, then the restart loop repeated
                    # it verbatim; creds were simply off).
                    # Auth is never fixed by retrying the same
                    # credentials; No IPC means no terminal is
                    # answering at that path.
                    _code = _err[0] if isinstance(
                        _err, (tuple, list)) and _err else None
                    _msg_l = str(_err).lower()
                    _next_mode = None
                    if _code == -6 or "authorization failed" \
                            in _msg_l:
                        last_err += (
                            " — authorization failed: the "
                            "configured login/password/server "
                            "were rejected (credentials off or "
                            "wrong for this terminal account). "
                            "Not retrying the same credentials.")
                        if _mode == "login":
                            _auth_err = last_err
                            _next_mode = "attach_fallback"
                        elif _mode == "attach_probe":
                            _next_mode = "login"
                        elif _mode == "attach_fallback":
                            last_err = (
                                f"{_auth_err} | attach fallback "
                                f"also failed: {last_err} — "
                                "terminal session not attachable; "
                                "fix credentials or log the "
                                "terminal in")
                            _fatal_connect = True
                        else:
                            _fatal_connect = True
                    elif _code == -10004 or "no ipc" in _msg_l:
                        _ipc_failures += 1
                        last_err += (
                            " — No IPC: no MT5 terminal is "
                            "answering (terminal not running, "
                            f"or wrong terminal_path="
                            f"{_cur_path or terminal_path or 'unset'}; "
                            f"installed candidates: "
                            f"{_cand_text}). Start the "
                            "terminal or set terminal_path "
                            "to its terminal64.exe.")
                        if _mode == "attach_probe":
                            _next_mode = "login"
                        elif _mode == "attach_fallback":
                            last_err = (
                                f"{_auth_err} | attach fallback "
                                f"also failed: {last_err}")
                            _fatal_connect = True
                        elif _ipc_failures >= 2:
                            _fatal_connect = True
                    elif _mode == "attach_probe":
                        _next_mode = "login"
                    elif _mode == "attach_fallback":
                        last_err = (
                            f"{_auth_err} | attach fallback "
                            f"also failed: {last_err}")
                        _fatal_connect = True
                    if _mode == "attach_fallback" \
                            and _fatal_connect \
                            and _path_idx + 1 < len(_attach_paths):
                        try:
                            mt5.shutdown()
                        except Exception:  # noqa: BLE001
                            pass
                        _fatal_connect = False
                        _path_idx += 1
                        _cur_path = _attach_paths[_path_idx]
                        _emit_progress(
                            progress, "terminal_discover",
                            f"attach fallback failed; trying "
                            f"terminal {_cur_path}")
                        continue
                    if _next_mode:
                        try:
                            mt5.shutdown()
                        except Exception:  # noqa: BLE001
                            pass
                        if _mode == "attach_probe" and \
                                _path_idx + 1 < len(_attach_paths):
                            _path_idx += 1
                            _cur_path = _attach_paths[_path_idx]
                            _emit_progress(
                                progress, "terminal_discover",
                                f"attach probe failed; trying "
                                f"terminal {_cur_path}")
                            continue
                        _mode = _next_mode
                        if _mode == "attach_fallback":
                            _path_idx = 0
                            _cur_path = _attach_paths[0]
                        elif _mode == "login":
                            _cur_path = terminal_path
                        _emit_progress(
                            progress, "initialize",
                            f"switching to {_mode}: "
                            f"{_safe_text(last_err, secrets=(_cfg_password,))}")
                        continue
            except Exception as exc:  # noqa: BLE001 - retry, named
                # Broker error text is untrusted (feed9a):
                # it echoed the configured password/token
                # into the connect message and the log.
                last_err = ("connect attempt raised: "
                            + _safe_text(
                                exc, secrets=(_cfg_password,)))
                if _mode == "attach_probe":
                    _mode = "login"
                    try:
                        mt5.shutdown()
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                if _mode == "attach_fallback":
                    last_err = (f"{_auth_err} | attach fallback "
                                f"also failed: {last_err}")
                    _fatal_connect = True
            if _fatal_connect:
                break
            _failures += 1
            try:
                mt5.shutdown()
            except Exception:  # noqa: BLE001 - retry proceeds
                _log.debug("MT5 shutdown between attempts failed",
                           exc_info=True)
            if _failures >= attempts:
                break
            if _failures < attempts:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    budget_exhausted = True
                    break
                # capped: attempts=20 slept ~6 days; also capped
                # to the remaining budget so the wait itself can
                # never push connect past its bound.
                wait = min(2 ** (_failures - 1), 30, remaining)
                stage = "retry_wait"
                _emit_progress(
                    progress, stage,
                    f"attempt {made}/{attempts} failed: "
                    f"{_safe_text(last_err, secrets=(_cfg_password,))}"
                    f"; waiting {wait:.1f}s "
                    f"({remaining:.1f}s of {budget:g}s budget left)")
                if wait > 0:
                    time.sleep(wait)
        self.connected = False
        self._connect_failed = True
        elapsed = time.monotonic() - started
        if time.monotonic() >= deadline:
            budget_exhausted = True
        # Diagnostics are more native calls: never spend them
        # past the budget that just ran out.
        diag = ("diagnostics skipped (budget exhausted)"
                if budget_exhausted else self._diagnose(mt5))
        attempts_text = (f"{made} attempts" if made == attempts
                         else f"{made} of {attempts} attempts")
        budget_text = (f"budget {budget:g}s exhausted "
                       f"({elapsed:.1f}s elapsed)"
                       if budget_exhausted else
                       f"budget {budget:g}s, {elapsed:.1f}s elapsed")
        final = _safe_text(
            f"MT5 connect failed after {attempts_text} "
            f"at stage {stage} ({budget_text}): "
            f"{last_err} | {diag}",
            secrets=(_cfg_password,), limit=1400)
        _emit_progress(progress, "failed", final)
        return False, final

    def _verify_identity(self, mt5) -> str:
        """Measured account/server vs configured identity.

        A configured server alone was silently ignored (only
        sent with login) and then recorded as cache/offset
        provenance for a terminal actually on another broker.
        Returns "" when identity matches / is unconfigured.
        No readable account is unproven login, never a
        connected claim (feed9a audit)."""
        _snap_login = _exact_int(_cfg_attr(self.cfg, "login"))
        _snap_server = _plain_str(_cfg_attr(self.cfg, "server"))
        try:
            acct = mt5.account_info()
        except Exception:  # noqa: BLE001 - identity unknown
            acct = None
        try:
            term = mt5.terminal_info()
        except Exception:  # noqa: BLE001
            term = None
        if _exact_int(_cfg_attr(self.cfg, "login")) \
                != _snap_login or _plain_str(
                _cfg_attr(self.cfg, "server")) != _snap_server:
            return "cfg identity changed during connect"
        _twin = _respelled_account_attr(acct)
        if _twin is not None:
            return ("account_info respelled duplicate field "
                    f"{_safe_repr(_twin)} — ambiguous identity")
        if _respelled_attr(term, {"server", "connected"}) \
                is not None:
            return ("terminal_info respelled duplicate field "
                    "— ambiguous identity")
        login = _exact_int(_attr(acct, "login"))
        _acct_server = _plain_str(_attr(acct, "server"))
        _term_server = _plain_str(_attr(term, "server"))
        _acct_server = _acct_server.strip() \
            if _acct_server and _acct_server.strip() else None
        _term_server = _term_server.strip() \
            if _term_server and _term_server.strip() else None
        # Account-vs-terminal divergence (feed10a audit):
        # whichever claim matched cfg minted the identity
        # while the other named another broker.
        if _acct_server and _term_server \
                and _acct_server != _term_server:
            return ("account/terminal server divergence: "
                    f"{_safe_repr(_acct_server)} vs "
                    f"{_safe_repr(_term_server)}")
        server = _acct_server or _term_server
        self._measured_login = login if login and 0 < login \
            <= 999_999_999_999 else None
        self._measured_server = server
        if acct is None or self._measured_login is None:
            return ("account_info absent/invalid — login "
                    "unproven, not connected")
        _cfg_login = _snap_login
        if _cfg_login is not None and 0 < _cfg_login \
                <= 999_999_999_999 \
                and self._measured_login != _cfg_login:
            return (f"account identity mismatch: configured "
                    f"login {_cfg_login}, terminal on "
                    f"{self._measured_login}")
        _cfg_server = _snap_server
        if _cfg_server and server != _cfg_server:
            return (f"server identity mismatch: configured "
                    f"{_safe_repr(_cfg_server)}, terminal on "
                    f"{_safe_repr(server)}")
        return ""

    def _diagnose(self, mt5) -> str:
        """Which terminal / account did we actually attach to?

        Backtest lesson 2026-10-16: bare initialize() can attach to
        a different terminal than the one on screen, and a bare
        "connect failed" hides it.  Best-effort, never raises —
        every field is guarded because diagnostics must never be
        the thing that breaks the connect.
        """
        try:
            ti = mt5.terminal_info()
            term = ("terminal connected="
                    f"{_safe_repr(_attr(ti, 'connected'))}, "
                    f"server={_safe_repr(_attr(ti, 'server'))}, "
                    f"path={_safe_repr(_attr(ti, 'path'))}, "
                    f"data_path={_safe_repr(_attr(ti, 'data_path'))}, "
                    f"build={_safe_repr(_attr(ti, 'build'))}") \
                if ti is not None else "terminal_info=None"
        except Exception as exc:  # noqa: BLE001 - diagnostics
            term = f"terminal_info failed: {_safe_text(exc)}"
        try:
            ai = mt5.account_info()
            acct = (f"account login={_safe_repr(_attr(ai, 'login'))}, "
                    f"server={_safe_repr(_attr(ai, 'server'))}, "
                    f"name={_safe_repr(_attr(ai, 'name'))}") \
                if ai is not None else "account_info=None (not logged in)"
        except Exception as exc:  # noqa: BLE001 - diagnostics
            acct = f"account_info failed: {_safe_text(exc)}"
        _diag_symbol = _plain_str(_cfg_attr(self.cfg, "symbol")) \
            or "?"
        if _cfg_attr(self.cfg, "symbol_explicit") is not True:
            # Pre-connect diagnostics must name the resolved
            # candidate (Exness XAUUSDm), not the requested
            # XAUUSD the broker does not list.
            _diag_server = self._connect_server(mt5)
            _learned = self._learned_symbol(
                _diag_server, _diag_symbol)
            if _learned:
                _diag_symbol = _learned
            elif _diag_server:
                for _frag, _profile in _BROKER_PROFILES:
                    if _frag in _diag_server.casefold() \
                            and _profile:
                        _diag_symbol = _profile[0]
                        break
        try:
            si = mt5.symbol_info(_diag_symbol)
            sym = (f"symbol {_safe_text(_diag_symbol)} visible="
                   f"{_safe_repr(_attr(si, 'visible'))}, "
                   f"select={_safe_repr(_attr(si, 'select'))}") \
                if si is not None else \
                f"symbol_info({_safe_text(_diag_symbol)})=None"
        except Exception as exc:  # noqa: BLE001 - diagnostics
            sym = f"symbol_info failed: {_safe_text(exc)}"
        try:
            err = _safe_text(mt5.last_error())
        except Exception:  # noqa: BLE001 - diagnostics
            err = "last_error() failed"
        return _safe_text(
            f"diagnostics: {term} | {acct} | {sym} | "
            f"last_error={err}", limit=600)

    # ------------------------------------------------- symbol resolution
    def _connect_server(self, mt5, server_hint=None) -> str | None:
        """Server name for profile/learned lookup: configured
        server, else the terminal's, else the account's.
        Junk/whitespace dress is no server (never a map key)."""
        for raw in (_cfg_attr(self.cfg, "server"), server_hint):
            plain = _plain_str(raw)
            if plain and plain.strip() \
                    and not _junk_symbol_text(plain.strip()):
                return plain.strip()
        try:
            acct = mt5.account_info()
        except Exception:  # noqa: BLE001 - server unknown
            return None
        plain = _plain_str(_attr(acct, "server"))
        if plain and plain.strip() \
                and not _junk_symbol_text(plain.strip()):
            return plain.strip()
        return None

    def _symbol_map_path(self):
        cache_dir = _plain_str(
            _cfg_attr(self.cfg, "warmup_cache_dir"))
        if not cache_dir or not self._cache_dir_usable(cache_dir):
            return None
        return os.path.join(cache_dir, "mt5_symbol_map.json")

    def _load_symbol_map(self) -> dict:
        """Learned {server: {requested: chosen}} map, or {}.

        Corrupt-safe: missing / symlinked / oversized / malformed
        / duplicate-key / junk-valued files are simply no memory
        — resolution falls through to profile/discovery and the
        next verified success rewrites the file clean."""
        path = self._symbol_map_path()
        if path is None or not _regular_file(path):
            return {}
        try:
            if os.path.getsize(path) > _MAX_STATE_JSON_BYTES:
                return {}
            with open(path, "r", encoding="utf-8-sig") as f:
                raw = _strict_json_load(f)
        except Exception:  # noqa: BLE001 - corrupt = no memory
            return {}
        if not isinstance(raw, dict):
            return {}
        servers = raw.get("servers")
        if not isinstance(servers, dict) or len(servers) > 1000:
            return {}
        out: dict = {}
        for server, mapping in servers.items():
            server = _plain_str(server)
            if not server or not server.strip() \
                    or _junk_symbol_text(server.strip()) \
                    or not isinstance(mapping, dict) \
                    or len(mapping) > 100:
                continue
            clean = {}
            for requested, chosen in mapping.items():
                requested = _plain_str(requested)
                chosen = _plain_str(chosen)
                if requested and chosen \
                        and not _junk_symbol_text(requested) \
                        and _gold_symbol_name(chosen):
                    clean[requested] = chosen
            if clean:
                out[server.strip()] = clean
        return out

    def _learned_symbol(self, server, requested) -> str | None:
        if not server:
            return None
        mapping = self._load_symbol_map().get(server) or {}
        # Exact request first, then the gold base (a mapping
        # learned for XAUUSD serves XAUUSD.pro / foreign asks).
        return mapping.get(requested) or mapping.get("XAUUSD")

    def _persist_learned_symbol(self, server, requested,
                                chosen) -> None:
        """Record a verified mapping per server, atomically.
        Best-effort: persistence must never break connect."""
        if not server or not _gold_symbol_name(chosen):
            return
        path = self._symbol_map_path()
        if path is None:
            return
        try:
            import json
            import tempfile
            symbol_map = self._load_symbol_map()
            symbol_map.setdefault(server, {})[requested] = chosen
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=os.path.dirname(path),
                prefix=os.path.basename(path) + ".",
                suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"version": 1,
                               "servers": symbol_map},
                              f, sort_keys=True)
                    f.flush()
                    os.fsync(f.fileno())
                replace_with_retry(tmp, path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except Exception:  # noqa: BLE001 — best-effort
            _log.debug("mt5 symbol map persist failed",
                       exc_info=True)

    @staticmethod
    def _symbol_spec_error(info, symbol: str) -> str:
        """point/digits/trade_mode sanity when present; absent
        fields abstain (the existing claim's rule).  Ranges only
        — brokers disagree on point-vs-digits pairing, so no
        cross-field equation is enforced."""
        point = _attr(info, "point")
        if point is not None:
            point_f = _fin(point)
            if point_f is None or not 0.0 < point_f <= 10.0:
                return (f"symbol_info({_safe_text(symbol)}) "
                        f"point={_safe_repr(point)} — not sane")
        digits = _attr(info, "digits")
        if digits is not None:
            digits_i = _exact_int(digits)
            if digits_i is None or not 0 <= digits_i <= 8:
                return (f"symbol_info({_safe_text(symbol)}) "
                        f"digits={_safe_repr(digits)} — not sane")
        trade_mode = _attr(info, "trade_mode")
        if trade_mode is not None:
            mode = _exact_int(trade_mode)
            if mode is None or not 0 <= mode <= SYMBOL_TRADE_MODE_FULL:
                return (f"symbol_info({_safe_text(symbol)}) "
                        f"trade_mode={_safe_repr(trade_mode)} "
                        "— not sane")
        return ""

    @staticmethod
    def _symbol_tick_error(mt5, symbol: str) -> str:
        """Tick sanity for a resolution candidate.  An absent /
        unreadable tick abstains (weekend, unsubscribed yet —
        calibration already judges staleness); a present tick
        must be a sane, non-degenerate quote for THIS symbol."""
        try:
            tick = mt5.symbol_info_tick(symbol)
        except Exception:  # noqa: BLE001 - tick abstains
            return ""
        if tick is None:
            return ""
        if _respelled_attr(tick, {
                "bid", "ask", "time", "time_msc", "volume",
                "volume_real", "symbol", "last", "flags",
                "mid", "spread", "type"}):
            return (f"symbol_info_tick({_safe_text(symbol)}) "
                    "respelled duplicate field — ambiguous tick")
        tick_symbol = _attr(tick, "symbol")
        if tick_symbol is not None \
                and _plain_str(tick_symbol) != symbol:
            return (f"symbol_info_tick({_safe_text(symbol)}) "
                    f"foreign identity: {_safe_repr(tick_symbol)}")
        bid = _fin(_attr(tick, "bid"))
        ask = _fin(_attr(tick, "ask"))
        if bid is None and ask is None:
            return ""  # no quote fields at all: abstain
        if bid is None or ask is None or bid < _MIN_PRICE \
                or ask <= bid or ask > _MAX_PRICE \
                or _spread_degenerate(bid, ask):
            return (f"symbol_info_tick({_safe_text(symbol)}) "
                    f"bid={_safe_repr(_attr(tick, 'bid'))} "
                    f"ask={_safe_repr(_attr(tick, 'ask'))} "
                    "— not a sane quote")
        return ""

    def _candidate_error(self, mt5, candidate: str) -> str:
        """Verify one resolution candidate: symbol_select +
        symbol_info claim/spec + tick sanity.  Returns "" when
        verified, else the named reason it was refused.  Unlike
        the requested symbol (whose absent symbol_info abstains,
        preserving connect semantics), a candidate the terminal
        cannot describe at all is not verified."""
        try:
            selected = mt5.symbol_select(candidate, True) is True
        except Exception as exc:  # noqa: BLE001 - named refusal
            return (f"symbol_select({_safe_text(candidate)}) "
                    f"raised: {_safe_text(exc)}")
        if not selected:
            return f"symbol_select({_safe_text(candidate)}) failed"
        claim, info = self._symbol_info_claim_info(mt5, candidate)
        if claim:
            return claim
        if info is None:
            return (f"symbol_info({_safe_text(candidate)})=None "
                    "— candidate not verified")
        spec = self._symbol_spec_error(info, candidate)
        if spec:
            return spec
        return self._symbol_tick_error(mt5, candidate)

    def _adopt_symbol(self, requested: str, chosen: str,
                      source: str, server,
                      requested_failed: bool = False
                      ) -> tuple[bool, str]:
        """Switch cfg to a verified chosen symbol, persist the
        learned mapping, and name requested -> chosen + source."""
        if _plain_str(_cfg_attr(self.cfg, "symbol")) != requested:
            return False, "cfg symbol changed during connect"
        try:
            self.cfg.symbol = chosen
        except Exception as exc:  # noqa: BLE001 - cfg refuses
            return False, ("cfg symbol assignment raised: "
                           + _safe_text(exc))
        self._persist_learned_symbol(server, requested, chosen)
        if chosen == requested:
            return True, (f"MT5 connected (symbol {requested} -> "
                          f"{chosen} via {source})")
        # "not found" only when the requested name was actually
        # tried and refused — a profile/learned candidate that
        # led (Exness XAUUSDm) never proved XAUUSD absent.
        not_found = (f"{requested} not found, "
                     if requested_failed else "")
        return True, (f"MT5 connected (symbol {requested} -> "
                      f"{chosen} via {source}; {not_found}"
                      f"using {chosen})")

    def _select_symbol(self, mt5, expected_symbol=None,
                       progress=None, deadline=None,
                       server_hint=None) -> tuple[bool, str]:
        """Select the configured symbol, resolving the broker's
        gold symbol for non-explicit config (see connect()).

        Returns (ok, message).  On resolution success the message
        names requested -> chosen and the source (learned /
        broker-profile / discovery), ``cfg.symbol`` is updated so
        every later call uses the chosen symbol, and the mapping
        is persisted per server for the next connect.
        """
        requested = _plain_str(_cfg_attr(self.cfg, "symbol"))
        if expected_symbol is not None \
                and requested != expected_symbol:
            return False, ("cfg symbol changed during connect "
                           f"({_safe_repr(expected_symbol)} -> "
                           f"{_safe_repr(requested)})")
        # Explicit snapshot (feed7a audit): a flipping
        # symbol_explicit read non-explicit for the foreign
        # check then explicit (or the reverse) mid-select.
        explicit = _cfg_attr(self.cfg, "symbol_explicit") is True
        if not requested or not requested.strip() \
                or _junk_symbol_text(requested):
            return False, f"invalid symbol {_safe_repr(requested)}"
        if explicit:
            # Explicit config wins untouched: no learned, no
            # profile, no generic, no discovery, no persist.
            try:
                selected = mt5.symbol_select(requested, True) is True
            except Exception as exc:  # noqa: BLE001 - named refusal
                return False, (
                    f"symbol_select({_safe_text(requested)}) "
                    f"raised: {_safe_text(exc)}")
            if selected:
                claim = self._symbol_info_claim(mt5, requested)
                if claim:
                    return False, claim
                return True, "MT5 connected"
            return False, (
                f"symbol_select({requested}) failed — explicit symbol, "
                "auto-detect disabled; pass a valid broker symbol with "
                "--symbol (or omit --symbol / GS_SYMBOL to auto-detect "
                "the broker's gold symbol)")

        server = self._connect_server(mt5, server_hint)
        # Candidate order: learned (this server's proven mapping)
        # first, then broker-profile, then the requested symbol
        # itself, then generic suffix variants, then discovery.
        # A non-explicit foreign symbol (EURUSD) is never tried
        # as the gold feed (data5b audit).
        candidates: list[tuple[str, str]] = []
        learned = self._learned_symbol(server, requested)
        if learned:
            candidates.append((learned, "learned"))
        if server:
            folded = server.casefold()
            for fragment, profile in _BROKER_PROFILES:
                if fragment in folded:
                    candidates.extend(
                        (name, "broker-profile")
                        for name in profile)
                    break
        if _gold_symbol_name(requested):
            candidates.append((requested, "requested"))
        candidates.extend(
            ("XAUUSD" + suffix, "broker-profile")
            for suffix in _GENERIC_GOLD_SUFFIXES)
        seen: set = set()
        ordered: list[tuple[str, str]] = []
        for name, source in candidates:
            if name not in seen:
                seen.add(name)
                ordered.append((name, source))

        tried: set = set()
        reasons: list[str] = []
        requested_failed = False
        for index, (candidate, source) in enumerate(ordered):
            # Budget bounds fallback work: the first candidate
            # always runs (initialize may have overshot), later
            # probes stop when the budget is gone.
            if index and deadline is not None \
                    and time.monotonic() >= deadline:
                return False, (
                    "symbol resolution stopped at stage "
                    "symbol_resolve: connect budget exhausted "
                    f"before trying {candidate} "
                    f"(tried: {', '.join(sorted(tried))})")
            tried.add(candidate)
            _emit_progress(
                progress, "symbol_resolve",
                f"trying {candidate} via {source} "
                f"(requested {requested}"
                + (f", server {server}" if server else "")
                + ")")
            if candidate == requested:
                # The requested name itself (whether it leads as
                # learned/profile or in its own slot) keeps the
                # original connect semantics: select + claim,
                # absent symbol_info abstains, no tick/spec gate
                # the plain path never had.
                try:
                    selected = mt5.symbol_select(
                        requested, True) is True
                except Exception as exc:  # noqa: BLE001
                    return False, (
                        f"symbol_select({_safe_text(requested)}) "
                        f"raised: {_safe_text(exc)}")
                if selected:
                    claim = self._symbol_info_claim(mt5, requested)
                    if claim:
                        return False, claim
                    if source != "requested":
                        return self._adopt_symbol(
                            requested, candidate, source, server)
                    if index:
                        # Profile/learned candidates failed and
                        # the requested name is this server's
                        # truth: learn it so they stop leading.
                        self._persist_learned_symbol(
                            server, requested, requested)
                    return True, "MT5 connected"
                requested_failed = True
                reasons.append(
                    f"symbol_select({requested}) failed")
                continue
            error = self._candidate_error(mt5, candidate)
            if not error:
                return self._adopt_symbol(
                    requested, candidate, source, server,
                    requested_failed=requested_failed)
            _emit_progress(
                progress, "symbol_resolve",
                f"{candidate} via {source} refused: {error}")
            reasons.append(error)

        # Fallback: ranked symbols_get() discovery.
        if deadline is not None \
                and time.monotonic() >= deadline:
            return False, (
                "symbol resolution stopped at stage "
                "symbol_resolve: connect budget exhausted "
                "before symbols_get discovery "
                f"(tried: {', '.join(sorted(tried))})")
        _emit_progress(
            progress, "symbol_resolve",
            f"discovering gold symbol via symbols_get "
            f"(requested {requested})")
        chosen, error = self._discover_gold_symbol(
            mt5, requested, tried, progress, deadline)
        if chosen is not None:
            return self._adopt_symbol(
                requested, chosen, "discovery", server,
                requested_failed=requested_failed)
        return False, error

    @staticmethod
    def _symbol_info_claim(mt5, symbol: str) -> str:
        claim, _info = MT5Feed._symbol_info_claim_info(mt5, symbol)
        return claim

    @staticmethod
    def _symbol_info_claim_info(mt5, symbol: str):
        """symbol_select's True claim vs symbol_info evidence
        (feed7a audit): connect succeeded while symbol_info
        named a foreign / invisible symbol — the selected
        series was not the feed's.  Absent info/fields
        abstain (older fakes); present junk refuses.
        Returns (error, info-or-None)."""
        try:
            info = mt5.symbol_info(symbol)
        except Exception:  # noqa: BLE001 - claim abstains
            return "", None
        if info is None:
            return "", None
        _twin = _respelled_attr(info, {
            "name", "visible", "select", "trade_mode",
            "point", "digits", "trade_contract_size",
            "margin_initial"})
        if _twin is not None:
            return (f"symbol_info({_safe_text(symbol)}) "
                    f"respelled duplicate field "
                    f"{_safe_repr(_twin)} — ambiguous symbol"), info
        name = _attr(info, "name")
        if name is not None and _plain_str(name) != symbol:
            return (f"symbol_info({_safe_text(symbol)}) "
                    f"foreign identity: {_safe_repr(name)}"), info
        for flag in ("visible", "select"):
            val = _attr(info, flag)
            if val is None or val is True \
                    or _exact_int(val) == 1:
                continue
            return (f"symbol_info({_safe_text(symbol)}) "
                    f"{flag}={_safe_repr(val)} — "
                    "not selected/visible"), info
        return "", info

    def _discovery_candidates(self, mt5, requested: str):
        """Ranked gold candidates from ``symbols_get()``.

        Returns (ranked, error): ranked is [(group_key, name)]
        best first, where group_key captures tradable/visible
        evidence and name preference (exact XAUUSD, then generic
        suffix order, then other variants) — equal group keys
        are equally-valid candidates.  Gold crosses
        (XAUUSDJPY/XAUUSDEUR) and whitespace junk are NEVER
        candidates (feed4a audit): different instruments.
        Absent row fields abstain in the ranking."""
        try:
            symbols = mt5.symbols_get()
        except Exception as exc:
            return None, (f"symbol {_safe_text(requested)} not found; "
                          f"symbols_get failed: {_safe_text(exc)}")
        if type(symbols) not in (list, tuple) or not symbols \
                or len(symbols) > 100_000:
            return None, (f"symbol {_safe_text(requested)} not found; terminal "
                          "returned no usable symbols")
        # A respelled row (feed10a audit) is ambiguous
        # evidence, never the detected gold series.
        rows = []
        names = []
        for row in symbols:
            if _respelled_attr(row, {
                    "name", "visible", "select",
                    "trade_mode"}) is not None:
                continue
            name = _plain_str(_attr(row, "name"))
            if name is None:
                continue
            names.append(name)
            if _gold_symbol_name(name):
                rows.append((name, row))
        if not rows:
            like = [n for n in names
                    if "XAU" in n.upper() or "GOLD" in n.upper()]
            hint = (f" gold-like symbols: "
                    f"{_safe_text(', '.join(like[:10]))}"
                    if like else "")
            return None, (f"symbol {_safe_text(requested)} not found and no "
                          f"XAUUSD* symbol exists on this broker "
                          f"({len(names)} symbols).{hint} Pass the "
                          "broker's gold symbol with --symbol.")
        generic_index = {
            "XAUUSD" + suffix: i
            for i, suffix in enumerate(_GENERIC_GOLD_SUFFIXES)}

        def _rank(name, row):
            mode = _exact_int(_attr(row, "trade_mode"))
            tradable = 1 if mode == SYMBOL_TRADE_MODE_FULL \
                else -1 if mode is not None else 0
            visible = 0
            for flag in ("visible", "select"):
                val = _attr(row, flag)
                if val is True or _exact_int(val) == 1:
                    visible += 1
                elif val is not None:
                    visible -= 1
            if name == "XAUUSD":
                tier, index = 0, -1
            elif name in generic_index:
                tier, index = 1, generic_index[name]
            else:
                tier, index = 2, len(generic_index)
            return (-tradable, -visible, tier, index)

        best: dict = {}
        for name, row in rows:
            key = _rank(name, row)
            if name not in best or key < best[name]:
                best[name] = key
        ranked = sorted(
            ((key, name) for name, key in best.items()),
            key=lambda item: (item[0], item[1]))
        return ranked, ""

    def _discover_gold_symbol(self, mt5, requested, tried,
                              progress=None, deadline=None):
        """Verify ranked discovery candidates group by group.

        A single verified candidate at the best rank wins; two
        or more equally-valid (same tradable/visible/name rank)
        verified variants are ambiguous — a plain error listing
        them, never a sorted coin-flip between account-type
        symbols.  (No existing test pins a sorted pick between
        multiple variants; profile/learned/generic order above
        stays deterministic.)  Returns (chosen-or-None, error).
        """
        ranked, error = self._discovery_candidates(mt5, requested)
        if ranked is None:
            return None, error
        pending = [(key, name) for key, name in ranked
                   if name not in tried]
        if not pending:
            listed = ", ".join(name for _key, name in ranked[:10])
            return None, (
                f"symbol {_safe_text(requested)} not found; gold "
                f"candidates {listed} already failed verification. "
                "Pass the broker's gold symbol with --symbol.")
        reasons: list[str] = []
        index = 0
        while index < len(pending):
            key = pending[index][0]
            group = []
            while index < len(pending) \
                    and pending[index][0] == key:
                group.append(pending[index][1])
                index += 1
            verified = []
            for name in group:
                if deadline is not None \
                        and time.monotonic() >= deadline:
                    return None, (
                        "symbol resolution stopped at stage "
                        "symbol_resolve: connect budget exhausted "
                        f"during discovery (next candidate {name})")
                _emit_progress(
                    progress, "symbol_resolve",
                    f"trying {name} via discovery "
                    f"(requested {requested})")
                error = self._candidate_error(mt5, name)
                if error:
                    _emit_progress(
                        progress, "symbol_resolve",
                        f"{name} via discovery refused: {error}")
                    reasons.append(error)
                else:
                    verified.append(name)
            if len(verified) == 1:
                return verified[0], ""
            if len(verified) > 1:
                return None, (
                    f"symbol {_safe_text(requested)} not found; "
                    "ambiguous gold symbols on this broker: "
                    f"{', '.join(sorted(verified))} — equally "
                    "valid variants, refusing to guess. Pass "
                    "the broker's gold symbol with --symbol.")
        listed = ", ".join(name for _key, name in pending[:10])
        detail = ("; ".join(reasons[:3])
                  if reasons else "no candidate verified")
        return None, (
            f"symbol {_safe_text(requested)} not found; gold "
            f"candidates {listed} failed verification "
            f"({_safe_text(detail, limit=300)}). Pass the "
            "broker's gold symbol with --symbol.")

    def _detect_gold_symbol(self, mt5) -> tuple[str | None, str]:
        """Top-ranked broker gold symbol from ``symbols_get()``
        (unverified ranking only; connect verifies candidates
        through _discover_gold_symbol).  Returns (symbol, note)
        or (None, error)."""
        requested = _plain_str(_cfg_attr(self.cfg, "symbol")) or "?"
        ranked, error = self._discovery_candidates(mt5, requested)
        if ranked is None:
            return None, error
        chosen = ranked[0][1]
        return chosen, (f"symbol {_safe_text(requested)} not found, "
                        f"using {_safe_text(chosen)}")

    def _calibrate_utc_offset(self) -> None:
        """Server->UTC offset from a fresh tick (seconds, server - UTC).

        A tick's ``time`` is server time; the difference to local UTC
        now is the offset (modulo sub-second latency, rounded to the
        minute — brokers sit on whole-minute offsets).
        """
        _cfg_off = _fin(_cfg_attr(self.cfg, "utc_offset_hours"))
        _cfg_offset = _cfg_off is not None \
            and -12.0 <= _cfg_off <= 14.0 \
            and abs(_cfg_off * 2 - round(_cfg_off * 2)) <= 1e-9
        if _cfg_offset:
            self._utc_offset_seconds = _cfg_off * 3600.0
            self._offset_calibrated = True
            self._offset_source = "config"
            self._offset_proven = True
            # No early return (battery47): the tick read below
            # also seeds the scale reference; a configured
            # offset left it unset and wrong-scale bars warmed
            # healthy until the first tick() poll.
        else:
            self._offset_calibrated = False
            self._offset_source = None
        try:
            mt5 = self._lib()
            _symbol = self._feed_symbol()
            if _symbol is None:
                raise MT5Unavailable("invalid feed symbol")
            tick = mt5.symbol_info_tick(_symbol)
            if _respelled_attr(tick, {
                    "bid", "ask", "time", "time_msc", "volume",
                    "volume_real", "symbol", "last", "flags",
                    "mid", "spread", "type"}):
                raise MT5Unavailable(
                    "tick respelled duplicate field")
            bid = _fin(_attr(tick, "bid"))
            ask = _fin(_attr(tick, "ask"))
            raw_time = _fin(_attr(tick, "time"))
            _cal_raw = _attr(tick, "symbol")
            _cal_symbol = _plain_str(_cal_raw) \
                if _cal_raw is not None else None
            if tick is not None and raw_time is not None \
                    and bid is not None and ask is not None \
                    and bid >= _MIN_PRICE and ask > bid \
                    and ask <= _MAX_PRICE \
                    and not _spread_degenerate(bid, ask) \
                    and (_cal_symbol is None
                         or _cal_symbol == _symbol):
                # Scale reference stands even when the tick is
                # too stale to calibrate the offset (battery47:
                # a 217s-old tick at connect left _last_tick_mid
                # unset, scale abstained, and EURUSD-priced bars
                # warmed healthy against a 4000 gold tick; a
                # weekend tick's price is still a >10x scale
                # witness, and a corrupt reference fail-closes
                # in _scale_error either way).
                self._last_tick_mid = bid + (ask - bid) / 2.0
                self._mid_jump_anchor = None
                self._mid_jump_stamps = set()
                if _cfg_offset:
                    return
                raw = raw_time - time.time()
                # A stale tick (weekend / dead feed) makes raw =
                # offset - tick_age: calibrating from it shifts
                # EVERY bar by the tick's age (days).  Broker
                # offsets sit on whole/half hours in [-12h, +14h];
                # a fresh tick lands within latency seconds of one.
                # Anything else is rejected loudly — never a
                # silently day-shifted frame.
                snapped = round(raw / 1800.0) * 1800.0
                if -12 * 3600 <= snapped <= 14 * 3600 \
                        and abs(raw - snapped) <= 180.0:
                    # A stale tick aged a multiple of 30min
                    # snaps cleanly to a WRONG offset and
                    # overrode a correct persisted one.  If a
                    # persisted offset disagrees, it wins
                    # provisionally; tick() advancement proof
                    # settles it.  An unproven snap is never
                    # persisted.
                    if self._load_persisted_offset() \
                            and self._utc_offset_seconds != snapped:
                        _log.warning(
                            "MT5 offset snap %+.1fh disagrees "
                            "with persisted %+.1fh — persisted "
                            "stands until live-stream proof",
                            snapped / 3600.0,
                            self._utc_offset_seconds / 3600.0)
                        return
                    self._utc_offset_seconds = snapped
                    self._offset_calibrated = True
                    self._offset_source = "tick"
                    self._offset_proven = False
                    return
                _log.warning(
                    "MT5 UTC-offset tick calibration rejected: raw "
                    "offset %.0fs is not a broker offset — tick "
                    "is stale; trying persisted offset", raw)
        except Exception:  # noqa: BLE001 — persisted path below
            _log.debug("tick offset calibration failed",
                       exc_info=True)
        if _cfg_offset:
            return
        # Weekend restart (2026-12-13 startup sim): the last
        # tick is Friday's, so tick calibration MUST reject —
        # and the old offset-0 fallback then stamped every
        # warm bar +3h (server-naive stamps read as UTC) and
        # rejected Monday's fresh ticks as 3h-future for 3
        # hours, tick pump blind.  Bar stamps cannot reveal
        # the offset (server-naive boundaries); the offset
        # the last live run proved, persisted beside the
        # warmup cache, is the honest source.  Provisional:
        # the first fresh tick confirms or overrides (DST).
        if self._load_persisted_offset():
            return
        _log.warning(
            "MT5 UTC offset UNCALIBRATED (stale tick, no "
            "persisted offset) — bars stamped unshifted; the "
            "first fresh tick recalibrates")
        self._utc_offset_seconds = 0.0

    @staticmethod
    def _cache_dir_usable(cache_dir) -> bool:
        """False for a symlinked / non-directory cache dir
        (feed6r audit): the dir itself planted as a symlink
        was written through (cache + offset state), the
        tick-logger shape.  A not-yet-existing dir is fine —
        save creates it; parents are the owner's path."""
        # Ancestor components too (feed7a audit): a cache dir
        # UNDER a symlinked parent (link/sub) was written
        # through into the link target.  Any existing symlink
        # component refuses; a missing tail is save's to make.
        try:
            import stat as _stat
            path = os.path.abspath(cache_dir)
            parts = path.split(os.sep)
            cur = os.sep if path.startswith(os.sep) else ""
            for part in parts:
                if not part:
                    continue
                cur = os.path.join(cur, part) if cur else part
                try:
                    mode = os.lstat(cur).st_mode
                except OSError:
                    return True
                if _stat.S_ISLNK(mode):
                    return False
            return _stat.S_ISDIR(os.lstat(path).st_mode)
        except OSError:
            return True

    def _offset_state_path(self):
        cache_dir = _plain_str(
            _cfg_attr(self.cfg, "warmup_cache_dir"))
        if not cache_dir or not self._cache_dir_usable(cache_dir):
            return None
        return os.path.join(cache_dir, "mt5_utc_offset.json")

    def _persist_offset(self) -> None:
        """Save a tick-proven offset beside the warmup cache
        so a weekend restart can stamp bars correctly before
        any fresh tick exists.  Best-effort, atomic."""
        if self._offset_source != "tick" \
                or not getattr(self, "_offset_proven", False):
            return
        path = self._offset_state_path()
        offset = self._offset_seconds()
        if path is None or offset is None \
                or self._feed_symbol() is None:
            return
        try:
            import json
            import tempfile
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # mkstemp (feed6b audit): the predictable tmp name
            # could be a planted symlink written through.
            fd, tmp = tempfile.mkstemp(
                dir=os.path.dirname(path),
                prefix=os.path.basename(path) + ".",
                suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({
                    "symbol": self._feed_symbol(),
                    "server": self._measured_server
                    or _plain_str(_cfg_attr(self.cfg, "server")),
                    "login": self._measured_login,
                    "offset_seconds": offset,
                    "saved_at": time.time()}, f)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(tmp, path)
        except Exception:  # noqa: BLE001 — best-effort
            _log.debug("utc offset persist failed", exc_info=True)

    def _load_persisted_offset(self) -> bool:
        """Provisional offset from the last tick-proven run.
        Provenance-checked (symbol, server when configured,
        half-hour offset in broker range, saved within 14
        days); anything else is refused.  Never raises."""
        path = self._offset_state_path()
        if path is None or not _regular_file(path):
            return False
        try:
            # Size bound before reading (feed5a audit): the
            # state json is a few hundred bytes by construction.
            if os.path.getsize(path) > _MAX_STATE_JSON_BYTES:
                return False
            with open(path, "r", encoding="utf-8-sig") as f:
                meta = _strict_json_load(f)
            if not isinstance(meta, dict) \
                    or _respelled_key(dict.keys(meta), {
                        "symbol", "server", "login",
                        "offset_seconds", "saved_at"}) is not None \
                    or meta.get("symbol") != self._feed_symbol():
                return False
            _cfg_server = _plain_str(_cfg_attr(self.cfg, "server"))
            if _cfg_server \
                    and meta.get("server") != _cfg_server:
                return False
            # Absent claimed identity is unknown provenance
            # (feed7a audit, warmup-cache parity): it beat a
            # measured login/server and loaded another
            # account's offset.
            if self._measured_server \
                    and meta.get("server") != self._measured_server:
                return False
            if self._measured_login \
                    and _exact_int(meta.get("login")) \
                    != self._measured_login:
                return False
            offset = _fin(meta.get("offset_seconds"))
            saved_at = _fin(meta.get("saved_at"))
            if offset is None or saved_at is None:
                return False
            snapped = round(offset / 1800.0) * 1800.0
            if not math.isfinite(offset) \
                    or not -12 * 3600 <= snapped <= 14 * 3600 \
                    or abs(offset - snapped) > 1.0 \
                    or not 0 <= time.time() - saved_at \
                    <= 14 * 86400:
                return False
            self._utc_offset_seconds = snapped
            self._offset_calibrated = True
            self._offset_source = "persisted"
            _log.warning(
                "MT5 UTC offset from persisted state: %+.1fh "
                "(provisional until first fresh tick)",
                snapped / 3600.0)
            return True
        except Exception:  # noqa: BLE001 — refused, not fatal
            return False

    def shutdown(self) -> None:
        try:
            if self._mt5 is not None and self._injected is None:
                self._mt5.shutdown()
        except Exception:  # noqa: BLE001 - never raise on teardown
            _log.debug("MT5 shutdown failed", exc_info=True)
        finally:
            # A raising shutdown left connected=True forever:
            # status claimed a live terminal after teardown.
            self.connected = False
            self._shutdown = True

    def reconnect(self, progress=None) -> tuple[bool, str]:
        """Re-establish a dropped terminal connection mid-run.

        Nothing reconnected after startup (feed lane
        2026-12-12): a terminal disconnect left the pump idling
        on a stale tick until the process died.  Shutdown +
        connect recalibrates the UTC offset from a fresh tick.
        ``progress`` (worker heartbeat seam) is forwarded to
        connect so the blocking stages stay named.
        """
        try:
            mt5 = self._lib()
            mt5.shutdown()
        except Exception:  # noqa: BLE001 - reconnect proceeds
            pass
        self.connected = False
        try:
            return self.connect(progress=progress)
        except Exception as exc:  # noqa: BLE001 - named, not raised
            return False, \
                f"reconnect failed: {_safe_text(exc)}"

    # --------------------------------------------------------------- bars
    @staticmethod
    def _plain_tf(tf) -> str | None:
        """Plain known TF name, or None (feed8a audit): an
        eq/format-lying str subclass misrouted _closed_only
        into the MN1 branch and closed_bar_close into H4."""
        plain = _plain_str(tf)
        return plain if plain in _TF_CONSTS else None

    def _check_bar_identity(self, expected_symbol,
                            offset0) -> None:
        """TOCTOU gate (feed8a audit): a broker callback
        flipping shutdown / cfg.symbol / UTC offset during
        symbol_select/copy_rates still served bars stamped
        and labelled under the flipped identity."""
        if self._is_shutdown():
            raise MT5Unavailable(
                "MT5 feed shut down during bar fetch")
        if expected_symbol is not None \
                and self._feed_symbol() != expected_symbol:
            raise MT5Unavailable(
                "MT5 feed symbol changed during bar fetch "
                f"({_safe_repr(expected_symbol)} -> "
                f"{_safe_repr(self._feed_symbol())})")
        if self._offset_seconds() != offset0:
            raise MT5Unavailable(
                "MT5 UTC offset changed during bar fetch "
                f"({_safe_repr(offset0)} -> "
                f"{_safe_repr(self._offset_seconds())})")

    def _tf_const(self, tf: str) -> int:
        # Exact canonical const only: True/1.5 int()-truncated
        # to a WRONG timeframe, 999 fetched an unknown clock,
        # and H1 wearing M5's const (5) silently served M5
        # bars as H1 (feed4a audit).  The const must be a real
        # MT5 timeframe value and unique across the module's
        # TIMEFRAME_* roster.  (Exact per-TF equality is not
        # enforced: a const that is canonical for another TF
        # but unique here still names one real clock, and the
        # spacing floor in warm/fetch catches a mislabel.)
        plain_tf = self._plain_tf(tf)
        if plain_tf is None:
            raise MT5Unavailable(
                f"invalid timeframe {_safe_repr(tf)}")
        tf = plain_tf
        mt5 = self._lib()
        const = _exact_int(_attr(mt5, f"TIMEFRAME_{_safe_text(tf)}"))
        if const is None or const not in _TF_CONSTS.values():
            raise MT5Unavailable(
                f"MT5 TIMEFRAME_{_safe_text(tf)} junk const: "
                f"{_safe_repr(_attr(mt5, f'TIMEFRAME_{_safe_text(tf)}'))}")
        for other in _TF_CONSTS:
            if other != tf and _exact_int(
                    _attr(mt5, f"TIMEFRAME_{other}")) == const:
                raise MT5Unavailable(
                    f"MT5 TIMEFRAME_{_safe_text(tf)} const {const} duplicates "
                    f"TIMEFRAME_{other} — wrong clock")
        return const

    def _to_utc_index(self, df: pd.DataFrame) -> pd.DataFrame:
        """Server-time ``time`` column -> UTC DatetimeIndex."""
        stamps = pd.to_datetime(df["time"], unit="s", utc=True)
        offset = self._offset_seconds()
        if offset is None:
            raise MT5Unavailable(
                "MT5 UTC offset unreadable — bar stamps unproven")
        if offset:
            stamps = stamps - pd.Timedelta(seconds=offset)
        return df.assign(_ts=stamps).set_index("_ts").sort_index()

    def _frame(self, rates, expected_symbol=None) -> pd.DataFrame:
        """MT5 rates array -> OHLC frame (UTC index).

        ``volume`` is MT5 ``tick_volume`` (the old bots' convention);
        ``real_volume`` is carried alongside when the terminal reports
        it (often 0 for metals — callers must check, never assume).
        ``spread`` is in points, as reported per bar.
        """
        if _broker_rows(rates) is None:
            raise MT5Unavailable(
                f"MT5 rates unreadable: {type(rates).__name__}")
        try:
            df = pd.DataFrame(rates)
        except Exception as exc:
            raise MT5Unavailable(
                f"MT5 rates unreadable: {_safe_text(exc)}") from exc
        df = _capitalized_frame(df)
        # Divergent duplicate / respelled columns (feed9a
        # audit): first-wins served the ambiguous print.
        # Identical duplicates dedupe (feed3 shape);
        # volume+tick_volume both present collided on rename:
        # tick_volume is the convention, it wins.
        _twin = _column_twin(df, {
            "time", "open", "high", "low", "close", "volume",
            "tick_volume", "real_volume", "spread", "symbol",
            "bid", "ask", "mid", "last"})
        if _twin is not None:
            raise MT5Unavailable(
                "MT5 rates respelled/divergent duplicate "
                f"column {_safe_repr(_twin)} — ambiguous bars")
        df = df.loc[:, ~df.columns.duplicated(keep="first")]
        if not {"time", "open", "high", "low", "close"} \
                <= set(df.columns):
            raise MT5Unavailable(
                "MT5 rates missing time/OHLC columns: "
                f"{sorted(map(str, df.columns))}")
        if expected_symbol is not None and "symbol" in df.columns:
            # Foreign rows are absent, never relabeled as the
            # requested symbol (data5b audit; ticks_range
            # already enforced this, bars did not).  An
            # all-foreign reply is loud, not an empty window.
            # Plain-str compare (feed6r audit): pandas object
            # comparison honoured a lying __eq__/__ne__.
            _expected = _plain_str(expected_symbol)
            _mine = df["symbol"].map(_plain_str) == _expected
            if len(df) and not bool(_mine.any()):
                raise MT5Unavailable(
                    f"MT5 rates all foreign-symbol rows "
                    f"(requested {expected_symbol})")
            df = df[_mine]
        df = df.copy()  # column adds below; never caller/slice
        if "tick_volume" in df.columns:
            df = df.drop(columns=["volume"], errors="ignore") \
                .rename(columns={"tick_volume": "volume"})
        if "volume" not in df.columns:
            df["volume"] = 0
        if "real_volume" not in df.columns:
            df["real_volume"] = 0
        if "spread" not in df.columns:
            df["spread"] = 0
        # time=inf raised raw OutOfBoundsDatetime; a 1900 bar
        # was accepted.  Sane epoch band or unavailable.
        # Fractional epoch (feed4a): MT5 bar opens are whole
        # seconds; a .5 stamp is an off-grid duplicate print
        # that dedupe-by-open could not see.
        times = _numeric_series(df["time"])
        df = df[(times > _EPOCH_FLOOR_S) & (times < 4102444800)
                & (times % 1 == 0)]
        df = df.assign(time=times.loc[df.index])
        if len(df) == 0:
            return self._clean_bars(pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC")))
        df = self._to_utc_index(df)
        df = df[["open", "high", "low", "close", "volume",
                   "real_volume", "spread"]]
        return self._clean_bars(df)

    @staticmethod
    def _clean_bars(df: pd.DataFrame) -> pd.DataFrame:
        """Data-quality floor shared by live fetches AND the
        warmup cache: duplicate opens keep the LAST print
        (terminal re-send); finite, positive, geometrically
        possible bars only — inf high / negative prices / close
        outside [low, high] are corrupt prints, not bars (feed
        lane 2026-12-12; resume lane: the cache path bypassed
        this floor and served corrupt bars as warmup truth).

        Feed3: bool/complex/str/bytes prices kept via
        to_numeric, duplicate columns crashed raw, a
        RangeIndex fabricated 1970 stamps, future bars and
        1e308 spread/volume served — all absent/clamped here.
        """
        empty = pd.DataFrame(
            columns=["open", "high", "low", "close", "volume",
                     "real_volume", "spread"],
            index=pd.DatetimeIndex([], tz="UTC"))
        # Exact DataFrame only (feed6r audit): a subclass
        # whose __getitem__ lies served good columns over
        # poison underlying data.  Internal callers all pass
        # plain frames; anything else is absent evidence.
        if type(df) is not pd.DataFrame or len(df) == 0:
            return empty
        df = _capitalized_frame(df)
        if _column_twin(df, {
                "time", "open", "high", "low", "close",
                "volume", "tick_volume", "real_volume",
                "spread", "symbol", "bid", "ask", "mid",
                "last"}) is not None:
            return empty
        df = df.loc[:, ~df.columns.duplicated(keep="first")]
        if not {"open", "high", "low", "close"} <= set(df.columns):
            return empty
        if not isinstance(df.index, pd.DatetimeIndex):
            return empty
        # Extra columns/attrs never warehouse (feed10a
        # audit): a note column carrying a token rode the
        # cleaned frame downstream.  Selection + copy leave
        # the caller's frame byte-identical (CoW).
        df = df[[c for c in (
            "open", "high", "low", "close", "volume",
            "real_volume", "spread") if c in df.columns]]
        df = df.copy()
        df.attrs = {}
        try:
            if df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
            elif str(df.index.tz) != "UTC":
                # A non-UTC tz index served downstream as if
                # its wall stamps were UTC (feed5a audit):
                # normalize the instant, never relabel it.
                df.index = df.index.tz_convert("UTC")
        except Exception:  # noqa: BLE001 - evil tz absent
            return empty
        for col in ("volume", "real_volume", "spread"):
            if col not in df.columns:
                df[col] = 0
        df = df.sort_index()
        # Duplicate opens dedupe AFTER the corrupt/jump floors
        # below (feed5a audit): deduping first let a corrupt or
        # jump duplicate kill/replace the good print at the
        # same open.  Last KEPT print wins (terminal re-send).
        for col in ("open", "high", "low", "close", "volume",
                    "real_volume", "spread"):
            df[col] = _numeric_series(df[col])
        ohlc = df[["open", "high", "low", "close"]]
        now = pd.Timestamp.now(tz="UTC")
        # Fractional-second opens are absent everywhere
        # (feed5a audit): the raw rates seam dropped them, but
        # a cached/generic frame's .5s open passed here and the
        # spacing floor's sub-period bound (period-1) could not
        # see a 3599.5s diff.  Bar opens are whole seconds.
        ok = pd.Series(df.index.notna()
                       & (df.index.microsecond == 0)
                       & (df.index.nanosecond == 0)
                       & (df.index >= pd.Timestamp(
                           _EPOCH_FLOOR_S, unit="s", tz="UTC"))
                       & (df.index <= now + pd.Timedelta(
                           seconds=_FUTURE_SKEW_S)),
                       index=df.index) \
            & ohlc.notna().all(axis=1) \
            & (ohlc >= _MIN_PRICE).all(axis=1) \
            & (ohlc <= _MAX_PRICE).all(axis=1) \
            & (df["high"] >= df[["open", "close"]].max(axis=1)) \
            & (df["low"] <= df[["open", "close"]].min(axis=1)) \
            & (df["high"] <= df["low"] * (1.0 + _MAX_BAR_JUMP_FRACTION)
               + 1.0) \
            & df["spread"].notna() & (df["spread"] >= 0) \
            & (df["spread"] <= _MAX_SPREAD_POINTS) \
            & (df["spread"] % 1 == 0)
        # Corrupt/absurd/fractional volume is absent volume
        # (0), never inf/1e308/1.5 flowing into volume organs:
        # MT5 tick/real volume are whole counts (feed4a).
        for col in ("volume", "real_volume"):
            bad = df[col].isna() | (df[col] < 0) \
                | (df[col] > _MAX_VOLUME) | (df[col] % 1 != 0)
            if bool(bad.any()):
                df.loc[bad, col] = 0
        if not bool(ok.all()):
            _log.warning("MT5 frame: dropped %d corrupt bar(s)",
                         int((~ok).sum()))
            df = df[ok]
        if len(df) < 2:
            return df[~df.index.duplicated(keep="last")]
        # Close continuity (feed4a): a lone bar closing 10x
        # from its neighbours (4000 -> 40000 -> 40) is a
        # corrupt print, not a market.  A sustained cluster
        # at the new level (split / regime) re-anchors after
        # _JUMP_CONFIRM_PRINTS consistent bars, which are
        # then kept whole.
        closes = df["close"].tolist()
        # Provisional head (feed6b audit, oanda/poll parity):
        # 1-2 bars divergent from the sustained level behind
        # them are the poison, not the anchor the legit series
        # must re-anchor against — the first-bar 40000 print
        # was kept whole and warmed healthy.
        stamps = df.index.tolist()
        start = 0
        while len(closes) - start >= 4:
            run = 1
            while start + run < len(closes) and abs(
                    closes[start + run] - closes[start]) \
                    <= _MAX_BAR_JUMP_FRACTION * closes[start]:
                run += 1
            # Distinct opens confirm (feed6r audit): copies
            # of one poison stamp are one print, not a run.
            if len(set(stamps[start:start + run])) \
                    >= _JUMP_CONFIRM_PRINTS:
                break
            if len(closes) - (start + run) < 5:
                # Sustained-majority evidence only: a bare
                # confirm cluster at the tail is a regime
                # re-anchor behind a legit head, not proof
                # the head was poison.
                break
            nxt = closes[start + run]
            if len(set(stamps[start + run:
                               start + run
                               + _JUMP_CONFIRM_PRINTS])) \
                    < _JUMP_CONFIRM_PRINTS:
                # Sustained level behind is same-stamp copies
                # (feed6r audit), not a level: head stands.
                break
            if abs(nxt - closes[start]) \
                    <= _MAX_BAR_JUMP_FRACTION * closes[start] \
                    or any(abs(closes[start + run + i] - nxt)
                           > _MAX_BAR_JUMP_FRACTION * nxt
                           for i in range(_JUMP_CONFIRM_PRINTS)):
                break
            start += run
        if start:
            _log.warning(
                "MT5 frame: dropped %d provisional-head bar(s)",
                start)
            df = df.iloc[start:]
            closes = closes[start:]
        keep = []
        anchor = None
        pending: list[int] = []
        for i, close in enumerate(closes):
            if anchor is None or abs(close - anchor) \
                    <= _MAX_BAR_JUMP_FRACTION * anchor:
                if pending:
                    _log.warning(
                        "MT5 frame: dropped %d jump bar(s)",
                        len(pending))
                    pending = []
                keep.append(i)
                anchor = close
                continue
            if pending and abs(close - closes[pending[0]]) \
                    > _MAX_BAR_JUMP_FRACTION * closes[pending[0]]:
                _log.warning("MT5 frame: dropped %d jump bar(s)",
                             len(pending))
                pending = []
            pending.append(i)
            if len({stamps[j] for j in pending}) \
                    >= _JUMP_CONFIRM_PRINTS:
                keep.extend(pending)
                anchor = close
                pending = []
        if pending:
            _log.warning("MT5 frame: dropped %d jump bar(s)",
                         len(pending))
        if len(keep) < len(df):
            df = df.iloc[keep]
        # Divergent duplicate open (feed6b audit): two kept
        # prints at one open farther apart than the warehouse
        # divergence bound — neither is trustworthy, the stamp
        # is absent whole (oanda/poll parity).  A jump
        # duplicate already died in continuity above, so the
        # good print survives that shape; a small revision
        # still wins below.
        if df.index.has_duplicates:
            divergent = set()
            # perf18: group only the duplicated stamps —
            # one dup stamp otherwise grouped all 10k bars.
            for ts, grp in df[df.index.duplicated(
                    keep=False)].groupby(level=0):
                # Any OHLC field divergent (feed6r audit): a
                # same-close duplicate carrying a poison wick
                # high kept the wick as zone-book truth.
                if len(grp) > 1 and any(
                        grp[col].max() - grp[col].min() > max(
                            1.0,
                            0.0025 * abs(grp["close"].iloc[0]))
                        for col in ("open", "high", "low",
                                    "close")):
                    divergent.add(ts)
            if divergent:
                _log.warning(
                    "MT5 frame: dropped %d divergent duplicate "
                    "stamp(s)", len(divergent))
                df = df[~df.index.isin(divergent)]
        return df[~df.index.duplicated(keep="last")]

    def _freshness_allowance(self, tf: str,
                             now: datetime) -> timedelta:
        """How old the latest bar open may be and still be a
        live fetch.  Market-closed spans (weekend/holiday,
        via the engine's own calendar) extend the per-TF
        staleness bound by the closure's length; a 60-day-old
        latest bar fails under either state (feed4a audit)."""
        # Two periods: the latest CLOSED bar opened up to two
        # periods ago (MN1 at month-end, W1 late in the week);
        # the forming bar is one period fresher than that.
        tf = self._plain_tf(tf)
        period = timedelta(
            seconds=_TF_PERIOD_S.get(tf, 3600.0))
        base = self._warm_stale_after(tf) + 2 * period
        now = _aware_utc(now)
        if now is None:
            return base
        try:
            from ..live.market_hours import (
                last_market_close,
                xauusd_market_open,
            )
            if not xauusd_market_open(now):
                last_close = last_market_close(now)
                if last_close is not None and last_close <= now:
                    return (now - last_close) + base
        except Exception:  # noqa: BLE001 - calendar abstains
            _log.debug("market calendar read failed",
                       exc_info=True)
        return base

    @staticmethod
    def _grid_error(tf: str, frame) -> str | None:
        """Off-grid bar opens (feed6b audit): H1 bars stamped
        :37 warmed healthy — spacing was exact, the clock was
        not this timeframe's.  Broker offsets snap to whole/
        half hours, so hourly+ opens sit at :00/:30 UTC and
        sub-hourly opens on their minute grid."""
        tf = MT5Feed._plain_tf(tf)
        if tf is None:
            return "unknown timeframe"
        if frame is None or len(frame) < 2:
            # One bar: depth floors name it degraded/thin;
            # two bars prove the series clock (feed8a).
            return None
        if type(frame) is not pd.DataFrame \
                or not isinstance(frame.index, pd.DatetimeIndex) \
                or frame.index.tz is None \
                or bool(frame.index.hasnans):
            return "bar stamps unreadable"
        # Two bars prove the clock (feed8a audit): H1 opens
        # at :37 cannot come from a whole/half-hour broker
        # offset; the old <3 exemption served thin off-grid
        # frames as a healthy refresh/range.
        period = _TF_PERIOD_S[tf]
        minutes = frame.index.minute
        seconds = frame.index.second
        if period < 3600:
            aligned = (minutes % max(1, int(period) // 60) == 0) \
                & (seconds == 0)
        else:
            aligned = ((minutes == 0) | (minutes == 30)) \
                & (seconds == 0)
        if not bool(aligned.all()):
            return f"bar opens off the {_safe_text(tf)} grid"
        return None

    def _frame_shape_error(self, tf: str, frame,
                           now: datetime) -> str | None:
        """Freshness/spacing verdict for a live-fetched frame,
        or None when it is a plausible current ``tf`` series.
        Depth is judged by the caller (warm vs refresh floors
        differ).  Wrong-TF spacing (M5 bars wearing H1) and a
        stale latest bar are fail-closed, never served
        healthy (feed4a audit)."""
        tf = self._plain_tf(tf)
        if tf is None:
            return "unknown timeframe"
        if frame is None or len(frame) == 0:
            return "no bars"
        if type(frame) is not pd.DataFrame \
                or not isinstance(frame.index, pd.DatetimeIndex) \
                or frame.index.tz is None \
                or bool(frame.index.hasnans):
            # Naive/RangeIndex/NaT frames crashed raw here
            # (feed8a audit); unreadable stamps never live.
            return "bar stamps unreadable"
        now = _aware_utc(now)
        if now is None:
            return "freshness clock unreadable"
        if not frame.index.is_monotonic_increasing:
            return "bar stamps out of order"
        latest = frame.index[-1].to_pydatetime()
        age = now - latest
        if age < -timedelta(seconds=_FUTURE_SKEW_S):
            # Future latest bar (feed8a audit): negative age
            # passed every staleness bound.
            return f"future latest bar {frame.index[-1]}"
        if age > self._freshness_allowance(tf, now):
            return f"stale latest bar {frame.index[-1]}"
        grid = self._grid_error(tf, frame)
        if grid is not None:
            return grid
        if len(frame) >= 2 and tf != "MN1":
            # Thin sub-period spacing (feed8a audit): two
            # M5-spaced bars wearing H1 passed under len>=3.
            _diffs = frame.index.to_series().diff() \
                .dt.total_seconds().dropna()
            if bool((_diffs < _TF_PERIOD_S[tf] - 1.0).any()):
                return f"sub-{_safe_text(tf)} bar spacing (off-grid)"
        if len(frame) >= 3:
            diffs = frame.index.to_series().diff() \
                .dt.total_seconds().dropna()
            if tf == "MN1":
                if bool(((diffs < 27 * 86400)
                         | (diffs > 32 * 86400)).any()):
                    return "MN1 spacing is not monthly"
            else:
                period = _TF_PERIOD_S[tf]
                if float(diffs.median()) != period:
                    return (f"spacing {float(diffs.median()):.0f}s "
                            f"is not {_safe_text(tf)} ({period:.0f}s)")
                if bool((diffs < period - 1.0).any()):
                    return f"sub-{_safe_text(tf)} bar spacing (off-grid)"
                # Splice gap (data5b audit): ancient bars
                # welded to recent ones (median spacing still
                # exact) warmed healthy with a month-long
                # hole in the zone book.  Bound mirrors the
                # web-terminal gap check: a week / four bar
                # durations (weekend+holiday closures stay
                # well inside it).
                # 5d bound (feed6r audit): a 6-day interior
                # hole read healthy under the old week bound;
                # holiday+weekend closures stay inside 5d.
                if float(diffs.max()) > max(5 * 86400.0,
                                            4.0 * period):
                    return (f"gap {float(diffs.max()):.0f}s in "
                            f"{_safe_text(tf)} series (spliced history)")
        return None

    def _scale_error(self, frame) -> str | None:
        """Wrong-instrument scale verdict (feed5a audit): the
        latest close vs the last accepted tick mid.  Spacing/
        freshness cannot see EURUSD-priced bars wearing gold's
        name; a >10x ratio is a foreign series (or a corrupt
        reference tick), fail-closed either way.  No known tick
        (never connected/polled) = abstain, never guess."""
        mid = _fin(getattr(self, "_last_tick_mid", None))
        if mid is None or mid <= 0 or frame is None \
                or len(frame) == 0:
            return None
        if type(frame) is not pd.DataFrame:
            return "bar scale unreadable (frame subclass)"
        try:
            close = _fin(frame["close"].iloc[-1])
            # Median too (feed6r audit): a foreign-scale head
            # spliced to a gold tail passed the latest-close
            # check and warmed the zone book on EURUSD bars.
            median = _fin(frame["close"].median())
        except Exception:  # noqa: BLE001 - shape floor judges
            return None
        for label, value in (("latest", close),
                             ("median", median)):
            if value is None or value <= 0:
                continue
            ratio = value / mid
            if ratio > _MAX_SCALE_RATIO \
                    or ratio < 1.0 / _MAX_SCALE_RATIO:
                return (f"bar scale {label} {value:g} vs tick "
                        f"mid {mid:g} ({ratio:.3g}x — wrong "
                        "instrument?)")
        return None

    def _note_tf_ok(self, tf: str, frame) -> None:
        self._tf_last_ok[tf] = time.monotonic()
        if frame is not None and len(frame):
            self._tf_last_bar[tf] = frame.index[-1]
        self._tf_errors.pop(tf, None)
        self._cursor_errors.pop(tf, None)

    def bars_for(self, symbol: str, tf: str, count: int, *,
                 warn_short: bool = True,
                 _feed_symbol_expected=None,
                 progress=None, chunk_size=None) -> pd.DataFrame:
        """Latest ``count`` bars for an arbitrary symbol (e.g. DXY)
        — same contract as :meth:`bars` (forming bar included).

        The symbol is selected first (best-effort): a symbol the
        terminal has never selected cannot be fetched.  A failed
        select raises MT5Unavailable with a clear message instead
        of returning a frame for the wrong symbol.

        ``warn_short``: the "terminal returned fewer bars" warning
        belongs to WARM START (a thin zone book is a data outage).
        Routine refreshes (``fetch_new_all``) only need bars since
        the cursor — a short fetch there is expected and harmless,
        so they pass ``warn_short=False`` instead of logging a
        scary warning on every refresh.

        ``chunk_size`` (warmup): fetch in ``copy_rates_from_pos``
        slices, publishing ``warmup_<TF>`` progress before every
        native call — chunk i/n, position, attempt — so a slow
        terminal history sync is visible and bounded per chunk,
        never one silent call the parent kills unnamed.
        """
        if self._is_shutdown():
            raise MT5Unavailable("MT5 feed shut down")
        mt5 = self._lib()
        symbol = _plain_str(symbol)
        if not symbol or not symbol.strip() \
                or _junk_symbol_text(symbol):
            raise MT5Unavailable(
                f"invalid symbol {_safe_repr(symbol)}")
        count_i = _exact_int(count)
        if count_i is None or not 1 <= count_i <= 100000:
            raise MT5Unavailable(
                f"invalid bar count {_safe_repr(count)}")
        count = count_i
        offset0 = self._offset_seconds()
        _emit_progress(progress, f"warmup_{tf}",
                       f"symbol_select {symbol}")
        try:
            selected = mt5.symbol_select(symbol, True) is True
        except Exception as exc:
            raise MT5Unavailable(
                f"symbol_select({_safe_text(symbol)}) raised: "
                    f"{_safe_text(exc)}") from exc
        self._check_bar_identity(_feed_symbol_expected, offset0)
        if not selected:
            raise MT5Unavailable(
                f"symbol_select({_safe_text(symbol)}) failed — "
                "the broker does not "
                "carry that symbol (check GS_DXY_SYMBOL)")
        retries = _exact_int(
            _cfg_attr(self.cfg, "max_fetch_retries"))
        retries = retries if retries is not None \
            and 1 <= retries <= 20 else 3
        chunk_i = _exact_int(chunk_size)
        chunk = chunk_i if chunk_i is not None \
            and 1 <= chunk_i <= count else count
        # Oldest chunk first: (start_pos, n) slices covering
        # the latest ``count`` bars.
        plan = []
        pos = count
        while pos > 0:
            n = min(chunk, pos)
            plan.append((pos - n, n))
            pos -= n

        def _fetch_slice(start_pos, n, label):
            last_err: object = None
            for attempt in range(1, retries + 1):
                self._check_bar_identity(
                    _feed_symbol_expected, offset0)
                _emit_progress(
                    progress, f"warmup_{tf}",
                    f"copy_rates {label} pos={start_pos} "
                    f"bars={n} attempt {attempt}/{retries}")
                _t0 = time.monotonic()
                try:
                    rates = mt5.copy_rates_from_pos(
                        symbol, self._tf_const(tf),
                        start_pos, n)
                except Exception as exc:  # noqa: BLE001
                    rates = None
                    last_err = \
                        f"copy_rates raised: {_safe_text(exc)}"
                _elapsed = time.monotonic() - _t0
                if _elapsed > 20.0:
                    _log.warning(
                        "MT5 %s %s copy_rates %s took %.1fs "
                        "(%d bars) — terminal history sync "
                        "is slow on this TF",
                        symbol, tf, label, _elapsed, n)
                if rates is not None \
                        and _broker_rows(rates) is None:
                    last_err = (f"copy_rates junk return: "
                                f"{type(rates).__name__}")
                    rates = None
                if rates is not None \
                        and len(rates) > _MAX_RATES_ROWS:
                    last_err = (f"copy_rates over-return: "
                                f"{len(rates)} bars > "
                                f"{_MAX_RATES_ROWS} cap")
                    rates = None
                if rates is not None and len(rates) > 0:
                    frame = self._frame(
                        rates, expected_symbol=symbol)
                    self._check_bar_identity(
                        _feed_symbol_expected, offset0)
                    if len(frame) > n:
                        frame = frame.tail(n)
                    if len(frame) == 0:
                        last_err = \
                            "all bars corrupt (cleaned empty)"
                    else:
                        _emit_progress(
                            progress, f"warmup_{tf}",
                            f"copy_rates {label} done "
                            f"{len(frame)} bars "
                            f"in {_elapsed:.1f}s")
                        return frame
                if (rates is None and last_err is None) or \
                        (rates is not None and len(rates) == 0):
                    try:
                        last_err = mt5.last_error()
                    except Exception:  # noqa: BLE001
                        last_err = "last_error() failed"
                if attempt < retries:
                    _emit_progress(
                        progress, f"warmup_{tf}",
                        f"copy_rates {label} retry_wait "
                        f"attempt {attempt}/{retries}: "
                        f"{_safe_text(last_err)}")
                    time.sleep(min(
                        0.5 * (2 ** (attempt - 1)), 30.0))
            raise MT5Unavailable(
                f"copy_rates_from_pos({_safe_text(symbol)} "
                f"{_safe_text(tf)}) failed: "
                f"{_safe_text(last_err)}")

        frames = []
        for i, (start_pos, n) in enumerate(plan, 1):
            label = f"chunk {i}/{len(plan)}" \
                if len(plan) > 1 else "full"
            try:
                frame = _fetch_slice(start_pos, n, label)
            except MT5Unavailable:
                if frames and start_pos > 0:
                    # Older slice unavailable but newer bars
                    # in hand: short history, named below —
                    # never lose the whole TF to its tail.
                    break
                raise
            frames.append(frame)
            if len(frame) < n and start_pos > 0:
                break  # history boundary reached
        if len(frames) == 1:
            frame = frames[0]
        else:
            frame = pd.concat(frames).sort_index()
            frame = frame[~frame.index.duplicated(keep="last")]
        if len(frame) > count:
            frame = frame.tail(count)
        if len(frame) < count and warn_short:
            _log.warning(
                "MT5 %s %s: terminal returned %d bars, "
                "requested %d — short history, zone book "
                "will be thinner than 3 years",
                symbol, tf, len(frame), count)
        return frame

    def bars(self, tf: str, count: int, *, warn_short: bool = True,
             progress=None, chunk_size=None) -> pd.DataFrame:
        """Latest ``count`` closed+forming bars for ``tf`` (UTC index).

        Retries with the old bots' backoff (0.5 * 2**(attempt-1)).
        Callers trade on closed bars only — the last row is the
        still-forming bar, exactly like the OANDA feed's contract.
        ``warn_short``: see :meth:`bars_for` — warm start warns,
        routine refresh does not.
        """
        symbol = self._feed_symbol()
        if symbol is None:
            raise MT5Unavailable(
                "invalid feed symbol "
                f"{_safe_repr(_plain_str(_cfg_attr(self.cfg, 'symbol')))}")
        return self.bars_for(
            symbol, tf, count, warn_short=warn_short,
            _feed_symbol_expected=symbol,
            progress=progress, chunk_size=chunk_size)

    def bars_range(self, tf: str, start: datetime, end: datetime,
                   progress=None) -> pd.DataFrame:
        """Bars with opens in [``start``, ``end``) via copy_rates_range.

        The range fetch ``bars()`` cannot do (it returns the latest
        N bars) — the /export_all command streams a date range in
        monthly chunks through this.  Forming bar included at the
        live edge, exactly like ``bars()``; callers drop it with
        ``_closed_only``.  Some terminal builds return nothing for
        tz-aware UTC datetimes, so an empty first call retries
        once with tz-naive datetimes (server-time interpretation)
        — the backtest fetch's proven pattern.  An empty frame
        (with the OHLC columns) when the terminal has no bars in
        the window.
        """
        symbol = self._feed_symbol()
        if symbol is None:
            raise MT5Unavailable(
                "invalid feed symbol "
                f"{_safe_repr(_plain_str(_cfg_attr(self.cfg, 'symbol')))}")
        return self.bars_range_for(
            symbol, tf, start, end,
            _feed_symbol_expected=symbol, progress=progress)

    def bars_range_for(self, symbol: str, tf: str, start: datetime,
                       end: datetime, *,
                       _feed_symbol_expected=None,
                       progress=None) -> pd.DataFrame:
        """``bars_range`` for an arbitrary symbol (the /export_fx
        route: majors + crosses + gold off the owner's terminal).

        The symbol is selected first, exactly like ``bars_for``: a
        symbol the terminal has never selected cannot be fetched,
        and a failed select raises MT5Unavailable naming the
        symbol instead of silently returning another symbol's bars
        or an empty frame that looks like short history.
        """
        if self._is_shutdown():
            raise MT5Unavailable("MT5 feed shut down")
        mt5 = self._lib()
        symbol = _plain_str(symbol)
        if not symbol or not symbol.strip() \
                or _junk_symbol_text(symbol):
            raise MT5Unavailable(
                f"invalid symbol {_safe_repr(symbol)}")
        start, end = _aware_utc(start), _aware_utc(end)
        if start is None or end is None:
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))
        if end <= start:
            # An inverted window is an empty window, never a
            # terminal call with garbage datetimes.
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))
        # Bounded window (feed4a audit): a decade of H1 in one
        # call is an unbounded terminal/memory load; exporters
        # chunk monthly, backfills chunk in fetch_new_all.
        tf = self._plain_tf(tf)
        period_s = _TF_PERIOD_S.get(tf) if tf else None
        if period_s is None:
            raise MT5Unavailable(
                f"invalid timeframe {_safe_repr(tf)}")
        expected = (end - start).total_seconds() / period_s
        if expected > _MAX_RANGE_BARS \
                or (end - start).days > 50 * 366:
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) window too "
                f"large: ~{expected:.0f} bars > "
                f"{_MAX_RANGE_BARS} cap — chunk the range")
        offset0 = self._offset_seconds()
        try:
            selected = mt5.symbol_select(symbol, True) is True
        except Exception as exc:
            raise MT5Unavailable(
                f"symbol_select({_safe_text(symbol)}) raised: "
                    f"{_safe_text(exc)}") from exc
        self._check_bar_identity(_feed_symbol_expected, offset0)
        if not selected:
            raise MT5Unavailable(
                f"symbol_select({_safe_text(symbol)}) failed — the broker does "
                f"not carry that symbol")
        _emit_progress(progress, f"warmup_{tf}",
                       f"copy_rates_range delta {symbol} "
                       f"{start.isoformat()}..{end.isoformat()}")
        try:
            rates = mt5.copy_rates_range(symbol,
                                         self._tf_const(tf),
                                         start, end)
        except Exception as exc:
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) raised: {_safe_text(exc)}"
            ) from exc
        self._check_bar_identity(_feed_symbol_expected, offset0)
        if rates is not None and _broker_rows(rates) is None:
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) junk return: "
                f"{type(rates).__name__}")
        if rates is None or len(rates) == 0:
            naive_start = start.replace(tzinfo=None)
            naive_end = end.replace(tzinfo=None)
            _emit_progress(progress, f"warmup_{tf}",
                           "copy_rates_range delta naive retry")
            try:
                rates = mt5.copy_rates_range(symbol,
                                             self._tf_const(tf),
                                             naive_start, naive_end)
            except Exception as exc:
                raise MT5Unavailable(
                    f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) raised: "
                    f"{_safe_text(exc)}") from exc
        self._check_bar_identity(_feed_symbol_expected, offset0)
        if rates is not None and _broker_rows(rates) is None:
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) junk return: "
                f"{type(rates).__name__}")
        if rates is None or len(rates) == 0:
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))
        if len(rates) > _MAX_RANGE_BARS + 2:
            # Over-return cap (feed4a): refuse before building
            # an unbounded frame from a corrupt terminal reply.
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) over-return: "
                f"{len(rates)} bars > {_MAX_RANGE_BARS} cap")
        frame = self._frame(rates, expected_symbol=symbol)
        self._check_bar_identity(_feed_symbol_expected, offset0)
        # The naive-datetime retry is read by the terminal in
        # SERVER time: without a window filter it leaks bars from
        # outside [start, end) into export chunks / backfills
        # (feed lane 2026-12-12).  Opens are UTC here, so is the
        # window.
        lo = pd.Timestamp(start)
        hi = pd.Timestamp(end)
        if lo.tzinfo is None:
            lo = lo.tz_localize("UTC")
        if hi.tzinfo is None:
            hi = hi.tz_localize("UTC")
        if len(frame) == 0:
            # All-corrupt reply (feed6b audit): the terminal
            # answered and nothing in it was a bar — loud,
            # never the empty success a genuinely empty reply
            # returns above.  (All-outside-window stays the
            # established empty window below.)
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) all rows "
                "corrupt")
        frame = frame[(frame.index >= lo) & (frame.index < hi)]
        grid = self._grid_error(tf, frame)
        if grid is not None:
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) {grid}")
        if len(frame) >= 2 and tf != "MN1":
            _thin = frame.index.to_series().diff() \
                .dt.total_seconds().dropna()
            if bool((_thin < period_s - 1.0).any()):
                raise MT5Unavailable(
                    f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) sub-{_safe_text(tf)} "
                    "bar spacing (off-grid)")
        if len(frame) >= 3 and tf != "MN1":
            # Wrong-clock range (feed6b audit): H4-spaced bars
            # served as an H1 range.  Sub-period spacing is a
            # finer TF; a regular coarser grid with no
            # period-spaced diff is a coarser TF.  A sparse
            # honest range keeps period diffs beside its gaps.
            diffs = frame.index.to_series().diff() \
                .dt.total_seconds().dropna()
            if bool((diffs < period_s - 1.0).any()) or (
                    float(diffs.median()) > period_s and (
                        bool((diffs == diffs.iloc[0]).all())
                        or float(diffs.min()) > period_s)):
                raise MT5Unavailable(
                    f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) spacing "
                    f"{float(diffs.median()):.0f}s is not {_safe_text(tf)} "
                    f"({period_s:.0f}s) — wrong series")
        if len(frame) > expected + 2:
            # More distinct opens inside the window than the
            # timeframe can hold: wrong-clock bars, not a
            # denser truth (feed4a over-return).
            raise MT5Unavailable(
                f"copy_rates_range({_safe_text(symbol)} {_safe_text(tf)}) over-return: "
                f"{len(frame)} bars in a ~{expected:.0f}-bar "
                "window")
        return frame

    def symbol_point_digits(self, symbol: str) -> tuple[float, int]:
        """Measured (point, digits) for ``symbol`` from symbol_info.

        Spread is reported in points and a point is per-symbol
        (gold 0.001, EURUSD 0.00001, USDJPY 0.001) — the export
        manifest carries these measured values so spread converts
        honestly downstream, never from an assumed pip size.
        Raises MT5Unavailable naming the symbol when the terminal
        does not carry it.
        """
        if self._is_dead():
            raise MT5Unavailable("MT5 feed shut down")
        mt5 = self._lib()
        symbol = _plain_str(symbol)
        if not symbol or not symbol.strip() \
                or _junk_symbol_text(symbol):
            raise MT5Unavailable(
                f"invalid symbol {_safe_repr(symbol)}")
        try:
            selected = mt5.symbol_select(symbol, True) is True
            info = mt5.symbol_info(symbol) if selected else None
        except Exception as exc:
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) raised: "
                + _safe_text(exc)) from exc
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during symbol read")
        if not selected:
            raise MT5Unavailable(
                f"symbol_select({_safe_text(symbol)}) failed — "
                "the broker does not carry that symbol")
        if info is None:
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) "
                "returned nothing")
        _twin = _respelled_attr(info, {
            "name", "visible", "select", "trade_mode",
            "point", "digits", "trade_contract_size",
            "margin_initial"})
        if _twin is not None:
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) respelled "
                f"duplicate field {_safe_repr(_twin)} — "
                "ambiguous symbol")
        _raw_name = _attr(info, "name")
        _info_name = _plain_str(_raw_name) \
            if _raw_name is not None else None
        if _raw_name is not None and _info_name != symbol:
            # Another symbol's point/digits converting this
            # symbol's spread (data5b audit).
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) foreign "
                f"identity: {_safe_repr(_info_name)}")
        # inf/NaN point or junk digits poisoned the export
        # manifest's spread conversion silently.
        point = _fin(_attr(info, "point"))
        digits = _exact_int(_attr(info, "digits"))
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during symbol read")
        if point is None or not 0 < point <= 10.0 or digits is None \
                or not 0 <= digits <= 10:
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) corrupt "
                f"point/digits: {_safe_repr(point)}/"
                f"{_safe_repr(digits)}")
        # Point/digits consistency (feed4a audit): by MT5's
        # own definition point == 10^-digits; a mismatched
        # pair (0.001 with digits=2) converts every spread
        # in the export manifest by the wrong factor.
        if abs(point * (10.0 ** digits) - 1.0) > 1e-6:
            raise MT5Unavailable(
                f"symbol_info({_safe_text(symbol)}) "
                f"point/digits mismatch: point={_safe_repr(point)} "
                f"digits={_safe_repr(digits)}")
        return point, digits

    def warm_tfs(self) -> tuple[str, ...]:
        """The warmup TF roster, deduped: hierarchy legs +
        auxiliary (M1) + macro (W1/MN1).  The same list
        :meth:`warm_start_all` fetches, exposed so the runner can
        warm one TF at a time with progress instead of one black
        box."""
        # Re-sanitized at use: mutated granularities="H1"
        # iterated as TFs 'H' and '1' (feed3 audit).
        return tuple(dict.fromkeys(
            _tf_tuple(_cfg_attr(self.cfg, "granularities"),
                      STACK_TFS)
            + _tf_tuple(_cfg_attr(self.cfg, "auxiliary_tfs"))
            + _tf_tuple(_cfg_attr(self.cfg, "macro_tfs"),
                        ("W1", "MN1"))))

    # ------------------------------------------------------- warmup cache
    def _warmup_cache_paths(self, tf: str):
        """(csv, sidecar) for one TF's warmup cache, or (None, None)
        when no cache dir is configured.  Symbol/TF are
        sanitized AND the resolved path confined to the cache
        dir: symbol="../escape" wrote outside it (feed3)."""
        cache_dir = _plain_str(
            _cfg_attr(self.cfg, "warmup_cache_dir"))
        # Plain symbol for the confined path name (sanitized
        # below); provenance checks on load/save still refuse
        # a non-feed symbol's cache.
        symbol = _plain_str(_cfg_attr(self.cfg, "symbol")) or "x"
        if not cache_dir \
                or not self._cache_dir_usable(cache_dir):
            return None, None

        def _safe(part):
            text = re.sub(r"[^A-Za-z0-9._-]", "_", str(part))
            return text.strip(".") or "x"
        base = os.path.join(
            cache_dir,
            f"{_safe(symbol)}_{_safe(tf)}")
        try:
            root = os.path.realpath(cache_dir)
            for path in (base + ".csv", base + ".json"):
                if os.path.commonpath(
                        [root, os.path.realpath(path)]) != root:
                    return None, None
        except (OSError, ValueError):
            return None, None
        return base + ".csv", base + ".json"

    def _load_warmup_cache(self, tf: str):
        """Cached warmup frame for ``tf``, or None when there is no
        usable cache.  Validity is proven, never assumed (resume
        lane): config identity (symbol / tf / warm_bars / server),
        the csv+sidecar pair describing the SAME frame (rows +
        last_bar — a crash between the two replaces tears the
        pair), required OHLC columns, the live-fetch bar floor,
        and a last bar that is not in the future.  Anything else
        is a full fetch."""
        csv_path, sidecar = self._warmup_cache_paths(tf)
        if csv_path is None or not _regular_file(csv_path) \
                or not _regular_file(sidecar):
            return None
        try:
            # Size bounds before reading (feed5a audit): a
            # poisoned cache file was parsed whole before the
            # rows/content checks could refuse it.
            if os.path.getsize(csv_path) > _MAX_CACHE_CSV_BYTES \
                    or os.path.getsize(sidecar) \
                    > _MAX_STATE_JSON_BYTES:
                return None
            with open(sidecar, "r", encoding="utf-8-sig") as f:
                meta = _strict_json_load(f)
            if not isinstance(meta, dict):
                return None
            # Respelled sidecar keys beside canonical proof
            # (feed9a audit) and bool dress (login=True read
            # as measured login 1) are ambiguous provenance.
            if _respelled_key(dict.keys(meta), {
                    "symbol", "tf", "warm_bars", "server",
                    "login", "utc_offset", "content_key",
                    "rows", "last_bar", "saved_at"}) is not None:
                return None
            if meta.get("symbol") != self._feed_symbol() \
                    or meta.get("tf") != tf \
                    or _exact_int(meta.get("warm_bars")) \
                    != _warm_map(self.cfg).get(tf, 2000):
                return None
            _saved = meta.get("saved_at")
            _saved_ts = None
            if _saved is not None:
                if _plain_str(_saved) is None:
                    return None
                _saved_ts = pd.Timestamp(_saved)
                if pd.isna(_saved_ts) or _saved_ts > \
                        pd.Timestamp.now(tz="UTC") \
                        + pd.Timedelta(seconds=_FUTURE_SKEW_S):
                    return None
            # Provenance: bars from another broker/server are a
            # different price history under the same symbol name.
            # A configured server with no recorded provenance is
            # unknown provenance — refuse once, re-save proven.
            _cfg_server = _plain_str(
                _cfg_attr(self.cfg, "server"))
            if _cfg_server and meta.get("server") != _cfg_server:
                return None
            # Measured identity: another account/broker/offset
            # under the same symbol name is a different history.
            # Meta lacking identity/content proof is refused
            # once and re-saved proven.
            if self._measured_login \
                    and _exact_int(meta.get("login")) \
                    != self._measured_login:
                return None
            if self._measured_server \
                    and meta.get("server") != self._measured_server:
                return None
            if self._offset_calibrated and (
                    self._offset_seconds() is None
                    or _fin(meta.get("utc_offset"))
                    != self._offset_seconds()):
                return None
            if not meta.get("content_key") \
                    or meta.get("rows") is None \
                    or not meta.get("last_bar"):
                return None
            df = pd.read_csv(csv_path, index_col=0, parse_dates=True)
            if len(df) == 0:
                return None
            # CSV twins (feed9a audit): a respelled Close or
            # pandas-mangled duplicate close.1 beside close
            # was ignored while the canonical column served.
            if _column_twin(df, {
                    "open", "high", "low", "close", "volume",
                    "tick_volume", "real_volume", "spread",
                    "symbol", "bid", "ask", "mid",
                    "last"}) is not None or any(
                    isinstance(col, str) and re.fullmatch(
                        r"(open|high|low|close|volume|"
                        r"real_volume|spread)\.\d+", col)
                    for col in df.columns):
                return None
            if not {"open", "high", "low", "close"} <= set(df.columns):
                return None
            for col in ("volume", "real_volume", "spread"):
                if col not in df.columns:
                    df[col] = 0
            df = df[["open", "high", "low", "close", "volume",
                     "real_volume", "spread"]].copy()
            for col in df.columns:
                df[col] = _numeric_series(df[col])
            df.index = pd.DatetimeIndex(df.index, tz="UTC")
            if df.index.hasnans:
                return None
            if _exact_int(meta["rows"]) != len(df):
                return None
            df = self._clean_bars(df)
            if len(df) == 0:
                return None
            # Interior tamper / wrong spacing / holes / thin
            # depth all served before: content hash, TF spacing,
            # bounded gaps, depth floor.
            from ..frame_identity import frame_content_key
            if frame_content_key(df) != meta.get("content_key"):
                return None
            want = _warm_map(self.cfg).get(tf, 2000)
            if len(df) < min(want, max(100, want // 2)):
                return None
            # Off-grid / foreign-scale cache (feed8a audit):
            # spacing+content checks passed a :37-stamped or
            # EURUSD-scale cache as warmup truth.
            if self._grid_error(tf, df) is not None \
                    or self._scale_error(df) is not None:
                return None
            if len(df) > 2 and tf in TF_MINUTES:
                diffs = df.index.to_series().diff().dt.total_seconds()
                period = TF_MINUTES[tf] * 60.0
                if float(diffs.median()) != period:
                    return None
                if float(diffs.max()) > max(4 * 86400.0,
                                            3.0 * period):
                    return None
            last_ts = pd.Timestamp(meta["last_bar"])
            if last_ts.tzinfo is None:
                last_ts = last_ts.tz_localize("UTC")
            if last_ts != df.index[-1]:
                return None
            if _saved_ts is not None:
                _saved_aware = _saved_ts if _saved_ts.tzinfo \
                    else _saved_ts.tz_localize("UTC")
                # Saved long before its own last bar: the
                # pair was assembled, not written by a warmup.
                if _saved_aware < last_ts - pd.Timedelta(days=2):
                    return None
            tol = timedelta(minutes=min(
                float(TF_MINUTES.get(tf, 60.0)), 15.0))
            if df.index[-1] > datetime.now(timezone.utc) + tol:
                return None
            return df
        except Exception:  # noqa: BLE001 - a bad cache is a full fetch
            return None

    def _save_warmup_cache(self, tf: str, frame) -> None:
        """Write one TF's warmup frame to the disk cache, atomically
        (temp file + os.replace) so an interrupted warmup never
        leaves a half-written cache behind.  Best-effort: a cache
        write failure must never break the warmup itself."""
        import json

        csv_path, sidecar = self._warmup_cache_paths(tf)
        if csv_path is None or type(frame) is not pd.DataFrame \
                or len(frame) == 0:
            return
        if self._plain_tf(tf) is not None and (
                self._grid_error(tf, frame) is not None
                or self._scale_error(frame) is not None
                or _column_twin(frame, {
                    "open", "high", "low", "close", "volume",
                    "tick_volume", "real_volume", "spread",
                    "symbol", "bid", "ask", "mid",
                    "last"}) is not None):
            return  # never bank off-grid/foreign cache truth
        try:
            import tempfile
            os.makedirs(os.path.dirname(csv_path), exist_ok=True)
            # mkstemp tmp names (feed6b audit): the predictable
            # pid tmp could be a planted symlink written
            # through; fsync before the replace so a crash
            # cannot leave a torn csv under a fresh sidecar
            # (the pair check then refuses it).
            fd, tmp_csv = tempfile.mkstemp(
                dir=os.path.dirname(csv_path),
                prefix=os.path.basename(csv_path) + ".",
                suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8",
                           newline="") as f:
                frame.to_csv(f)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(tmp_csv, csv_path)
            meta = {"symbol": self._feed_symbol(), "tf": tf,
                    "warm_bars": _warm_map(self.cfg).get(tf, 2000),
                    "server": self._measured_server
                    or _plain_str(_cfg_attr(self.cfg, "server")),
                    "login": self._measured_login,
                    "utc_offset": self._offset_seconds()
                    if self._offset_calibrated else None,
                    # Key of the CSV-roundtripped frame: float
                    # repr loss in csv changed the hash, so a
                    # key of the live frame never matched load.
                    "content_key": self._cache_content_key(frame),
                    "rows": len(frame),
                    "last_bar": str(frame.index[-1]),
                    "saved_at": datetime.now(timezone.utc).isoformat()}
            fd, tmp_json = tempfile.mkstemp(
                dir=os.path.dirname(sidecar),
                prefix=os.path.basename(sidecar) + ".",
                suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(meta, f)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(tmp_json, sidecar)
        except Exception:  # noqa: BLE001 - cache is best-effort
            _log.debug("warmup cache save failed for %s", tf,
                       exc_info=True)

    def _cache_content_key(self, frame):
        try:
            import io
            buf = io.StringIO()
            frame.to_csv(buf)
            buf.seek(0)
            df = pd.read_csv(buf, index_col=0, parse_dates=True)
            for col in ("volume", "real_volume", "spread"):
                if col not in df.columns:
                    df[col] = 0
            df = df[["open", "high", "low", "close", "volume",
                     "real_volume", "spread"]].copy()
            for col in df.columns:
                df[col] = _numeric_series(df[col])
            df.index = pd.DatetimeIndex(df.index, tz="UTC")
            df = self._clean_bars(df)
            from ..frame_identity import frame_content_key
            return frame_content_key(df)
        except Exception:  # noqa: BLE001 - no key, cache refused
            return None

    def _warm_verdict(self, tf: str, frame, want: int,
                      now: datetime):
        """(error, fatal) for a warmup frame (feed4a audit):
        stale/wrong-spacing/near-empty warmups are fail-closed
        (fatal); a merely short history is served degraded
        with the error named, never healthy.  The depth floor
        mirrors the warmup-cache floor."""
        shape = self._frame_shape_error(tf, frame, now)
        if shape is not None:
            return f"warmup {shape}", True
        scale = self._scale_error(frame)
        if scale is not None:
            return f"warmup {scale}", True
        floor = min(want, max(100, want // 2))
        if len(frame) < floor:
            return (f"short warmup depth {len(frame)}/{want}",
                    len(frame) < min(20, want))
        return None, False

    def warm_one(self, tf: str, progress=None) -> pd.DataFrame:
        """One TF's warmup bars (closed-only), with the disk cache.

        With a cache dir configured: load the cached frame and fetch
        only the bars since its last bar (``bars_range``), then merge
        (dedup + sort) and trim to the ``warm_bars`` tail.  Without a
        cache, or when the cache is missing/corrupt/stale, do the
        full fetch (``bars``).  The returned frame is identical in
        shape either way — closed bars only, newest last.
        """
        now = datetime.now(timezone.utc)
        empty = pd.DataFrame(
            columns=["open", "high", "low", "close", "volume",
                     "real_volume", "spread"],
            index=pd.DatetimeIndex([], tz="UTC", name="_ts"))
        plain_tf = self._plain_tf(tf)
        if plain_tf is None:
            # Junk/whitespace TF (feed8a audit) vanished
            # silently and poll stayed healthy.
            key = (_plain_str(tf) or "").strip() \
                or repr(tf)[:64]
            self._warm_errors[key] = \
                f"unknown timeframe {_safe_repr(tf)}"[:128]
            return empty
        tf = plain_tf
        self._tf_attempted.add(tf)
        symbol0 = self._feed_symbol()
        if self._is_shutdown():
            # Shutdown warm (feed8a audit) served the disk
            # cache as a live warmup.
            self._warm_errors[tf] = \
                "warmup refused: feed shut down"
            return empty
        want = _exact_int(_warm_map(self.cfg).get(tf, 2000))
        want = want if want is not None and 1 <= want <= 100000 \
            else 2000
        if self._offset_source == "tick":
            self._persist_offset()
        elif not self._offset_calibrated:
            self._load_persisted_offset()
        _emit_progress(progress, f"warmup_{tf}",
                       "cache_load")
        cached = self._load_warmup_cache(tf)
        _emit_progress(
            progress, f"warmup_{tf}",
            f"cache {'hit ' + str(len(cached)) + ' bars' if cached is not None else 'miss'}")

        def _cache_servable() -> bool:
            # Fallback cache must re-earn the warm verdict
            # (feed8a audit): a scale-fatal live fetch fell
            # back to the same foreign-scale cache unchecked,
            # and a shutdown/symbol flip mid-fetch served it.
            if cached is None or self._is_shutdown() \
                    or self._feed_symbol() != symbol0:
                return False
            if now - cached.index[-1].to_pydatetime() \
                    > self._freshness_allowance(tf, now):
                return False
            _err, _fatal = self._warm_verdict(
                tf, cached.tail(want), want, now)
            return not _fatal

        if cached is not None:
            # No newer CLOSED bar can exist yet (cached last
            # open + two periods still ahead; MN1 by calendar):
            # serve the cache with NO native call — a restart
            # minutes later resumes instantly instead of
            # re-entering a slow copy_rates_range delta sync.
            _last = cached.index[-1]
            if tf == "MN1":
                _next_closed = _last + pd.DateOffset(months=2)
            else:
                _next_closed = _last + pd.Timedelta(
                    seconds=2 * _TF_PERIOD_S.get(tf, 3600.0))
            if pd.Timestamp(now) < _next_closed \
                    and not self._is_shutdown() \
                    and self._feed_symbol() == symbol0:
                _err, _fatal = self._warm_verdict(
                    tf, cached.tail(want), want, now)
                if not _fatal:
                    if _err is not None:
                        self._warm_errors[tf] = _err
                    else:
                        self._warm_errors.pop(tf, None)
                    _emit_progress(
                        progress, f"warmup_{tf}",
                        f"cache_hit no new closed bar "
                        f"({len(cached.tail(want))} bars)")
                    self._note_tf_ok(tf, cached.tail(want))
                    return cached.tail(want)
            try:
                _emit_progress(progress, f"warmup_{tf}",
                               "delta_fetch")
                delta = self._closed_only(
                    self.bars_range(tf, cached.index[-1], now,
                                    progress=progress), tf, now)
                if delta is not None and len(delta):
                    merged = pd.concat([cached, delta])
                    merged = merged.sort_index()
                    # Weld overlap: the later fetch supersedes
                    # the cached print at a shared open
                    # (feed6b audit); divergent duplicates
                    # within one reply stay absent in clean.
                    merged = merged[
                        ~merged.index.duplicated(keep="last")]
                    # Seam continuity (feed5a audit): delta bars
                    # are cleaned within the delta alone, so a
                    # jump print at the seam replaced the cached
                    # close, served healthy and was re-saved as
                    # cache truth.  The merged series re-earns
                    # the shared floor whole.
                    merged = self._clean_bars(merged)
                    # Continuity + freshness of the MERGED frame:
                    # a 30d-old cache + same-bar delta, and a
                    # 2d hole, both served and re-saved before.
                    period = float(TF_MINUTES.get(tf, 60.0)) * 60.0
                    if len(merged) > 2:
                        gaps = merged.index.to_series().diff() \
                            .dt.total_seconds()
                        if float(gaps.max()) > max(4 * 86400.0,
                                                   3.0 * period):
                            raise ValueError(
                                f"warmup merge {_safe_text(tf)} hole "
                                f"{float(gaps.max()):.0f}s")
                    if now - merged.index[-1].to_pydatetime() \
                            > self._freshness_allowance(tf, now):
                        raise ValueError(
                            f"warmup merge {_safe_text(tf)} stale last bar "
                            f"{merged.index[-1]}")
                else:
                    # Empty delta over a window that INCLUDES the
                    # cached last bar: fresh cache = weekend/closed
                    # market, serve it.  Stale cache = the broker
                    # no longer has that history (other server /
                    # retention) — serving it silently warms the
                    # engine on a dead frame.  Full fetch instead.
                    if now - cached.index[-1].to_pydatetime() \
                            > self._freshness_allowance(tf, now):
                        raise ValueError(
                            f"warmup cache {_safe_text(tf)} stale: last bar "
                            f"{cached.index[-1]} and empty delta")
                    merged = cached
                merged = merged.tail(want)
                if self._is_shutdown() \
                        or self._feed_symbol() != symbol0:
                    raise ValueError(
                        "warmup identity changed during fetch")
                error, fatal = self._warm_verdict(
                    tf, merged, want, now)
                if fatal:
                    raise ValueError(
                        f"warmup cache {_safe_text(tf)} refused: "
                                f"{_safe_text(error)}")
                if error is not None:
                    self._warm_errors[tf] = error
                else:
                    self._warm_errors.pop(tf, None)
                # Cache non-fatal (short-depth) frames too:
                # MN1/W1 terminals returning fewer than want
                # were never banked, so every restart paid
                # the full slow fetch again.
                _emit_progress(progress, f"warmup_{tf}",
                               "cache_save")
                self._save_warmup_cache(tf, merged)
                _emit_progress(
                    progress, f"warmup_{tf}",
                    f"done {len(merged)} bars (cached+delta)")
                self._note_tf_ok(tf, merged)
                return merged
            except Exception:  # noqa: BLE001 - fall back to full fetch
                _log.debug("warmup cache delta failed for %s", tf,
                           exc_info=True)
        try:
            _emit_progress(progress, f"warmup_{tf}",
                           f"full_fetch {want} bars chunked")
            frame = self._closed_only(
                self.bars(tf, want, progress=progress,
                          chunk_size=_WARM_CHUNK_BARS), tf, now)
        except Exception as exc:  # noqa: BLE001 - one TF, not startup
            # A single TF the terminal cannot serve yet (history
            # still syncing after a cold terminal start:
            # copy_rates returns None/empty, or the call raises)
            # must not kill the whole engine start.  The runner
            # already owns the empty-TF shape — TF absent from
            # the stack, routes on that clock down, recovered on
            # its first close — but bars() raising made that
            # recovery unreachable (2026-12-13 startup sim).
            # H1 empty still refuses startup in the runner.
            # A usable cache beats an empty frame.
            fresh_cache = _cache_servable()
            self._warm_errors[tf] = f"warmup fetch failed: {_safe_text(exc)}"
            _log.warning(
                "MT5 warmup %s fetch failed (%s: %s) — %s",
                tf, type(exc).__name__, exc,
                "serving warmup cache" if fresh_cache
                else "TF absent until first close recovers it")
            if fresh_cache:
                served = cached.tail(want)
                self._tf_last_bar[tf] = served.index[-1]
                return served
            return empty
        error, fatal = self._warm_verdict(tf, frame, want, now)
        if fatal:
            # Stale / wrong-spacing / near-empty live warmup:
            # fail closed, named in poll_status, never cached
            # as truth (feed4a audit).
            self._warm_errors[tf] = error
            _log.warning("MT5 warmup %s refused: %s", tf, error)
            if _cache_servable():
                served = cached.tail(want)
                self._tf_last_bar[tf] = served.index[-1]
                return served
            return empty
        if self._is_shutdown() \
                or self._feed_symbol() != symbol0:
            self._warm_errors[tf] = \
                "warmup identity changed during fetch"
            return empty
        if error is not None:
            self._warm_errors[tf] = error
            _log.warning("MT5 warmup %s degraded: %s", tf, error)
        else:
            self._warm_errors.pop(tf, None)
        _emit_progress(progress, f"warmup_{tf}", "cache_save")
        self._save_warmup_cache(tf, frame)
        _emit_progress(progress, f"warmup_{tf}",
                       f"done {len(frame)} bars (fetched)")
        self._note_tf_ok(tf, frame)
        return frame

    @staticmethod
    def _warm_stale_after(tf: str) -> timedelta:
        """Per-TF warmup staleness: 4 days for every TF served a
        3-day-old M1 cache silently.  Intraday TFs get hours
        (a Monday full fetch is cheap and correct); macro TFs
        keep the weekend span."""
        tf = MT5Feed._plain_tf(tf)
        if tf in ("D1", "W1", "MN1"):
            return timedelta(days=4)
        minutes = TF_MINUTES.get(tf, 60.0) if tf else 60.0
        return max(timedelta(hours=12),
                   timedelta(minutes=3.0 * float(minutes)))

    def warm_start_all(self, progress=None,
                       stage_progress=None) -> dict[str, pd.DataFrame]:
        """Full CLOSED history per TF (forming bar dropped).

        The stack's forward-only cursor is keyed on bar opens: if the
        forming bar entered the stack, its later closed version
        (same open) would be rejected as a duplicate and the stack
        would keep the forming snapshot forever.  The OANDA feed
        avoids this with ``complete_only=True``; this method does
        the same.  Use :meth:`bars` for the raw frame (forming bar
        included) when you need it.

        ``progress`` (optional) is called per TF as
        ``progress(tf, n_bars, elapsed_s, cached)`` — the runner's
        per-TF loop uses :meth:`warm_one` directly, but backtest and
        other callers get the same per-TF visibility here.  One TF
        at a time (not a dict comprehension) so a slow TF is named,
        and so the disk cache can resume per TF.
        """
        import time as _time

        out: dict[str, pd.DataFrame] = {}
        for tf in self.warm_tfs():
            t0 = _time.perf_counter()
            csv_path, _ = self._warmup_cache_paths(tf)
            had_cache = bool(csv_path and os.path.exists(csv_path))
            frame = self.warm_one(tf, progress=stage_progress)
            out[tf] = frame
            if progress is not None:
                try:
                    progress(tf, len(frame), _time.perf_counter() - t0,
                             had_cache)
                except Exception:  # noqa: BLE001 - progress never breaks
                    _log.debug("warmup progress callback failed for %s",
                               tf, exc_info=True)
        return out

    def fetch_new_all(self, since_by_tf: dict | None = None, *,
                      tfs: tuple[str, ...] | list[str] | None = None
                      ) -> dict[str, pd.DataFrame]:
        """New CLOSED bars per TF (forming bar dropped — see above).

        Routine refresh: only bars since the cursor are needed, so
        a short fetch is expected and harmless — no short-history
        warning here (that warning belongs to warm start, where a
        thin history means a thin zone book).
        """
        if isinstance(since_by_tf, dict):
            _since_snapshot = _dict_snapshot(since_by_tf)
            if _since_snapshot is not None:
                since_by_tf = _since_snapshot
            else:  # dying cursors
                # A cursor container dying mid-read (feed7a
                # audit) crashed the refresh raw; no fetch
                # and poll stays not-ok until a sound roster.
                self._roster_error = (
                    "unreadable cursor map — no TFs refreshed")
                return {}
        else:
            since_by_tf = {}
        now = datetime.now(timezone.utc)
        out: dict[str, pd.DataFrame] = {}
        if tfs is not None:
            # tfs=123 TypeError'd; unhashable entries crashed
            # the attempted set.  Junk/empty roster = no TFs
            # refreshed and poll_status NOT ok until a valid
            # roster fetch succeeds (feed4a audit: it read
            # healthy forever).
            requested = _tf_tuple(tfs)
            if not requested:
                self._roster_error = (
                    f"junk/empty TF roster {_safe_repr(tfs)} — "
                    "no TFs refreshed")
                _log.warning("MT5 fetch_new_all junk tfs %r — "
                             "no TFs refreshed", tfs)
                return {}
            self._roster_error = None
        else:
            requested = self.warm_tfs()
        empty = pd.DataFrame(
            columns=["open", "high", "low", "close", "volume",
                     "real_volume", "spread"],
            index=pd.DatetimeIndex([], tz="UTC"))
        for tf in requested:
            self._tf_attempted.add(tf)
            if tf not in _TF_CONSTS:
                self._tf_errors[tf] = f"unknown timeframe {_safe_repr(tf)}"
                self._tf_last_ok.pop(tf, None)
                out[tf] = empty.copy()
                continue
            # Cursor validated BEFORE any fetch: an int cursor
            # (0) fabricated epoch and backfilled 1970->now; a
            # future cursor matched nothing, status ok forever.
            raw_since = since_by_tf.get(tf)
            since = None
            # NaT keeps the feed2 full-window recovery (the
            # loop's cursor is NaT exactly when its frame is
            # empty and it needs the window); every other
            # junk/future/int cursor is refused, named.
            if raw_since is pd.NaT:
                raw_since = None
            if raw_since is not None:
                if isinstance(raw_since, bool) or not isinstance(
                        raw_since, (datetime, str)) or (
                        isinstance(raw_since, str) and not re.match(
                            r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}"
                            r"[ T]\d{1,2}:\d{2}",
                            _plain_str(raw_since) or "")):
                    # Date-only cursor guessed midnight and a
                    # time-only cursor guessed today (feed8a/
                    # 9a audit, closed_bar_close parity).
                    since = "junk"
                else:
                    try:
                        _plain_since = _plain_dt(raw_since) \
                            if isinstance(raw_since, datetime) \
                            else _plain_str(raw_since)
                        if _plain_since is None:
                            raise ValueError("degenerate cursor")
                        since = pd.Timestamp(_plain_since)
                        if pd.isna(since):
                            since = "junk"
                        elif since.tzinfo is None:
                            since = since.tz_localize("UTC")
                    except Exception:  # noqa: BLE001
                        since = "junk"
                if since != "junk" and (
                        since < pd.Timestamp(
                            _EPOCH_FLOOR_S, unit="s", tz="UTC")
                        or since > pd.Timestamp(now)
                        + pd.Timedelta(seconds=_FUTURE_SKEW_S)):
                    since = "junk"
                if since == "junk":
                    self._cursor_errors[tf] = (
                        "unreadable/future cursor "
                        + _safe_repr(raw_since))
                    _log.warning(
                        "MT5 %s refresh cursor %s refused — "
                        "no fetch, no backfill", tf,
                        _safe_repr(raw_since))
                    out[tf] = empty.copy()
                    continue
                # Ancient cursor (feed4a audit): backfilling
                # decades in one unbounded range call is
                # refused, named — a warm restart re-seeds
                # the cursor honestly instead.
                span_bars = (pd.Timestamp(now) - since) \
                    .total_seconds() / _TF_PERIOD_S[tf]
                if span_bars > _MAX_RANGE_BARS:
                    self._cursor_errors[tf] = (
                        "ancient cursor "
                        + _safe_repr(raw_since)
                        + f" beyond backfill cap "
                        f"({span_bars:.0f} bars)")
                    _log.warning(
                        "MT5 %s refresh cursor %s refused — "
                        "beyond backfill cap", tf,
                        _safe_repr(raw_since))
                    out[tf] = empty.copy()
                    continue
            self._cursor_errors.pop(tf, None)
            try:
                frame = self.bars(tf, 500, warn_short=False)
            except Exception:  # noqa: BLE001 - one TF's fetch
                # failure must not kill every other TF's refresh
                # (feed lane 2026-12-12): empty frame, cursor
                # unmoved, next close retries this TF.
                _log.warning("MT5 %s refresh failed; other TFs "
                             "continue", tf, exc_info=True)
                self._tf_errors[tf] = "refresh failed"
                self._tf_last_ok.pop(tf, None)
                out[tf] = pd.DataFrame(
                    columns=["open", "high", "low", "close", "volume",
                             "real_volume", "spread"],
                    index=pd.DatetimeIndex([], tz="UTC"))
                continue
            # Freshness/spacing floor (feed4a audit): stale or
            # wrong-clock bars are fail-closed, never served
            # as a healthy refresh.
            shape = self._frame_shape_error(tf, frame, now) \
                or self._scale_error(frame)
            if shape is not None:
                self._tf_errors[tf] = f"refresh {shape}"
                self._tf_last_ok.pop(tf, None)
                out[tf] = empty.copy()
                continue
            # Depth floor: fewer than 3 bars cannot prove
            # spacing; served, but named degraded, not healthy.
            depth_error = None
            if len(frame) < 3:
                depth_error = (
                    f"thin refresh depth {len(frame)} bar(s)")
            backfill_error = None
            period = timedelta(seconds=_TF_PERIOD_S[tf])
            if since is not None and len(frame) \
                    and frame.index[0] > since + period:
                # Gap beyond the 500-bar cap (long outage / sleep):
                # the refresh alone would silently drop every bar
                # between cursor and window.  Backfill the range
                # in bounded chunks and PROVE it reaches the
                # cursor: an empty/partial backfill silently
                # dropped ~11 months and marked healthy (feed4a).
                try:
                    chunks = []
                    chunk_start = pd.Timestamp(since) \
                        .to_pydatetime()
                    chunk_span = period * 10000
                    while chunk_start < now:
                        chunk_end = min(now,
                                        chunk_start + chunk_span)
                        chunks.append(self.bars_range(
                            tf, chunk_start, chunk_end))
                        chunk_start = chunk_end
                    chunks = [c for c in chunks if len(c)]
                    backfill = pd.concat(chunks) if chunks \
                        else empty.copy()
                    if len(backfill):
                        backfill = backfill.sort_index()
                        backfill = backfill[
                            ~backfill.index.duplicated(keep="last")]
                    hole_allow = max(timedelta(days=4),
                                     3 * period)
                    if len(backfill) == 0:
                        backfill_error = (
                            "gap backfill empty; bars since "
                            "cursor are missing")
                    elif backfill.index[0] > since + hole_allow:
                        backfill_error = (
                            "gap backfill partial; bars since "
                            "cursor are missing")
                    elif frame.index[0] - backfill.index[-1] \
                            > hole_allow:
                        backfill_error = (
                            "gap backfill partial; hole before "
                            "refresh window")
                    if len(backfill) and \
                            self._scale_error(backfill) is not None:
                        # Foreign-scale backfill head (feed8a
                        # audit) welded to a gold refresh and
                        # read healthy; scale was only checked
                        # on the refresh frame.
                        backfill_error = (
                            "gap backfill foreign scale; bars "
                            "since cursor are missing")
                        backfill = empty.copy()
                    if len(backfill):
                        frame = pd.concat([backfill, frame])
                        frame = frame.sort_index()
                        # Weld overlap supersedes (feed6b
                        # audit, warm-merge shape).
                        frame = frame[
                            ~frame.index.duplicated(keep="last")]
                        # Seam continuity (feed5a audit), as in
                        # the warmup merge: chunk-local cleaning
                        # cannot see a jump at the weld.
                        frame = self._clean_bars(frame)
                        # Interior hole (data5b audit): first
                        # and last chunks present with a month
                        # missing between them passed the
                        # endpoint checks and read healthy.
                        if backfill_error is None \
                                and len(frame) > 2:
                            _gaps = frame.index.to_series() \
                                .diff().dt.total_seconds()
                            if float(_gaps.max()) > max(
                                    5 * 86400.0,
                                    4.0 * period.total_seconds()):
                                backfill_error = (
                                    "gap backfill partial; "
                                    "interior hole in bars "
                                    "since cursor")
                except Exception:  # noqa: BLE001 - loud, not fatal
                    _log.warning(
                        "MT5 %s gap backfill failed; bars since "
                        "cursor may be missing", tf, exc_info=True)
                    backfill_error = (
                        "gap backfill failed; bars since "
                        "cursor may be missing")
            latest_frame = frame
            if since is not None:
                frame = frame[frame.index > since]
            out[tf] = self._closed_only(frame, tf, now)
            error = backfill_error or depth_error
            if error is not None:
                self._tf_errors[tf] = error
                self._tf_last_ok.pop(tf, None)
                if len(latest_frame):
                    self._tf_last_bar[tf] = latest_frame.index[-1]
            else:
                self._note_tf_ok(tf, latest_frame)
        return out

    @staticmethod
    def _closed_only(frame: pd.DataFrame, tf: str,
                     now: datetime) -> pd.DataFrame:
        """Drop the still-forming bar: open + TF minutes must be <= now.

        Stamp-agnostic (Monday-open lane 2026-12-13): a bar is
        closed iff open + one period <= now.  The old W1/MN1
        UTC calendar floors (Monday 00:00 / month-start 00:00)
        assumed UTC-midnight stamps; MT5 stamps are
        server-midnight (W1 opens Sunday 21:00Z at UTC+3, MN1 on
        the previous month's last day 21:00Z), so the floors
        released the forming week/month as "closed" hours after
        the open and the forward-only stack froze that snapshot
        for the whole week/month.  MN1 uses one calendar month,
        never 43200min (a 31-day month would close a day early).
        """
        if frame is None or type(frame) is not pd.DataFrame:
            # Subclass getitem/index lies (feed6r clean parity).
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))
        if len(frame) == 0:
            return pd.DataFrame(frame).copy(deep=True)
        tf = MT5Feed._plain_tf(tf)
        if tf is None:
            _log.warning("closed_only unknown TF %r — empty", tf)
            return pd.DataFrame(frame.iloc[0:0]).copy(deep=True)
        try:
            now_ts = pd.Timestamp(now)
        except Exception:  # noqa: BLE001
            return pd.DataFrame(frame.iloc[0:0]).copy(deep=True)
        if pd.isna(now_ts):
            return pd.DataFrame(frame.iloc[0:0]).copy(deep=True)
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        if not isinstance(frame.index, pd.DatetimeIndex):
            return pd.DataFrame(frame.iloc[0:0]).copy(deep=True)
        if frame.index.tz is None:
            # Tz-naive raised TypeError and, called outside the
            # per-TF try, killed every TF's refresh.
            frame = frame.copy()
            frame.index = frame.index.tz_localize("UTC")
        # Copy out (feed8a audit): empty/unknown returns
        # aliased the caller's frame; a subclass frame's
        # lying getitem rode through the slice.
        if tf == "MN1":
            return pd.DataFrame(frame[
                frame.index + pd.DateOffset(months=1)
                <= now_ts]).copy(deep=True)
        cutoff = now_ts - pd.Timedelta(seconds=_TF_PERIOD_S[tf])
        return pd.DataFrame(
            frame[frame.index <= cutoff]).copy(deep=True)

    def poll_status(self) -> dict:
        """Healthy only on evidence (feed4a audit): terminal
        connected, not shut down, no roster/cursor/refresh/
        warmup error, and at least one TF fetched successfully
        recently with a fresh latest bar.  Never-fetched,
        post-shutdown, ancient-bar and month-old-success
        states all read ok forever before."""
        try:
            if getattr(self, "_shutdown", False):
                return {"ok": False, "reason": "feed shut down"}
            if self._feed_symbol() is None:
                return {"ok": False,
                        "reason": "invalid feed symbol "
                                  f"{_safe_repr(_plain_str(_cfg_attr(self.cfg, 'symbol')))}"}
            # Snapshot before the broker read (feed9a audit):
            # terminal_info() fabricating last-ok/last-bar
            # health during the poll read healthy.
            _snap = (
                self._feed_symbol(),
                set(getattr(self, "_tf_attempted", set())),
                dict(getattr(self, "_tf_last_ok", {})),
                dict(getattr(self, "_tf_last_bar", {})),
                dict(getattr(self, "_cursor_errors", {})),
                dict(getattr(self, "_tf_errors", {})),
                dict(getattr(self, "_warm_errors", {})))
            mt5 = self._lib()
            info = mt5.terminal_info()
            if info is None or not _connected(info):
                return {"ok": False, "reason": "terminal not connected"}
            if _snap != (
                    self._feed_symbol(),
                    set(getattr(self, "_tf_attempted", set())),
                    dict(getattr(self, "_tf_last_ok", {})),
                    dict(getattr(self, "_tf_last_bar", {})),
                    dict(getattr(self, "_cursor_errors", {})),
                    dict(getattr(self, "_tf_errors", {})),
                    dict(getattr(self, "_warm_errors", {}))):
                return {"ok": False,
                        "reason": "feed state changed during poll"}
            if getattr(self, "_roster_error", None):
                return {"ok": False,
                        "reason": _safe_text(
                            self._roster_error)}
            for errors in (getattr(self, "_cursor_errors", {}),
                           getattr(self, "_tf_errors", {}),
                           getattr(self, "_warm_errors", {})):
                if errors:
                    tf0 = min(errors)
                    return {"ok": False,
                            "reason": _safe_text(
                            f"{tf0} {errors[tf0]}")}
            last_ok = getattr(self, "_tf_last_ok", {})
            if not last_ok:
                return {"ok": False,
                        "reason": "no successful TF fetch yet"}
            dead = sorted(tf for tf in self._tf_attempted
                          if isinstance(tf, str)
                          and tf not in last_ok)
            if dead:
                return {"ok": False,
                        "reason": "TF refresh never succeeded: "
                                  + _safe_text(", ".join(dead))}
            now_mono = time.monotonic()
            now = datetime.now(timezone.utc)
            for tf in sorted(last_ok):
                stamp = _fin(last_ok[tf])
                # A future monotonic stamp read fresh for its
                # whole lead time (data5b audit).
                if stamp is None or stamp > now_mono + 60.0 \
                        or now_mono - stamp > 7 * 86400.0:
                    return {"ok": False,
                            "reason": f"{_safe_text(tf)} last successful "
                                      "fetch is stale"}
                last_bar = getattr(self, "_tf_last_bar", {}) \
                    .get(tf)
                if last_bar is None:
                    # Success stamp with no bar evidence is
                    # not health (data5b audit).
                    return {"ok": False,
                            "reason": f"{_safe_text(tf)} no bar evidence"}
                if last_bar is not None:
                    try:
                        bar_dt = pd.Timestamp(last_bar) \
                            .to_pydatetime()
                    except Exception:  # noqa: BLE001
                        return {"ok": False,
                                "reason": f"{_safe_text(tf)} last bar "
                                          "unreadable"}
                    if bar_dt.tzinfo is None:
                        bar_dt = bar_dt.replace(
                            tzinfo=timezone.utc)
                    if bar_dt > now + timedelta(seconds=60) \
                            or now - bar_dt > \
                            self._freshness_allowance(tf, now):
                        return {"ok": False,
                                "reason": f"{_safe_text(tf)} latest bar "
                                          f"stale: "
                                          f"{_safe_text(last_bar)}"}
            # Reentrant broker callback (feed7a audit):
            # terminal_info() mutating shutdown/errors during
            # the read must not let this poll claim healthy.
            if getattr(self, "_shutdown", False) \
                    or getattr(self, "_roster_error", None) \
                    or any(getattr(self, attr, None) for attr in
                           ("_cursor_errors", "_tf_errors",
                            "_warm_errors")):
                return {"ok": False,
                        "reason": "feed state changed during poll"}
            return {"ok": True, "reason": None}
        except Exception as exc:
            return {"ok": False, "reason": f"MT5 poll failed: {_safe_text(exc)}"}

    # --------------------------------------------------------------- ticks
    def tick(self) -> dict | None:
        """Fresh tick from the terminal (old-bot ``get_fresh_tick``).

        Carries ``tick_volume`` (``symbol_info_tick.volume``) and
        ``real_volume`` (``volume_real``) alongside bid/ask — the
        tick-CSV logger records them exactly as seen.  Older fakes
        without volume attributes get 0, never a crash.
        """
        if self._is_dead():
            # A shut-down feed served live ticks off the torn-
            # down terminal (feed5a audit); poll_status alone
            # knew.  Nothing live serves until reconnect.
            return None
        symbol = self._feed_symbol()
        if symbol is None:
            self._tick_warn(
                "invalid", "MT5 invalid feed symbol: %s",
                _safe_repr(_cfg_attr(self.cfg, "symbol")))
            return None
        _offset0 = self._offset_seconds()
        if _offset0 is None:
            self._tick_warn(
                "no_time", "MT5 UTC offset unreadable: %s",
                _safe_repr(getattr(
                    self, "_utc_offset_seconds", None)))
            return None
        mt5 = self._lib()
        try:
            t = mt5.symbol_info_tick(symbol)
        except Exception as exc:  # noqa: BLE001 - no tick, named
            self._tick_warn("read_raised",
                            "MT5 tick read raised: %s",
                            _safe_text(exc))
            return None
        if t is None:
            return None
        # Reentrant broker callback (feed7a/9a audit): the
        # read itself mutated shutdown/symbol/UTC offset —
        # the print it returned is not live evidence for
        # this feed under the flipped identity/clock.
        if self._is_dead() or self._feed_symbol() != symbol \
                or self._offset_seconds() != _offset0:
            return None
        # Descriptor TOCTOU (feed14a audit): a note property
        # mutating bid during the gate read served the
        # mutated print as the gated one.  Snapshot the
        # canonical print first; any flip refuses.
        _snap_tick = (
            _fin(_attr(t, "bid")), _fin(_attr(t, "ask")),
            _fin(_attr(t, "time")),
            _plain_str(_attr(t, "symbol")))
        _twin = _respelled_attr(t, {
            "bid", "ask", "time", "time_msc", "volume",
            "volume_real", "symbol", "last", "flags",
            "mid", "spread", "type"})
        if _snap_tick != (
                _fin(_attr(t, "bid")), _fin(_attr(t, "ask")),
                _fin(_attr(t, "time")),
                _plain_str(_attr(t, "symbol"))):
            self._tick_warn(
                "invalid",
                "MT5 tick identity flipped during gate read")
            return None
        if _twin is not None:
            self._tick_warn(
                "invalid",
                "MT5 tick respelled duplicate field %s "
                "ignored", _safe_repr(_twin))
            return None
        # Exact numerics only: bool bid=True read as a 1.0 gold
        # quote; junk bid/volume raised into direct callers.
        bid = _fin(_attr(t, "bid"))
        ask = _fin(_attr(t, "ask"))
        if bid is None or ask is None:
            self._tick_warn(
                "invalid",
                "MT5 invalid tick ignored: bid=%s ask=%s",
                _safe_repr(_attr(t, "bid")),
                _safe_repr(_attr(t, "ask")))
            return None
        # Foreign-symbol print (data5b audit): a tick carrying
        # another symbol's name was relabeled as this feed's
        # symbol and managed positions on a foreign price.
        # Single read (feed7a audit): a flipping symbol
        # property validated XAUUSD then carried EURUSD.
        _raw_symbol = _attr(t, "symbol")
        _tick_symbol = _plain_str(_raw_symbol) \
            if _raw_symbol is not None else None
        if _raw_symbol is not None and _tick_symbol != symbol:
            self._tick_warn(
                "foreign",
                "MT5 foreign tick ignored: %s != %s",
                _safe_repr(_raw_symbol), _safe_repr(symbol))
            return None
        # Invalid quote (zero / inverted / non-finite): not a tick.
        # Management on a negative spread or zero mid is trading
        # on air; the pump idles until a real quote prints.
        # inf passes bid>0 and NaN-only checks (feed lane
        # 2026-12-12) — finiteness is the real gate.  Locked
        # bid==ask (data5b audit) is a degenerate spread: zero
        # friction passes every spread gate and orders on a
        # quote that cannot fill.
        if not (bid >= _MIN_PRICE and ask > bid
                and ask <= _MAX_PRICE
                and not _spread_degenerate(bid, ask)):
            self._tick_warn(
                "invalid",
                "MT5 invalid tick ignored: bid=%s ask=%s",
                bid, ask)
            return None
        raw_time = _fin(_attr(t, "time"))
        # Sane epoch band: 1e308 raised OverflowError in
        # fromtimestamp; bool True stamped 1970.  Feed5a: the
        # band floor was 0, so a 1970/2000 stamp served as a
        # live quote.  (Fractional stamps stay legal: bounded
        # by the future/ancient gates below, and fakes send
        # float epochs.)
        if raw_time is None or not _EPOCH_FLOOR_S < raw_time \
                < 4102444800:
            self._tick_warn(
                "no_time", "MT5 tick with no time ignored: %s",
                _safe_repr(_attr(t, "time")))
            return None
        # time_msc, when present, is the same print's stamp in
        # milliseconds (feed5a audit): a day-divergent or junk
        # time_msc means the row is not one coherent print.
        _msc = _attr(t, "time_msc", None)
        if _msc is not None:
            _msc_f = _fin(_msc)
            if _msc_f is None or _msc_f % 1 != 0 or abs(
                    _msc_f / 1000.0 - raw_time) > 1.0:
                self._tick_warn(
                    "no_time",
                    "MT5 tick time/time_msc diverge: %s vs %s",
                    _safe_repr(raw_time), _safe_repr(_msc))
                return None
        # Present-but-junk last/flags (feed10a audit):
        # ignored beside a served quote — the row is not one
        # coherent print.  Absent attrs (older fakes)
        # abstain; last=0 is the honest no-last-print shape.
        _absent = object()
        # Volume junk reads absent (0.0) — the pinned feed2
        # doctrine for a served-but-auxiliary field; the
        # quote itself is the truth being judged.
        _vols = {}
        for _name in ("volume", "volume_real"):
            _v = _fin(_attr(t, _name, 0))
            _vols[_name] = _v if _v is not None \
                and 0 <= _v <= _MAX_VOLUME \
                and _v % 1 == 0 else 0.0
        _raw_last = _attr(t, "last", _absent)
        if _raw_last is not _absent:
            _last = _fin(_raw_last)
            _mid = bid + (ask - bid) / 2.0
            if _last is None or _last < 0 \
                    or _last > _MAX_PRICE or (
                        _last > 0 and abs(_last - _mid)
                        > _MAX_TICK_JUMP_FRACTION * _mid):
                self._tick_warn(
                    "invalid",
                    "MT5 tick divergent last ignored: %s",
                    _safe_repr(_raw_last))
                return None
        _raw_flags = _attr(t, "flags", _absent)
        if _raw_flags is not _absent:
            _flags = _exact_int(_raw_flags)
            if _flags is None or not 0 <= _flags <= 2 ** 31:
                self._tick_warn(
                    "invalid",
                    "MT5 tick corrupt flags ignored: %s",
                    _safe_repr(_raw_flags))
                return None
        # Attribute-property TOCTOU (feed10a audit): a bid/
        # volume property flipping shutdown/symbol/offset
        # during its own read served under the flipped
        # identity — the broker-call flip was closed, the
        # property read was not.
        if self._is_dead() or self._feed_symbol() != symbol \
                or self._offset_seconds() != _offset0:
            return None
        if (self._offset_source not in ("config", "tick")
                or not getattr(self, "_offset_proven", False)) \
                and _cfg_attr(self.cfg, "utc_offset_hours") \
                is None:
            # First fresh tick after an uncalibrated start
            # (weekend restart where even the D1 read failed):
            # snap the offset NOW, before the future-tick gate
            # below rejects every live tick as hours-future.
            # Warm frames stay as stamped; new bars/ticks are
            # correct from here and cursors still advance
            # (shifted Friday stamps precede Monday's).
            wall = time.time()
            raw = raw_time - wall
            snapped = round(raw / 1800.0) * 1800.0
            residual = abs(raw - snapped)
            # Sunday-open lane (2026-12-13): a first live tick
            # lagging the wall clock by >180s (broker clock slow,
            # slow first print at the open) never snapped, so the
            # future-tick gate below rejected EVERY tick forever —
            # engine LIVE but blind.  One sample cannot tell tick
            # age from offset, but a live stream proves itself:
            # its stamp advances with the wall clock, a frozen
            # stale tick never does.  Wide-residual snaps (<900s,
            # half the 1800s broker grid — unambiguous) therefore
            # require that live-stream proof across two polls.
            # Every snap needs live-stream advancement proof:
            # residual<=180 alone accepted a stale tick aged a
            # multiple of 30min at a wrong offset.
            proven = False
            if residual < 900.0 \
                    and -12 * 3600 <= snapped <= 14 * 3600:
                cand = getattr(self, "_offset_candidate", None)
                if cand is not None and cand[2] == snapped \
                        and wall - cand[1] >= 2.0 \
                        and raw_time - cand[0] >= wall - cand[1] - 2.0:
                    # Resulting tick must be sane: not future,
                    # not ancient (bounds the delayed-feed
                    # ambiguity to a 30-minute grid step).
                    age = wall - (raw_time - snapped)
                    proven = -120.0 <= age <= 1800.0
                if not proven:
                    self._offset_candidate = (raw_time, wall, snapped)
            if -12 * 3600 <= snapped <= 14 * 3600 and proven:
                self._utc_offset_seconds = snapped
                self._offset_calibrated = True
                self._offset_source = "tick"
                self._offset_proven = True
                self._offset_candidate = None
                self._persist_offset()
                _log.warning(
                    "MT5 UTC offset recalibrated on fresh tick: "
                    "%+.1fh", snapped / 3600.0)
        ts = datetime.fromtimestamp(raw_time, tz=timezone.utc)
        offset = self._offset_seconds()
        if offset is None:
            return None
        if offset:
            ts = ts - timedelta(seconds=offset)
        # A tick stamped in the future (clock skew / corrupt
        # print) reads live forever in health and jumps every
        # bar-close clock.  Old ticks still return — the weekend
        # pause is real and health classes it closed_expected.
        if ts.timestamp() > time.time() + 60.0:
            self._tick_warn("future",
                            "MT5 future tick ignored: %s", ts)
            return None
        # Ancient tick (feed5a audit): _valid_tick already
        # refused >14d prints to the pump, but direct tick()
        # callers were served a weeks-old quote as live.  The
        # weekend/holiday pause is days, never weeks.
        if ts.timestamp() < time.time() - _MAX_TICK_AGE_S:
            self._tick_warn("ancient",
                            "MT5 ancient tick ignored: %s", ts)
            return None
        if self._is_dead() or self._feed_symbol() != symbol:
            return None
        self._note_tick_mid(bid + (ask - bid) / 2.0,
                            ts.timestamp())
        return {"symbol": symbol,
                "bid": bid, "ask": ask,
                "mid": bid + (ask - bid) / 2.0,
                "spread": ask - bid, "time": ts,
                "tick_volume": _vols["volume"],
                "real_volume": _vols["volume_real"]}

    def ticks_range(self, start: datetime, end: datetime) -> pd.DataFrame:
        """Tick history via copy_ticks_range (COPY_TICKS_ALL).

        Same floor as tick() (feed3): absurd spread, future/
        epoch stamps, bool/str bid/ask/volume, negative/inf
        volume rows are absent; duplicate columns dedupe
        first-wins; junk broker returns are named unavailable.
        """
        if self._is_shutdown():
            raise MT5Unavailable("MT5 feed shut down")
        symbol = self._feed_symbol()
        if symbol is None:
            raise MT5Unavailable(
                "invalid feed symbol "
                f"{_safe_repr(_plain_str(_cfg_attr(self.cfg, 'symbol')))}")
        if self._offset_seconds() is None:
            raise MT5Unavailable(
                "MT5 UTC offset unreadable — tick stamps unproven")
        mt5 = self._lib()
        empty = pd.DataFrame(
            columns=["time", "bid", "ask", "volume", "flags"])
        start, end = _aware_utc(start), _aware_utc(end)
        if start is None or end is None:
            return empty
        if end <= start:
            return empty
        if (end - start).total_seconds() > _MAX_TICKS_RANGE_S:
            # Bounded window (feed4a audit): tick exporters
            # chunk daily; a year of ticks in one call is an
            # unbounded terminal/memory load.
            raise MT5Unavailable(
                "copy_ticks_range window too large: "
                f"{(end - start).days}d > 31d cap — chunk it")
        # COPY_TICKS_ALL is exactly 0 in MT5; a junk/other
        # const fetches a different tick stream (INFO/TRADE
        # only) under the ALL name (feed4a audit).  Absent
        # attr on a fake defaults to the canonical 0.
        copy_all = _attr(mt5, "COPY_TICKS_ALL", 0)
        if _exact_int(copy_all) != 0:
            raise MT5Unavailable(
                f"COPY_TICKS_ALL junk const: {_safe_repr(copy_all)}")
        _offset0 = self._offset_seconds()
        try:
            ticks = mt5.copy_ticks_range(symbol, start, end, 0)
        except Exception as exc:
            raise MT5Unavailable(
                "copy_ticks_range raised: "
                + _safe_text(exc)) from exc
        # TOCTOU (feed9a audit): the read flipping shutdown /
        # symbol / UTC offset still served its ticks stamped
        # under the flipped identity.
        if self._is_shutdown() \
                or self._feed_symbol() != symbol \
                or self._offset_seconds() != _offset0:
            raise MT5Unavailable(
                "MT5 feed identity changed during tick fetch")
        if ticks is None:
            return empty
        if _broker_rows(ticks) is None:
            raise MT5Unavailable(
                f"copy_ticks_range junk return: "
                f"{type(ticks).__name__}")
        if len(ticks) == 0:
            return empty
        if len(ticks) > _MAX_TICKS_ROWS:
            raise MT5Unavailable(
                f"copy_ticks_range over-return: {len(ticks)} "
                f"ticks > {_MAX_TICKS_ROWS} cap")
        try:
            df = pd.DataFrame(ticks)
        except Exception as exc:
            raise MT5Unavailable(
                f"MT5 ticks unreadable: {_safe_text(exc)}") from exc
        _twin = _column_twin(df, {
            "time", "bid", "ask", "volume", "volume_real",
            "time_msc", "symbol", "flags", "last", "spread",
            "mid"})
        if _twin is not None:
            raise MT5Unavailable(
                "MT5 ticks respelled/divergent duplicate "
                f"column {_safe_repr(_twin)} — ambiguous ticks")
        df = df.loc[:, ~df.columns.duplicated(keep="first")]
        if not {"time", "bid", "ask"} <= set(df.columns):
            raise MT5Unavailable(
                "MT5 ticks missing time/bid/ask columns")
        for col in ("time", "bid", "ask", "volume", "volume_real",
                    "time_msc", "spread", "mid", "last",
                    "flags"):
            if col in df.columns:
                df[col] = _numeric_series(df[col])
        now_s = time.time()
        offset = self._offset_seconds()
        if offset is None:
            raise MT5Unavailable(
                "MT5 UTC offset unreadable — tick stamps unproven")
        spread_bound = df["bid"].clip(upper=1.0)
        spread_bound = spread_bound.where(
            spread_bound >= df["bid"] * _MAX_SPREAD_FRACTION,
            df["bid"] * _MAX_SPREAD_FRACTION)
        # Locked bid==ask and fractional-second stamps are
        # absent rows (feed5a audit): tick()/_valid_tick
        # already refused both shapes; the range floor kept
        # serving them to exporters/loggers as real prints.
        ok = df["time"].notna() & df["bid"].notna() \
            & df["ask"].notna() \
            & (df["time"] > _EPOCH_FLOOR_S) \
            & (df["time"] % 1 == 0) \
            & (df["time"] - offset <= now_s + _FUTURE_SKEW_S) \
            & (df["bid"] >= _MIN_PRICE) \
            & (df["ask"] > df["bid"]) \
            & (df["ask"] <= _MAX_PRICE) \
            & ((df["ask"] - df["bid"]) >= _MIN_PRICE) \
            & ((df["ask"] - df["bid"]) <= spread_bound)
        for col in ("volume", "volume_real"):
            if col in df.columns:
                ok &= df[col].notna() & (df[col] >= 0) \
                    & (df[col] <= _MAX_VOLUME) \
                    & (df[col] % 1 == 0)
        if "time_msc" in df.columns:
            # Same coherent-print rule as tick() (feed6r
            # audit): a day-divergent time_msc row exported
            # as a real tick.
            ok &= df["time_msc"].notna() \
                & (df["time_msc"] % 1 == 0) \
                & ((df["time_msc"] / 1000.0 - df["time"]).abs()
                   <= 1.0)
        # Divergent claim columns (feed10a audit): spread=0 /
        # mid=1 / last=1 beside honest bid/ask warehoused to
        # exporters as the print's own claims.
        _mid = df["bid"] + (df["ask"] - df["bid"]) / 2.0
        if "spread" in df.columns:
            ok &= df["spread"].notna() & (
                (df["spread"] - (df["ask"] - df["bid"])).abs()
                <= 1e-9 + 1e-9 * df["ask"].abs())
        if "mid" in df.columns:
            ok &= df["mid"].notna() & (
                (df["mid"] - _mid).abs()
                <= 1e-9 + 1e-9 * df["ask"].abs())
        if "last" in df.columns:
            ok &= df["last"].notna() & (df["last"] >= 0) \
                & (df["last"] <= _MAX_PRICE) & (
                    (df["last"] == 0)
                    | ((df["last"] - _mid).abs()
                       <= _MAX_TICK_JUMP_FRACTION * _mid))
        if "flags" in df.columns:
            ok &= df["flags"].notna() & (df["flags"] >= 0) \
                & (df["flags"] <= 2 ** 31) \
                & (df["flags"] % 1 == 0)
        if "symbol" in df.columns:
            # Foreign rows are absent, never relabeled as
            # this feed's symbol (feed4a audit).  Plain-str
            # compare (feed6r audit, lying __ne__).
            ok &= df["symbol"].map(_plain_str) == symbol
        if not bool(ok.any()):
            # All-corrupt/foreign is distinguishable from a
            # genuinely empty window (feed4a audit): the
            # terminal answered, and every row was junk.
            raise MT5Unavailable(
                "copy_ticks_range all rows corrupt/foreign "
                f"({len(df)} rows, symbol {_safe_text(symbol)})")
        df = df[ok].copy()
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True,
                                    errors="coerce")
        df = df[df["time"].notna()].sort_values("time")
        if offset:
            df["time"] = df["time"] - pd.Timedelta(seconds=offset)
        # Window-exact (data4b audit): ticks outside [start, end)
        # leaked to direct callers, the bars_range leak shape.
        lo = pd.Timestamp(start).tz_convert("UTC")
        hi = pd.Timestamp(end).tz_convert("UTC")
        df = df[(df["time"] >= lo) & (df["time"] < hi)]
        # Extra columns never warehouse (feed10a audit): a
        # note column carrying a token rode to exporters.
        df = df[[c for c in (
            "time", "bid", "ask", "volume", "volume_real",
            "time_msc", "symbol", "flags", "last", "spread",
            "mid") if c in df.columns]].copy()
        df.attrs = {}
        # Exact re-sends dedupe (feed4a audit); same-second
        # prints that differ in any field are distinct ticks.
        df = df.drop_duplicates(keep="first") \
            .reset_index(drop=True)
        # Continuity + divergent same-stamp (feed6b audit):
        # jump prints and a divergent print inside one stamp
        # exported as real ticks (the logger/normalize floor
        # refused both).  A sustained cluster re-anchors; a
        # divergent stamp is absent whole.
        bids = df["bid"].tolist()
        stamps = df["time"].tolist()
        # Provisional head (feed6r audit, bars parity): a
        # 1-2 print poison ahead of the sustained level was
        # kept whole as the anchor.
        start = 0
        while len(bids) - start >= 4:
            run = 1
            while start + run < len(bids) and abs(
                    bids[start + run] - bids[start]) \
                    <= _MAX_TICK_JUMP_FRACTION * bids[start]:
                run += 1
            if len(set(stamps[start:start + run])) \
                    >= _JUMP_CONFIRM_PRINTS:
                break
            if len(bids) - (start + run) < 5:
                # Sustained-majority evidence only: a bare
                # confirm cluster at the tail is a regime
                # re-anchor behind a legit head, not proof
                # the head was poison.
                break
            nxt = bids[start + run]
            if len(set(stamps[start + run:
                               start + run
                               + _JUMP_CONFIRM_PRINTS])) \
                    < _JUMP_CONFIRM_PRINTS:
                # Sustained level behind is same-stamp copies
                # (feed6r audit), not a level: head stands.
                break
            if abs(nxt - bids[start]) \
                    <= _MAX_TICK_JUMP_FRACTION * bids[start] \
                    or any(abs(bids[start + run + i] - nxt)
                           > _MAX_TICK_JUMP_FRACTION * nxt
                           for i in range(_JUMP_CONFIRM_PRINTS)):
                break
            start += run
        if start:
            df = df.iloc[start:].reset_index(drop=True)
            bids = bids[start:]
            stamps = stamps[start:]
        keep = []
        anchor = None
        pending: list[int] = []
        for i, bid in enumerate(bids):
            if anchor is None or abs(bid - anchor) \
                    <= _MAX_TICK_JUMP_FRACTION * anchor:
                pending = []
                keep.append(i)
                anchor = bid
                continue
            if pending and abs(bid - bids[pending[0]]) \
                    > _MAX_TICK_JUMP_FRACTION * bids[pending[0]]:
                pending = []
            pending.append(i)
            # Distinct stamps confirm (feed6r audit):
            # same-stamp copies are one print.
            if len({stamps[j] for j in pending}) \
                    >= _JUMP_CONFIRM_PRINTS:
                keep.extend(pending)
                anchor = bid
                pending = []
        df = df.iloc[keep].reset_index(drop=True)
        if df["time"].duplicated().any():
            # perf18: same-second ticks are routine, so the
            # per-group Python loop grouped ~100k ticks
            # (~7s); one Cython agg computes the identical
            # max/min per stamp.  The threshold anchor is
            # the group's FIRST bid print (iloc[0], NaN
            # included — groupby.first would skip a NaN
            # anchor and change the bound), taken via
            # drop_duplicates alignment.
            _agg = df.groupby("time").agg(
                _bid_max=("bid", "max"),
                _bid_min=("bid", "min"),
                _ask_max=("ask", "max"),
                _ask_min=("ask", "min"),
                _n=("bid", "size"))
            _first_bid = df.drop_duplicates(
                "time", keep="first").set_index("time")["bid"]
            # max(1.0, NaN) is 1.0 in the loop form, so a
            # NaN anchor still judges at the 1.0 floor.
            _bound = (0.0025 * _first_bid.abs()).clip(
                lower=1.0).fillna(1.0)
            # Bid or ask divergent (feed6r audit).  NaN
            # diffs compare False, as in the loop.
            _bad = (_agg["_n"] > 1) & (
                ((_agg["_bid_max"] - _agg["_bid_min"]) > _bound)
                | ((_agg["_ask_max"] - _agg["_ask_min"])
                   > _bound))
            divergent = set(_agg.index[_bad])
            if divergent:
                df = df[~df["time"].isin(divergent)] \
                    .reset_index(drop=True)
        if "flags" in df.columns:
            # Flags are an integral bitmask (real MT5 dtype is
            # integer); _numeric_series floated them, so the
            # isolated wire validator — exact-int flags only
            # (exec9b) — read every honest tick frame corrupt
            # and /export_all ticks died (battery60).  Rows
            # here already proved integral 0..2**31 above.
            df["flags"] = df["flags"].astype("int64")
        return df

    # ------------------------------------------------- account / positions
    def market_open(self) -> tuple[bool, str]:
        """Is the broker accepting NEW orders on this symbol?

        MT5-native: ``symbol_info.trade_mode`` must be FULL.  The
        tick pump delivers nothing while the market is closed, so
        this is defence-in-depth — it blocks signal processing and
        order placement if a tick ever arrives while the symbol is
        disabled / close-only, and it fails CLOSED (never open) when
        the terminal cannot answer.
        """
        if self._is_dead():
            return False, "feed shut down"
        symbol = self._feed_symbol()
        if symbol is None:
            return False, ("invalid feed symbol "
                           + _safe_repr(
                               _cfg_attr(self.cfg, "symbol")))
        mt5 = self._lib()
        try:
            info = mt5.symbol_info(symbol)
        except Exception as exc:
            return False, ("symbol_info failed: "
                           + _safe_text(exc))
        if self._is_dead() or self._feed_symbol() != symbol:
            return False, "feed state changed during market read"
        if info is None:
            return False, ("symbol_info returned None (market closed "
                            "or symbol unavailable)")
        _twin = _respelled_attr(info, {
            "name", "visible", "select", "trade_mode",
            "point", "digits", "trade_contract_size",
            "margin_initial"})
        if _twin is not None:
            return False, ("symbol_info respelled duplicate "
                           f"field {_safe_repr(_twin)} — refusing")
        _raw_name = _attr(info, "name")
        _info_name = _plain_str(_raw_name) \
            if _raw_name is not None else None
        if _raw_name is not None and _info_name != symbol:
            # A foreign symbol's FULL trade mode opened this
            # feed's order gate (data5b audit); single read
            # (feed7a audit) so a flipping name cannot pass.
            return False, ("symbol_info foreign identity: "
                           f"{_safe_repr(_raw_name)} != "
                           f"{_safe_repr(symbol)}")
        # Invisible/unselected symbol (feed5a audit): FULL
        # trade_mode on a symbol out of MarketWatch read
        # market-open while its tick stream is dead.  Only an
        # exact False/0 refuses — absent attrs (older fakes)
        # abstain.
        for _flag in ("visible", "select"):
            _v = _attr(info, _flag)
            if _v is None:
                continue  # absent attr abstains (older fakes)
            # Junk present values fail closed (feed6r audit):
            # "false"/0.0/lying-int 0 read selected-and-open.
            _iv = _exact_int(_v)
            if _v is True or _iv == 1:
                continue
            if _v is False or _iv == 0:
                return False, (f"symbol_info {_flag}=False — "
                               "symbol not selected/visible")
            return False, (f"symbol_info {_flag} unreadable: "
                           f"{_safe_repr(_v)} — refusing")
        mode = _exact_int(_attr(info, "trade_mode"))
        if mode is None:
            return False, "symbol_info trade_mode unreadable — refusing"
        if self._is_dead() or self._feed_symbol() != symbol:
            return False, "feed state changed during market read"
        if mode != SYMBOL_TRADE_MODE_FULL:
            return False, (f"symbol trade_mode={mode} (not FULL — "
                            "market closed or close-only)")
        # Account permission (feed9a audit): an investor /
        # read-only login's FULL symbol read market-open
        # while every order would refuse.  Present-and-not-
        # True refuses; absent attrs (older fakes) abstain.
        try:
            acct = mt5.account_info()
        except Exception:  # noqa: BLE001 - abstains
            acct = None
        if acct is not None:
            if _respelled_account_attr(acct) is not None:
                return False, ("account_info respelled "
                               "duplicate field — refusing")
            for _flag in ("trade_allowed", "trade_expert"):
                _v = _attr(acct, _flag, None)
                if _v is None or _v is True \
                        or _exact_int(_v) == 1:
                    continue
                return False, (f"account {_flag}="
                               f"{_safe_repr(_v)} — not "
                               "permitted to trade")
        if self._is_dead() or self._feed_symbol() != symbol:
            return False, "feed state changed during market read"
        return True, ""

    def order_margin(self, *, volume: float, price: float,
                     direction: int) -> float | None:
        """Broker-computed margin for a new order (``order_calc_margin``).

        The terminal's own number — contract size, leverage and
        margin rates as the broker configured them — never a
        hand-rolled formula that can drift from the broker.  None
        when the terminal cannot compute it (caller refuses the
        order rather than guessing).

        Size8b: the decision stage now judges like placement
        (size7b) — it previously had none of it, so a denormal/
        sub-cent/flat/proportional-tiny calc sized the order
        before the placement gate ever saw it.  Cent floor,
        volume-scaling probe, sandwich re-verify of the real
        volume after the probe (a probe-aware calc lying first
        and telling the truth after refuses), strict stored
        numeric types, and the implied-margin floor when the
        contract/rate/leverage basis is readable — present-but-
        junk basis poisons the claim, a claimed or junk
        leverage falls to the capped-leverage floor, and a
        gold symbol with no readable basis still gets the
        standard-contract floor.  Basis wholly absent on a
        non-gold explicit symbol skips coherence (placement
        re-judges at the send boundary)."""
        if type(direction) is not int or direction not in (1, -1):
            return None
        vol, px = _margin_num(volume), _margin_num(price)
        if vol is None or px is None \
                or not 1e-8 <= vol <= 100_000 \
                or not _MIN_PRICE <= px <= 1e7:
            return None
        symbol = self._feed_symbol()
        if symbol is None or self._is_dead():
            return None
        mt5 = self._lib()
        # Canonical order-type consts only (BUY=0, SELL=1): a
        # junk const priced a different order type's margin
        # under this direction's name (data5b audit).
        order_type = _exact_int(_attr(
            mt5, "ORDER_TYPE_BUY" if direction > 0
            else "ORDER_TYPE_SELL"))
        if order_type != (0 if direction > 0 else 1):
            return None

        def calc(v):
            try:
                raw = mt5.order_calc_margin(
                    order_type, symbol, v, px)
            except Exception:  # noqa: BLE001 — unknown margin
                return None
            # TOCTOU (feed9a audit): the calc flipping
            # shutdown/symbol still returned its margin for
            # the flipped feed.
            if self._is_dead() \
                    or self._feed_symbol() != symbol:
                return None
            m = _margin_num(raw)
            return m if m is not None \
                and 0.01 <= m <= 1e15 else None

        margin = calc(vol)
        if margin is None:
            return None
        # Scaling probe: double volume must cost materially
        # more margin (tiered rates bend the ratio, they do
        # not flatten it); half volume at the envelope top.
        if vol <= 50_000:
            probe = calc(vol * 2.0)
            if probe is None \
                    or not 1.5 * margin <= probe <= 4.0 * margin:
                return None
        else:
            probe = calc(vol / 2.0)
            if probe is None \
                    or not 0.25 * margin <= probe \
                    <= margin / 1.5:
                return None
        # Sandwich re-verify (size8b): the real volume priced
        # again after the probe must agree with the first
        # number — a counting calc that lies on the first
        # real call and is honest after refuses here.
        again = calc(vol)
        if again is None or abs(again - margin) \
                > max(0.01, 0.02 * margin):
            return None
        # Implied-margin coherence, when the basis is readable.
        try:
            info = mt5.symbol_info(symbol)
        except Exception:  # noqa: BLE001 — basis unreadable:
            info = None     # decision stage; placement re-judges
        if info is not None:
            if isinstance(info, (bool, int, float, str, bytes,
                                 list, tuple, dict, set)):
                return None
            if _respelled_attr(info, {
                    "name", "visible", "select", "trade_mode",
                    "point", "digits", "trade_contract_size",
                    "margin_initial"}) is not None:
                return None
            name = _attr(info, "name")
            if name is not None and _plain_str(name) != symbol:
                return None
            _absent = object()
            contract_raw = _attr(info, "trade_contract_size",
                                 _absent)
            initial_raw = _attr(info, "margin_initial", _absent)
            contract = _margin_num(contract_raw) \
                if contract_raw is not _absent else None
            initial = _margin_num(initial_raw) \
                if initial_raw is not _absent else None
            # Present-but-junk basis is corrupt evidence, not
            # an absent basis to skip past.
            if contract_raw is not _absent and contract_raw \
                    is not None and (contract is None
                                     or not 0.01 <= contract
                                     <= 1e7):
                return None
            if initial_raw is not _absent and initial_raw \
                    is not None and (initial is None
                                     or initial < 0
                                     or 0 < initial < 0.01):
                return None
            expected = None
            if initial is not None and initial > 0:
                expected = initial * vol
            else:
                lev = None
                try:
                    acct = mt5.account_info()
                    if _respelled_account_attr(acct) is not None:
                        return None
                    lev = _margin_num(_attr(acct, "leverage"))
                except Exception:  # noqa: BLE001 — capped floor
                    lev = None
                # Claimed leverage past any retail book, or
                # junk leverage, cannot license a tiny calc:
                # the floor uses at most 1:10000 (the /4 slack
                # still admits implied 1:40000).
                lev_eff = min(lev, 10_000.0) \
                    if lev is not None and lev > 0 else 10_000.0
                if contract is not None and contract > 0:
                    expected = vol * contract * px / lev_eff
                elif _gold_symbol_name(symbol):
                    # No readable basis on a gold symbol: the
                    # standard 100oz contract floor stands
                    # (a present cent-account contract above
                    # prices its own honest smaller margin).
                    expected = vol * 100.0 * px / lev_eff
            if expected is not None and (
                    not math.isfinite(expected)
                    or margin < expected / 4.0):
                return None
        if self._is_dead() or self._feed_symbol() != symbol:
            return None
        return margin

    def account_state(self) -> dict:
        """Account state, straight from the terminal — MT5 is the
        source of truth for balance / equity / margin / trade mode."""
        if self._is_dead():
            raise MT5Unavailable("MT5 feed shut down")
        mt5 = self._lib()
        # Proven-identity snapshot BEFORE the broker/property
        # reads (feed10a audit): a balance property rewriting
        # cfg login/server to match a switched account made
        # the post-read cfg check prove itself.
        _cfg_login0 = _exact_int(_cfg_attr(self.cfg, "login"))
        _cfg_server0 = _plain_str(_cfg_attr(self.cfg, "server"))
        try:
            info = mt5.account_info()
        except Exception as exc:
            raise MT5Unavailable(
                "account_info raised: "
                + _safe_text(exc)) from exc
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during account read")
        if info is None:
            raise MT5Unavailable("account_info failed")
        _twin = _respelled_account_attr(info)
        if _twin is not None:
            raise MT5Unavailable(
                "account_info corrupt: respelled duplicate "
                f"field {_safe_repr(_twin)} beside the "
                "canonical account fields — ambiguous "
                "account money")
        # Identity snapshot before the money reads (feed9a
        # audit): a margin_free property flipping REAL ->
        # DEMO mid-read served the flipped classification,
        # and an account switch after connect served the
        # other account's money as this feed's proven state.
        _snap_login = _exact_int(_attr(info, "login", 0))
        _snap_server = _plain_str(_attr(info, "server"))
        _snap_mode = _trade_mode_of(info)
        # NaN balance/equity served into sizing/risk as truth;
        # junk raised raw.  Corrupt account = unavailable, loud.
        # Strict stored numeric (size8b): Decimal/Fraction/
        # lying-hook money is not a terminal shape.
        money = {}
        for key, attr in (("balance", "balance"),
                          ("equity", "equity"),
                          ("margin", "margin"),
                          ("free_margin", "margin_free")):
            v = _margin_num(_attr(info, attr))
            if v is None or abs(v) > 1e15 \
                    or (key == "margin" and v < 0):
                # Used margin cannot be negative (balance/
                # equity/free margin legitimately can in a
                # margin call); a negative margin is corrupt
                # account state served into sizing (data5b).
                raise MT5Unavailable(
                    f"account_info corrupt {attr}: "
                    f"{_safe_repr(_attr(info, attr))}")
            money[key] = v
        # Coherence (feed7a, tightened size8b): free margin
        # above equity is corrupt, and the identity
        # equity - free == margin must hold (credit is inside
        # equity) — the old $1 slack minted $0.99 and a
        # margin=500 beside free==equity sized as clean.
        # Cent-level tolerance only, mirroring placement.
        _tol = max(0.02, abs(money["equity"]) * 1e-9)
        if money["free_margin"] > money["equity"] + _tol \
                or abs(money["equity"] - money["free_margin"]
                       - money["margin"]) > _tol:
            raise MT5Unavailable(
                "account_info incoherent: free_margin "
                f"{money['free_margin']}, equity "
                f"{money['equity']}, margin {money['margin']}")
        # Snapshot stands (read-once doctrine): a money
        # property flipping login/trade_mode underneath
        # cannot relabel the state being served.
        login = _snap_login
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during account read")
        _cfg_login = _cfg_login0
        _cfg_server = _cfg_server0
        if _exact_int(_cfg_attr(self.cfg, "login")) \
                != _cfg_login0 or _plain_str(
                    _cfg_attr(self.cfg, "server")) \
                != _cfg_server0:
            raise MT5Unavailable(
                "cfg identity changed during account read")
        _want_login = _cfg_login if _cfg_login is not None \
            and 0 < _cfg_login <= 999_999_999_999 \
            else getattr(self, "_measured_login", None)
        _want_server = _cfg_server or getattr(
            self, "_measured_server", None)
        if _want_login is not None and login != _want_login:
            raise MT5Unavailable(
                "account identity mismatch: proven login "
                f"{_want_login}, terminal on {login}")
        if _want_server is not None and _snap_server \
                is not None and _snap_server != _want_server:
            raise MT5Unavailable(
                "account server mismatch: proven server "
                f"{_safe_repr(_want_server)}, terminal on "
                f"{_safe_repr(_snap_server)}")
        # Junk leverage/currency read absent (0/"") — the
        # pinned feed3 doctrine for auxiliary fields beside
        # served money.
        leverage = _exact_int(_attr(info, "leverage", 0))
        currency = _attr(info, "currency", "")
        if isinstance(currency, (bytes, bytearray)):
            currency = bytes(currency).decode("utf-8", "replace")
        currency = (_plain_str(currency) or "").strip().upper()
        if not (len(currency) == 3 and currency.isascii()
                and currency.isalpha()):
            currency = ""
        if self._is_dead() or _exact_int(
                _cfg_attr(self.cfg, "login")) != _cfg_login0 \
                or _plain_str(_cfg_attr(self.cfg, "server")) \
                != _cfg_server0:
            raise MT5Unavailable(
                "feed identity changed during account read")
        # Identity TOCTOU (feed14a audit): a money property
        # flipping login/trade_mode during the reads mixed
        # two accounts in one state; the snapshot alone
        # cannot see the switch it served money from.
        if _exact_int(_attr(info, "login", 0)) != _snap_login \
                or _plain_str(_attr(info, "server")) \
                != _snap_server \
                or _trade_mode_of(info) != _snap_mode:
            raise MT5Unavailable(
                "account identity flipped during account read")
        return {
            **money,
            "currency": currency,
            "login": login if login is not None
            and 0 < login <= 999_999_999_999 else 0,
            "leverage": leverage if leverage is not None
            and 0 < leverage <= 100000 else 0,
            # Config lane: a missing/unparseable trade_mode is
            # UNKNOWN (-1), never assumed demo — the demo gate
            # must fail closed on an account it cannot classify.
            "trade_mode": _snap_mode,
        }

    def open_positions(self, symbol: str | None = None) -> list[dict]:
        """Open positions, straight from the terminal — MT5 is the
        source of truth for what is actually open."""
        if self._is_dead():
            raise MT5Unavailable("MT5 feed shut down")
        if symbol is not None:
            symbol = _plain_str(symbol)
            if not symbol or not symbol.strip() \
                    or _junk_symbol_text(symbol):
                raise MT5Unavailable(
                    f"invalid symbol {_safe_repr(symbol)}")
        mt5 = self._lib()
        try:
            raw = mt5.positions_get(
                symbol=symbol) if symbol else mt5.positions_get()
        except Exception as exc:
            raise MT5Unavailable(
                "positions_get raised: "
                + _safe_text(exc)) from exc
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during positions read")
        if raw is None:
            raise MT5Unavailable("positions_get failed")
        if type(raw) not in (list, tuple):
            # positions_get returning 123 TypeError'd on iterate;
            # a lying list subclass iterates unbounded (feed6r).
            raise MT5Unavailable(
                f"positions_get junk return: {type(raw).__name__}")
        out = []
        seen_tickets = set()
        seen_identifiers = set()
        seen_external = set()
        for p in raw:
            # A corrupt row is loud, never fabricated (junk type
            # read SHORT) and never silently skipped (a skipped
            # position is unmanaged money).
            _twin = _respelled_attr(p, {
                "ticket", "type", "volume", "price_open",
                "price_current", "sl", "tp", "symbol",
                "magic", "comment", "time", "time_update",
                "identifier", "profit", "swap", "commission",
                "external_id"})
            if _twin is not None:
                raise MT5Unavailable(
                    "positions_get corrupt row: respelled "
                    f"duplicate field {_safe_repr(_twin)} — "
                    "ambiguous position")
            ticket = _exact_int(_attr(p, "ticket"))
            ptype = _exact_int(_attr(p, "type"))
            volume = _fin(_attr(p, "volume"))
            entry = _fin(_attr(p, "price_open"))
            sym = _plain_str(_attr(p, "symbol"))
            if ticket is None or ticket <= 0 or ptype not in (0, 1) \
                    or volume is None \
                    or not 1e-6 <= volume <= _MAX_VOLUME \
                    or entry is None \
                    or not _MIN_PRICE <= entry <= _MAX_PRICE \
                    or not isinstance(sym, str) or not sym \
                    or (symbol is not None and sym != symbol) \
                    or ticket in seen_tickets:
                # Duplicate ticket (feed7a audit): one position
                # counted/managed twice; denormal entry price
                # exploded downstream PnL.  Both loud.
                # A foreign row in a symbol-scoped read is
                # loud (data5b audit): managing it as this
                # symbol's position is unmanaged money.
                raise MT5Unavailable(
                    "positions_get corrupt row: "
                    f"ticket={_safe_repr(ticket)} "
                    f"type={_safe_repr(ptype)} "
                    f"volume={_safe_repr(volume)} "
                    f"symbol={_safe_repr(sym)}")
            seen_tickets.add(ticket)

            def _level(name, p=p, ticket=ticket):
                v = _fin(_attr(p, name, 0))
                if v is None or v < 0 or v > _MAX_PRICE \
                        or 0 < v < _MIN_PRICE:
                    raise MT5Unavailable(
                        f"positions_get corrupt {name} on "
                        f"ticket {ticket}")
                return v if v > 0 else None
            # Identity aliases (feed10a audit): a duplicate
            # identifier/external_id under distinct tickets is
            # one position counted twice.
            _absent = object()
            _raw_ident = _attr(p, "identifier", _absent)
            if _raw_ident is not _absent:
                _ident = _exact_int(_raw_ident)
                if _ident is None or _ident <= 0 \
                        or _ident in seen_identifiers:
                    raise MT5Unavailable(
                        "positions_get corrupt/duplicate "
                        f"identifier on ticket {ticket}")
                seen_identifiers.add(_ident)
            _raw_ext = _attr(p, "external_id", _absent)
            if _raw_ext is not _absent and _raw_ext != "":
                _ext = _plain_str(_raw_ext)
                if not _ext or _ext in seen_external:
                    raise MT5Unavailable(
                        "positions_get corrupt/duplicate "
                        f"external_id on ticket {ticket}")
                seen_external.add(_ext)
            # Junk/unbounded magic reads absent (0) — pinned
            # feed3 doctrine.
            magic = _exact_int(_attr(p, "magic", 0))
            if magic is None or magic < 0:
                magic = 0
            sl_level = _level("sl")
            tp_level = _level("tp")
            # Resting-level coherence (feed10a audit): SL/TP
            # already through price_current would have
            # triggered — the row is not one live position.
            _raw_cur = _attr(p, "price_current", _absent)
            if _raw_cur is not _absent:
                _cur = _fin(_raw_cur)
                if _cur is None or not _MIN_PRICE <= _cur \
                        <= _MAX_PRICE:
                    raise MT5Unavailable(
                        "positions_get corrupt price_current "
                        f"on ticket {ticket}")
                _long = ptype == 0
                if (sl_level is not None and (
                        sl_level >= _cur if _long
                        else sl_level <= _cur)) or (
                        tp_level is not None and (
                            tp_level <= _cur if _long
                            else tp_level >= _cur)):
                    raise MT5Unavailable(
                        "positions_get impossible resting "
                        f"SL/TP vs price_current on ticket "
                        f"{ticket}")
            comment = _attr(p, "comment", "")
            if isinstance(comment, (bytes, bytearray)):
                comment = bytes(comment).decode("utf-8", "replace")
            # Comment is broker text riding into logs and
            # Telegram (feed9a audit): flatten control/bidi,
            # redact secret shapes, bound the length.  The
            # owner's GS_ adoption comments pass untouched.
            comment = _safe_text(
                _plain_str(comment) or "", limit=128)
            open_time = _attr(p, "time")
            if isinstance(open_time, datetime):
                # Plain + bounded (feed7a audit): a future /
                # ancient / lying-subclass stamp served as
                # position age evidence.
                _plain_open = _plain_dt(open_time)
                if _plain_open is None:
                    open_time = None
                else:
                    _aware_open = _aware_utc(_plain_open)
                    open_time = _plain_open if _aware_open \
                        is not None and _EPOCH_FLOOR_S \
                        < _aware_open.timestamp() \
                        <= time.time() + _FUTURE_SKEW_S else None
            else:
                _ot = _exact_int(open_time)
                open_time = _ot if _ot is not None \
                    and _EPOCH_FLOOR_S < _ot \
                    <= time.time() + _FUTURE_SKEW_S else None
            # Identity TOCTOU (feed14a audit): a comment
            # property flipping ticket/symbol during the row
            # reads mixed two positions in one row.
            if _exact_int(_attr(p, "ticket")) != ticket \
                    or _plain_str(_attr(p, "symbol")) != sym \
                    or _exact_int(_attr(p, "type")) != ptype:
                raise MT5Unavailable(
                    "positions_get identity flipped during "
                    f"row read on ticket {ticket}")
            out.append({
                "ticket": ticket,
                "symbol": sym,
                "direction": 1 if ptype == 0 else -1,
                "volume": volume,
                "entry_price": entry,
                "sl": sl_level,
                "tp": tp_level,
                "magic": magic,
                "comment": comment,
                "open_time": open_time,
            })
        if self._is_dead():
            raise MT5Unavailable(
                "MT5 feed shut down during positions read")
        return out

    # ------------------------------------------------------ bar boundaries
    @staticmethod
    def closed_bar_close(tf: str, tick_time) -> pd.Timestamp:
        """Close of the latest bar that had CLOSED by ``tick_time``.

        Intraday bars up to H1 align to UTC boundaries.  The
        server-stamped frames do not: H4 opens 17:00/21:00/
        01:00... ET, D1 closes 17:00 ET on its session day,
        W1's period ends Sunday 17:00 ET (server midnight),
        MN1's at 17:00 ET on the month's last calendar day.
        The old UTC floors (D1 midnight, W1 Monday 00:00, MN1
        month-start 00:00) released forming bars as closed
        hours after they opened — the Monday-open lane fixed
        the runner's due logic stamp-side; this helper now
        agrees (dayroll lane 2026-12-13).  H2/M3 are derived
        engine frames on UTC alignment and keep UTC floors.
        """
        # Only a real datetime / datetime string is a tick
        # stamp (data5b audit): a numeric epoch read as
        # nanoseconds landed in 1970 and a date-only string
        # guessed midnight.
        if isinstance(tick_time, bool) or not isinstance(
                tick_time, (datetime, str)) or (
                isinstance(tick_time, str) and not re.match(
                    r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}"
                    r"[ T]\d{1,2}:\d{2}",
                    _plain_str(tick_time) or "")):
            # Date-only guessed midnight, time-only guessed
            # today (feed8a/9a audit).
            raise ValueError(
                "closed_bar_close junk tick_time "
                + _safe_repr(tick_time))
        try:
            ts = pd.Timestamp(
                _plain_str(tick_time)
                if isinstance(tick_time, str) else tick_time)
            if pd.isna(ts) or not 2000 <= ts.year <= 2100:
                raise ValueError("degenerate stamp")
            # Evil tzinfo must surface as the named ValueError,
            # never a raw crash from inside the calendar math.
            _aware = _aware_utc(ts.to_pydatetime())
            if _aware is None:
                raise ValueError("degenerate stamp")
            ts = pd.Timestamp(_aware)
        except Exception:  # noqa: BLE001 - named refusal below
            # Parse errors echo the raw stamp (feed10a audit:
            # a token riding a junk date leaked verbatim).
            raise ValueError(
                "closed_bar_close junk tick_time "
                + _safe_repr(tick_time)) from None
        tf = _plain_str(tf)
        if tf is None:
            raise ValueError(
                f"closed_bar_close unknown TF {_safe_repr(tf)}")
        if tf in ("H4", "D1", "W1", "MN1"):
            from datetime import time as _time_cls
            from zoneinfo import ZoneInfo
            ny_tz = ZoneInfo("America/New_York")
            aware = ts.to_pydatetime()
            if aware.tzinfo is None:
                aware = aware.replace(tzinfo=timezone.utc)
            ny = aware.astimezone(ny_tz)
            if tf == "H4":
                anchor = ny.replace(hour=17, minute=0, second=0,
                                    microsecond=0)
                if anchor > ny:
                    anchor -= timedelta(days=1)
                steps = int((ny - anchor).total_seconds()) // (4 * 3600)
                close = anchor + timedelta(hours=4 * steps)
            elif tf == "D1":
                from ..live.market_hours import last_market_close
                last = last_market_close(aware)
                if last is None:
                    raise ValueError(
                        "closed_bar_close D1 degenerate clock")
                session_day = last.astimezone(ny_tz).date()
                close = datetime.combine(session_day, _time_cls(17, 0),
                                         tzinfo=ny_tz)
            elif tf == "W1":
                sunday = ny.date() - timedelta(
                    days=(ny.weekday() + 1) % 7)
                close = datetime.combine(sunday, _time_cls(17, 0),
                                         tzinfo=ny_tz)
                if close > ny:
                    close -= timedelta(days=7)
            else:  # MN1
                import calendar as _cal
                last_day = _cal.monthrange(ny.year, ny.month)[1]
                close = datetime.combine(
                    ny.date().replace(day=last_day), _time_cls(17, 0),
                    tzinfo=ny_tz)
                if close > ny:
                    prev = ny.date().replace(day=1) - timedelta(days=1)
                    close = datetime.combine(prev, _time_cls(17, 0),
                                             tzinfo=ny_tz)
            return pd.Timestamp(close.astimezone(timezone.utc))
        if tf not in TF_MINUTES:
            raise ValueError(f"closed_bar_close unknown TF {_safe_repr(tf)}")
        minutes = TF_MINUTES[tf]
        return ts.floor(f"{int(minutes)}min")

_TICK_CANONICAL = frozenset({
    "symbol", "bid", "ask", "mid", "spread", "time",
    "tick_volume", "real_volume", "volume",
    "volume_real", "flags", "last", "type"})


def _valid_tick(tick, expected_symbol=None) -> bool:
    """Deliverable-tick floor (feed4a audit): bid/ask alone
    are not enough — a NaN/inconsistent mid, negative or
    mismatched spread, inf/fractional volume, junk/foreign
    symbol, sub-resolution price, or ancient stamp each make
    the print absent evidence, never a delivered tick."""
    _restore_judges16()
    if not isinstance(tick, dict):
        return False
    # Underlying values only (feed6r audit): a dict subclass
    # whose get() lies validated good values while [] — what
    # handlers read — carried junk.  perf22c: dict.get /
    # dict.__contains__ inline (no per-tick closures).
    # Respelled twins beside canonical keys (feed9a audit):
    # Symbol=EURUSD beside symbol=XAUUSD validated gold.
    if _respelled_key(dict.keys(tick),
                      _TICK_CANONICAL) is not None:
        return False
    if type(tick) is not dict and _respelled_attr(
            tick, _TICK_CANONICAL) is not None:
        # Dict-subclass class attr/descriptor dissent
        # beside the stored print (feed16a audit).
        return False
    # Nested/container/phrase dissent in an extra value
    # (feed13a audit) beside the healthy print.
    for _pass17 in range(2):
        for _k, _v in dict.items(tick):
            if _k not in _TICK_CANONICAL and (
                    _phrase_dissent13(_v)
                    or _extra_dissent15(_v)
                    or _nested_dissent13(
                        _v, _single_norm13)):
                return False
    ts = dict.get(tick, "time")
    # pd.NaT is a datetime subclass: check NaT first, or the
    # corrupt print passes and redelivers every spin.  Exact
    # numeric epoch stamps stay legal (generic pump feeds).
    if ts is None or ts is pd.NaT:
        return False
    if isinstance(ts, datetime):
        # Plain rebuild (feed6r audit): a subclass whose
        # timestamp()/year lies read ancient as live.
        ts = _plain_dt(ts)
        if ts is None or not 2000 <= ts.year <= 2100:
            return False
    elif (_ts_fin := _fin(ts)) is None \
            or not 946684800 < _ts_fin < 4102444800:
        return False
    # Future stamp (data4b audit): one 2099 print delivered,
    # then every real tick read out-of-order and the pump was
    # blind forever.  Same 60s skew bound as tick(): broker
    # clock residual after offset calibration is real, and a
    # tighter bound blinds the pump on an honest stream.
    try:
        stamp = ts.timestamp() if isinstance(ts, datetime) \
            else _ts_fin
        if isinstance(ts, datetime) and ts.tzinfo is None:
            stamp = ts.replace(tzinfo=timezone.utc).timestamp()
    except Exception:  # noqa: BLE001 - corrupt stamp absent
        return False
    now_s = time.time()
    if stamp is None or stamp > now_s + _FUTURE_SKEW_S \
            or stamp < now_s - _MAX_TICK_AGE_S:
        return False
    bid, ask = _fin(dict.get(tick, "bid")), _fin(dict.get(tick, "ask"))
    # Locked bid==ask is a degenerate spread (data5b audit).
    if bid is None or ask is None or bid < _MIN_PRICE \
            or ask <= bid or ask > _MAX_PRICE \
            or _spread_degenerate(bid, ask):
        return False
    if dict.__contains__(tick, "mid") and dict.get(tick, "mid") is not None:
        mid = _fin(dict.get(tick, "mid"))
        # Midpoint, not merely inside the spread (feed10a
        # audit): mid=bid claimed zero-friction mid pricing.
        if mid is None or abs(
                mid - (bid + (ask - bid) / 2.0)) > max(
                    1e-9, 1e-9 * ask):
            return False
    if dict.__contains__(tick, "last") and dict.get(tick, "last") is not None:
        last = _fin(dict.get(tick, "last"))
        mid = bid + (ask - bid) / 2.0
        if last is None or last < 0 or last > _MAX_PRICE \
                or (last > 0 and abs(last - mid)
                    > _MAX_TICK_JUMP_FRACTION * mid):
            return False
    if dict.__contains__(tick, "flags") and dict.get(tick, "flags") is not None:
        flags = _exact_int(dict.get(tick, "flags"))
        if flags is None or not 0 <= flags <= 2 ** 31:
            return False
    if dict.__contains__(tick, "spread") and dict.get(tick, "spread") is not None:
        spread = _fin(dict.get(tick, "spread"))
        if spread is None or spread < 0 or abs(
                spread - (ask - bid)) > max(
                    1e-9, 1e-9 * ask):
            return False
    _vols = {}
    for name in ("tick_volume", "real_volume", "volume",
                 "volume_real"):
        if dict.__contains__(tick, name) \
                and dict.get(tick, name) is not None:
            vol = _fin(dict.get(tick, name))
            if vol is None or not 0 <= vol <= _MAX_VOLUME \
                    or vol % 1 != 0:
                return False
            _vols[name] = vol
    # Alias pairs must agree (feed10a audit): tick_volume=10
    # beside volume=999 validated both claims at once.
    # perf22c: compare the already-validated _fin values.
    for a, b in (("tick_volume", "volume"),
                 ("real_volume", "volume_real")):
        if a in _vols and b in _vols and _vols[a] != _vols[b]:
            return False
    if dict.__contains__(tick, "symbol") and dict.get(tick, "symbol") is not None:
        symbol = _plain_str(dict.get(tick, "symbol"))
        # An all-whitespace symbol is junk dress (isspace),
        # so the strip() read is subsumed by the junk check.
        if not symbol or _junk_symbol_text(symbol):
            return False
        if expected_symbol is not None and symbol != (
                expected_symbol
                if type(expected_symbol) is str
                else _plain_str(expected_symbol)):
            return False
    return True


# Captured judge/vocab originals for pin/restore
# (feed16a audit); see _restore_judges16.
_JUDGES16 = tuple(
    (_name, globals()[_name]) for _name in (
        "_CONFUSABLE13", "_decoded_spellings13",
        "_fee18_bad", "_fee18_identity",
        "_fed19_bad", "_fed19_identity",
        "_FED19_AUTH19",
        "_FEE18_AUTH18", 
        "_fold_key_text13", "_health_authority16",
        "_honest_norm13", "_nested_dissent13",
        "_phrase_dissent13", "_redact_encoded13",
        "_snapshot_tz13", "_strip_invisible13",
        "_untag13", "_HOMOGLYPHS", "_LEET",
        "_KEY_VARIANTS_CACHE", "_RESPELLED_FOLDED_CACHE",
        "_CACHE_SEAL17",
        "_RESPELLED_ID_CACHE", "_HONEST_TELEMETRY",
        "_AUTHORITY_PHRASE15", "_SECRET_PATTERNS",
        "_CAPITALIZED_COLUMNS", "_TICK_CANONICAL",
        "_key_variants", "_respelled_key",
        "_respelled_scan", "_obj_keys",
        "_extra_dissent15", "_single_norm13",
        "_class_attr_values16", "_respelled_attr",
        "_respelled_account_attr", "_column_twin",
        "_safe_text", "_safe_repr", "_strict_json_load",
        "_connected", "_valid_tick", "_plain_str",
        "_fin", "_exact_int"))


class TickPump:
    """Delivers every NEW tick from the terminal at tick cadence.

    The MT5 Python API has no push callback, so the pump reads
    ``symbol_info_tick`` in a tight loop (default 0.25s) and calls
    ``on_tick`` for each tick that is new (later timestamp, or same
    timestamp with a changed bid/ask).  Management subscribed to the
    pump fires on the crossing tick — never on the next bar or poll.
    """

    def __init__(self, feed: MT5Feed, *,
                 interval: float | None = None,
                 reconnect_after_sec: float = 120.0,
                 clock=None, sleep=None, market_open=None) -> None:
        self.feed = feed
        # Degenerate cadence/watchdog values must never kill or
        # storm the pump (runner lane 2026-12-13): a NaN interval
        # raised inside time.sleep on the first spin, a NaN
        # reconnect window compared False both ways and reconnected
        # on EVERY idle spin, a string raised at construction.
        # 0 interval stays legal (test hook / tight fake feeds).
        # Union (feed+runner lanes): an ABSENT interval falls
        # back to the feed's own sanitized cadence; an explicitly
        # unreadable one falls to the 0.25s default — never to a
        # cfg cadence the caller tried to override (a cfg 0
        # would busy-spin on a NaN the caller meant to bound).
        def _cadence(value):
            v = _fin(value)
            return v if v is not None and 0.0 <= v <= 60.0 else None
        if interval is None:
            self.interval = _cadence(
                getattr(getattr(feed, "cfg", None),
                        "tick_interval", None))
        else:
            self.interval = _cadence(interval)
        if self.interval is None:
            self.interval = 0.25
        self._stopped = False
        self.delivered = 0
        # Mid-run disconnect watchdog: no NEW tick for this long
        # while the market is open -> feed.reconnect(), throttled
        # to one attempt per window.  Weekend silence is the
        # calendar pause, never a reconnect storm.
        _reconnect = _fin(reconnect_after_sec)
        self.reconnect_after_sec = _reconnect \
            if _reconnect is not None \
            and 5.0 <= _reconnect <= 86400.0 else 120.0
        self._clock = clock if callable(clock) else time.monotonic
        self._sleep = sleep if callable(sleep) else time.sleep
        self._market_open = market_open \
            if callable(market_open) else None

    def _sound_tick(self, tick) -> bool:
        """A deliverable tick: dict, real datetime, finite
        positive bid/ask with ask >= bid.  Anything else is
        absent evidence — a junk tick (missing keys, string
        time, NaN bid) used to raise KeyError/TypeError OUTSIDE
        the pump's guards and kill the engine, and a NaN bid
        never compared equal so the same stale tick redelivered
        forever (runner lane 2026-12-13)."""
        # Union (feed+runner lanes): feed's _valid_tick is the
        # one seam — it also rejects pd.NaT (a datetime subclass
        # whose comparisons are False both ways, so the corrupt
        # print redelivered every spin) and keeps exact numeric
        # epoch stamps legal (generic pump feeds).  The
        # feed's own symbol is the expected series: a foreign
        # print is absent evidence (feed4a audit).
        # The feed's proven symbol, not the raw cfg claim
        # (feed9a audit): cfg mutated to a foreign
        # non-explicit symbol re-labelled that series as
        # this pump's gold stream.
        feed_symbol = getattr(self.feed, "_feed_symbol", None)
        if callable(feed_symbol):
            try:
                expected = feed_symbol()
            except Exception:  # noqa: BLE001 - unsound
                return False
            if expected is None:
                return False
        else:
            expected = _plain_str(_cfg_attr(
                _cfg_attr(self.feed, "cfg"), "symbol"))
            if expected and not _gold_symbol_name(expected) \
                    and _cfg_attr(_cfg_attr(
                        self.feed, "cfg"),
                        "symbol_explicit") is not True:
                return False
        return _valid_tick(tick, expected_symbol=expected or None)

    @staticmethod
    def _tick_stamp(tick) -> float:
        """Epoch seconds for ordering; naive stamps read as UTC
        (mixing naive/aware datetimes raised TypeError in the
        dedupe compare and killed the pump)."""
        ts = dict.get(tick, "time") if isinstance(tick, dict) \
            else tick["time"]
        if isinstance(ts, (int, float)) and not isinstance(
                ts, bool):
            return _fin(ts)
        ts = _plain_dt(ts)
        if ts is None:
            return float("nan")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.timestamp()

    def _interval_now(self) -> float:
        """Cadence re-validated at use (feed5a audit): a
        mutated interval=NaN reached the fallback real sleep
        and ValueError killed the pump it was meant to save."""
        v = _fin(getattr(self, "interval", None))
        return v if v is not None and 0.0 <= v <= 60.0 else 0.25

    def _reconnect_after_now(self) -> float:
        v = _fin(getattr(self, "reconnect_after_sec", None))
        return v if v is not None and 5.0 <= v <= 86400.0 \
            else 120.0

    def _sleep_safe(self) -> None:
        """Cadence sleep that never kills the pump: an injected
        sleep raising (or a degenerate interval reaching the
        real one) falls back to a bounded real sleep instead of
        a busy spin or a dead engine.  KeyboardInterrupt still
        propagates — the owner's stop stays a stop."""
        interval = self._interval_now()
        try:
            self._sleep(interval)
        except KeyboardInterrupt:
            raise
        except Exception:  # noqa: BLE001 - pump survives
            _log.warning("tick pump sleep failed; real sleep",
                         exc_info=True)
            time.sleep(min(max(interval, 0.01), 1.0))

    def _now(self) -> float | None:
        """Monotonic read, or None when the clock is unreadable
        (raising / NaN / string): watchdog math on a corrupt
        clock must abstain, never storm or kill."""
        try:
            v = self._clock()
        except Exception:  # noqa: BLE001 - pump survives
            return None
        return _fin(v)

    def stop(self) -> None:
        self._stopped = True

    @staticmethod
    def _idle(on_idle) -> None:
        """Run the idle hook; an idle failure never kills the pump."""
        if on_idle is None:
            return
        try:
            on_idle()
        except Exception:
            pass

    def run(self, on_tick, *, max_ticks: int | None = None,
            on_idle=None, on_error=None) -> int:
        """Pump ticks into ``on_tick(tick)`` until stopped / capped.

        Returns the number of ticks delivered.  A tick that is
        identical to the previous one (same time, same bid/ask) is
        not delivered twice.  ``on_tick`` raising :class:`StopIteration`
        stops the pump cleanly.

        ``on_idle`` (optional): called whenever the loop spins
        without a new tick (no tick at all, or a duplicate of the
        previous one).  Command polling lives here: with the
        market closed the terminal returns the same stale tick
        forever, so a poller that only runs inside ``on_tick``
        never fires and the engine goes deaf to /status.  An
        idle failure never kills the pump.

        ``on_error`` (optional): called with the exception for
        every tick/feed failure the pump survives.  A bad tick or
        a failed terminal read must NEVER kill the pump: before
        this hook, any exception out of ``on_tick`` (or out of
        ``feed.tick()``) propagated out of ``run()`` and the whole
        engine stopped with nothing sent to Telegram — a dead
        engine indistinguishable from a deaf one (2026-12-04 live
        defect: startup ping landed, then four commands and zero
        replies).  Now the pump reports the error and keeps going;
        the caller journals / alerts from ``on_error``.
        """
        if not callable(on_tick):
            raise TypeError("TickPump.run on_tick not callable")
        # Cap is an exact non-negative int or no cap.  A junk
        # cap (NaN/string/bool/float) REFUSES loudly (feed lane):
        # runner lane read it as no-cap, but a capped run
        # silently becoming uncapped is the dangerous direction
        # — NaN compared False forever and the pump ran past
        # its bound.  Negative clamps to 0 (deliver nothing).
        if max_ticks is not None:
            cap = _exact_int(max_ticks)
            if cap is None:
                raise ValueError(f"invalid max_ticks {_safe_repr(max_ticks)}")
            max_ticks = max(cap, 0)
        # delivered is PER RUN: a reused pump (restart loop)
        # with a cap used to break instantly on the second run
        # because the first run's count still satisfied it
        # (runner lane).  The cap counts DELIVERED ticks (the
        # long-standing contract: one handler failure does not
        # eat the cap), and consecutive handler failures are
        # bounded by the same cap so a handler failing on every
        # tick cannot spin a capped run forever (union).
        self.delivered = 0
        consec_failures = 0
        idle_spins = 0
        # Snapshot compare values: a handler mutating the
        # delivered tick's bid to junk crashed the dedupe
        # float() on the next spin (feed3 audit).
        last_bid: float | None = None
        last_ask: float | None = None
        last_stamp: float | None = None
        # Jump-cluster state (feed4a audit): prints beyond
        # the continuity band from the last delivered bid
        # are held until a sustained cluster re-anchors.
        jump_anchor: float | None = None
        jump_stamps: set = set()
        last_new_at = self._now()
        last_reconnect_at = None

        def _report(exc):
            if on_error is not None:
                try:
                    on_error(exc)
                except Exception:  # noqa: BLE001 - reporting
                    _log.debug("tick-error report failed",
                               exc_info=True)

        def _maybe_reconnect():
            nonlocal last_new_at, last_reconnect_at
            now_c = self._now()
            if now_c is None:
                return
            if last_new_at is None:
                last_new_at = now_c
                return
            if now_c < last_new_at:
                # Clock stepped backwards: silence is unknown,
                # never negative-forever (reconnect never due)
                # (feed lane).
                last_new_at = now_c
                return
            try:
                if self._market_open is not None:
                    is_open = self._market_open() is True
                    since_open = None
                else:
                    from ..live.health import OPEN_GRACE_SEC
                    from ..live.market_hours import (
                        seconds_since_market_open,
                        xauusd_market_open,
                    )
                    is_open = xauusd_market_open() is True
                    since_open = seconds_since_market_open()
                    if is_open and since_open is not None \
                            and since_open <= OPEN_GRACE_SEC:
                        # Open grace (health's rule): the first
                        # tick may legitimately lag the
                        # Sunday/daily open; reconnecting into it
                        # churns the terminal at the exact open
                        # moment.
                        return
            except Exception:  # noqa: BLE001 - pump survives
                # A raising calendar read used to kill the pump
                # outright; unreadable calendar = abstain.
                _log.warning("tick pump market-open read failed",
                             exc_info=True)
                return
            if not is_open:
                # Silence across a closure is the calendar pause,
                # never feed death: the silence clock resets
                # while closed, so a weekend-running engine does
                # not reconnect on the first duplicate tick after
                # the Monday open (Monday-open lane 2026-12-13).
                last_new_at = now_c
                return
            reconnect_after = self._reconnect_after_now()
            if now_c - last_new_at < reconnect_after:
                return
            if last_reconnect_at is not None and \
                    now_c - last_reconnect_at < reconnect_after:
                return
            reconnect = getattr(self.feed, "reconnect", None)
            if not callable(reconnect):
                return
            last_reconnect_at = now_c
            try:
                result = reconnect()
                ok, msg = result if isinstance(result, tuple) \
                    and len(result) == 2 else \
                    (False, _safe_repr(result))
                _log.warning("tick pump reconnect after %.0fs "
                             "silence: ok=%s %s",
                             now_c - last_new_at, ok,
                             _safe_text(msg))
            except Exception:  # noqa: BLE001 - pump survives
                _log.warning("tick pump reconnect failed",
                             exc_info=True)

        while not self._stopped:
            if max_ticks is not None and (
                    self.delivered >= max_ticks
                    or consec_failures >= max_ticks
                    or idle_spins > 10000):
                # Capped run bound: junk/None/duplicate spins
                # never deliver, so without this a capped pump
                # on a dead feed spins forever (battery9: small-
                # int tick stamps rejected as junk, cap unreached).
                # Uncapped live pump idles forever by design.
                break
            try:
                tick = self.feed.tick()
            except Exception as exc:  # noqa: BLE001 - one bad read
                # never kills the pump; reported via on_error.
                _report(exc)
                # A terminal that errors on every read must not
                # starve the idle hook: command polling lives in
                # on_idle, so a raising feed used to silence the
                # poller while the pump looked alive.
                idle_spins += 1
                self._idle(on_idle)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            if tick is None:
                idle_spins += 1
                self._idle(on_idle)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            if isinstance(tick, dict):
                # Plain snapshot (feed6r audit): validate and
                # deliver the underlying values, never a lying
                # container whose get()/[] disagree.  Always
                # copy (feed7a audit): a feed reusing one dict
                # mutated the already-delivered record in
                # place (aliasing).
                _tick_snapshot = _dict_snapshot(tick)
                tick = _tick_snapshot \
                    if _tick_snapshot is not None else {}
            if not self._sound_tick(tick):
                # Junk tick = absent evidence, reported once per
                # spin through on_error, never delivered, never
                # fatal (see _sound_tick).
                # Non-dict junk (list/str) is unsound too —
                # dict.get on it raised TypeError OUTSIDE
                # the guards and killed the pump (battery53).
                _fields = tick if isinstance(tick, dict) else {}
                _report(ValueError(
                    "unsound tick ignored: bid="
                    + _safe_repr(dict.get(_fields, "bid"))
                    + " ask="
                    + _safe_repr(dict.get(_fields, "ask"))
                    + " symbol="
                    + _safe_repr(dict.get(_fields, "symbol"))))
                idle_spins += 1
                self._idle(on_idle)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            stamp = self._tick_stamp(tick)
            if last_stamp is not None and stamp < last_stamp:
                # Out-of-order print: delivering it regresses
                # `last` and the next real tick redelivers —
                # ping-pong management on stale prices.  The
                # watchdog must still run: one future print
                # blinded the pump ~5min with no recovery.
                idle_spins += 1
                self._idle(on_idle)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            if last_bid is not None and stamp == last_stamp \
                    and _fin(dict.get(tick, "bid")) == last_bid \
                    and _fin(dict.get(tick, "ask")) == last_ask:
                idle_spins += 1
                self._idle(on_idle)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            bid_now = _fin(dict.get(tick, "bid"))
            if last_bid is not None and bid_now is not None \
                    and abs(bid_now - last_bid) \
                    > _MAX_TICK_JUMP_FRACTION * last_bid:
                # Continuity (feed4a audit): 4000 -> 40000 ->
                # 40 prints delivered and managed positions
                # on air.  Hold jump prints; a sustained
                # cluster at the new level re-anchors and
                # delivers, a lone print never does.  Held
                # prints neither advance the dedupe stamp
                # nor reset the silence watchdog.
                if jump_anchor is not None and abs(
                        bid_now - jump_anchor) \
                        <= _MAX_TICK_JUMP_FRACTION * jump_anchor:
                    pass
                else:
                    jump_anchor = bid_now
                    jump_stamps = set()
                # Distinct stamps confirm (feed6r audit): one
                # frozen jump print re-polled confirmed itself
                # and delivered after three spins.
                jump_stamps.add(stamp)
                if len(jump_stamps) < _JUMP_CONFIRM_PRINTS:
                    _report(ValueError(
                        f"jump tick held: bid={bid_now} vs "
                        f"last delivered {last_bid}"))
                    idle_spins += 1
                    self._idle(on_idle)
                    _maybe_reconnect()
                    self._sleep_safe()
                    continue
                jump_anchor = None
                jump_stamps = set()
            else:
                jump_anchor = None
                jump_stamps = set()
            advanced = last_stamp is None or stamp > last_stamp
            last_bid = bid_now
            last_ask = _fin(dict.get(tick, "ask"))
            last_stamp = stamp
            now_c = self._now()
            if now_c is not None and advanced \
                    and stamp >= time.time() - 3600.0:
                # Same-stamp quote changes (ancient tick
                # alternating bid/ask) must not reset the
                # silence watchdog forever; neither may an
                # advancing-but-stale stamp (feed4a audit).
                last_new_at = now_c
            try:
                on_tick(tick)
            except StopIteration:
                break
            except Exception as exc:  # noqa: BLE001 - one bad tick
                # never kills the pump; reported via on_error.
                consec_failures += 1
                _report(exc)
                _maybe_reconnect()
                self._sleep_safe()
                continue
            consec_failures = 0
            idle_spins = 0
            self.delivered += 1
            # Watchdog on the delivered path too (data4b audit):
            # same-stamp ticks delivering forever never reached
            # the idle watchdog, so a frozen-stamp stream never
            # reconnected once future prints were refused.
            _maybe_reconnect()
            self._sleep_safe()
        return self.delivered
