"""Real-data loaders for the vertical slice.

Sources (all real, no fabricated bars):
- H1 / M15 / M5: repo OANDA XAUUSD CSVs (``data/OANDA_XAU_USD_*.csv``).
- M1: Dukascopy bid M1 (``xauusd_bid_m1_YYYY_MM.csv``), UTC, one file
  per calendar month.  M1 is NEVER manufactured from M5/M15/H1
  (charter §3.3, blueprint §4.2).
- D1 / H4 / H2: aggregated from CLOSED H1 bars only (a higher
  timeframe is composed of complete lower bars; aggregation from
  complete lower bars is the charter's own rule, §3.3).  Never from
  a higher timeframe.
- M30: aggregated from CLOSED M15 bars only (two M15 bars).
- M3: aggregated from CLOSED M1 bars only (three M1 bars).

Closed-bar rule (no lookahead): a bar opening at ``t`` with duration
``d`` is closed iff ``t + d <= as_of``.  ``load_frames`` returns only
closed bars for every timeframe — including the derived ones: a
derived bar whose window has not closed by ``as_of`` is dropped
(the forming day/hour is not in the frame).  A window with NO lower
bars produces NO derived bar (the gap is a named absence, never
forward-filled).
"""
from __future__ import annotations

import base64 as _b64
import codecs as _codecs
import datetime as _dt
import functools as _functools
import hashlib
import html as _html
import io
import itertools
import math
import os
import re
import stat
import threading
import unicodedata
from pathlib import Path
from urllib.parse import unquote as _unquote

import numpy as np
import pandas as pd

TF_MINUTES = {"D1": 1440, "H4": 240, "H2": 120, "H1": 60, "M30": 30,
              "M15": 15, "M5": 5, "M3": 3, "M1": 1}
# The nine timeframes, top of the ladder first.
NINE_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5", "M3", "M1")
# The original five-timeframe slice; kept as an alias (the nine are
# the slice now).
SLICE_TFS = NINE_TFS
# One step above each timeframe on the nine-ladder (D1 has no higher
# timeframe in the slice — it is its own context).
ABOVE_TF = {"H4": "D1", "H2": "H4", "H1": "H2", "M30": "H1",
            "M15": "M30", "M5": "M15", "M3": "M5", "M1": "M3"}
# Magnitude caps (shared with charts): a finite-but-absurd print
# (gold at 1e308) is corrupt, not a measurement — downstream
# arithmetic on it overflows into fabricated R/ATR values.
MAX_PRICE = 1e7
MAX_VOLUME = 1e15
#: Below the smallest measured point (1e-7) a price/spread is
#: an epsilon/denormal fabrication, not a measurement
#: (backtest.data._MIN_PRICE doctrine, data8a: sound_bars
#: served a 1e-320 bar whose geometry was internally ok).
MIN_PRICE = 1e-7
#: A bar frame / csv wider than this is poison, not tape:
#: honest frames carry OHLCV + a handful of extras.
MAX_FRAME_COLUMNS = 256
MAX_CSV_COLUMNS = 64
#: Loader csv byte/line caps: honest multi-year M1/H1 csvs are
#: single-digit MB with <200-char rows; an unbounded read is a
#: hang/OOM vector, a huge field is corrupt tape (data8a).
MAX_CSV_BYTES = 256 * 1024 * 1024
MAX_CSV_LINE = 8192

_NULLABLE_NUMERIC = {
    "Float32", "Float64",
    "Int8", "Int16", "Int32", "Int64",
    "UInt8", "UInt16", "UInt32", "UInt64"}


def plain_numeric_dtype(dtype, *, nullable: bool = True) -> bool:
    """A dtype whose stored values ARE the measurement: plain
    numpy int/uint/float32/float64, or (optionally) pandas'
    own nullable numeric dtypes verified against the canonical
    dtype object.  Category/sparse/custom-extension dtypes
    dress claimed values over stored junk (an evil array's
    __array__ minting 2000 over a stored 10), float16 silently
    re-prices at integer spacing near gold, and longdouble
    claims precision the float64 conversion then destroys —
    all absent, never coerced (data8a)."""
    try:
        if isinstance(dtype, np.dtype):
            if dtype.kind == "f":
                return dtype.itemsize in (4, 8)
            return dtype.kind in "iu" and dtype.itemsize <= 8
        if not nullable:
            return False
        name = dtype.name
        if name not in _NULLABLE_NUMERIC:
            return False
        canonical = pd.api.types.pandas_dtype(name)
        return type(dtype) is type(canonical) and dtype == canonical
    except Exception:  # noqa: BLE001 - lying dtype attrs are absent
        return False


def plain_tz(tz) -> bool:
    """A timezone whose offset identity is proven: exact
    ``datetime.timezone`` / ``ZoneInfo``, or a pytz zone that
    is the canonical object for its name.  A tzinfo subclass
    claiming "UTC" while shifting +14 (or flipping its offset
    between the check and the conversion) is a forged clock
    (data8a); a spoofed ``__module__``/``zone`` cannot pass
    the identity check."""
    if tz is None:
        return False
    if type(tz) is _dt.timezone:
        return True
    try:
        from zoneinfo import ZoneInfo
        if type(tz) is ZoneInfo:
            return ZoneInfo(tz.key) is tz
    except Exception:  # noqa: BLE001
        return False
    try:
        import pytz
        zone = tz.zone
        return type(zone) is str and pytz.timezone(zone) is tz
    except Exception:  # noqa: BLE001
        return False


def epoch_ns(index):
    """Nanosecond epoch values for a DatetimeIndex, whatever
    its stored resolution: asi8 returns values in the index's
    OWN unit, so an s/ms/us-resolution honest frame (pandas 3
    defaults, yfinance/read_csv dress) read as ns was refused
    by every grid gate — and the loader gates preserved the
    unit, poisoning downstream (data13a).  None when the
    instants cannot be represented in ns (absent clock)."""
    try:
        return index.as_unit("ns").asi8.astype("int64")
    except Exception:  # noqa: BLE001 - unrepresentable clock
        return None


def plain_str(v) -> str | None:
    """``v`` as its underlying plain str, or None.  A str subclass
    whose __eq__/__hash__/__str__ claim another value (a timeframe,
    a structure, a playbook) is read as what it IS, never the lie:
    the lie serialized downstream as a different fact than the
    check that admitted it (intel6a)."""
    return str.__str__(v) if isinstance(v, str) else None


def clean_text(v, cap: int, *, allow_empty: bool = False,
               multiline: bool = False) -> str | None:
    """Bounded plain text or None: no controls, no bidi/format
    (Cf) or surrogate characters — a label that renders as a
    different label is a fabricated label.  Combining marks,
    variation selectors and NFKC-respelled text (fullwidth
    "Ｍ１５") are likewise refused: they render as one identity
    and compare as another (data7b)."""
    plain = plain_str(v)
    cap = exact_int(cap, 0, 10**7)
    if plain is None or cap is None or len(plain) > cap:
        return None
    if not allow_empty and not plain:
        return None
    if unicodedata.normalize("NFKC", plain) != plain:
        return None
    for c in plain:
        if ord(c) < 32 or ord(c) == 127:
            if not (multiline and c in "\n\t"):
                return None
        elif unicodedata.category(c) in ("Cf", "Cs", "Mn", "Me"):
            return None
    return plain


# Leet/homoglyph letter classes: "t0ken", "passw0rd" and a
# Cyrillic-o "token" are the same credential key as "token"
# (intel9b); a quoted JSON key, an encoded separator
# ("token%3D...", "token&#61;...") and a bare credential shape
# (AKIA..., ghp_..., sk-...) leak exactly as the plain form did.
_FLEX_LETTERS = {
    "a": "a4@\u0430\u03b1", "b": "b8\u0432\u03b2",
    "c": "c\u0441", "e": "e3\u0435\u03b5", "g": "g9",
    "h": "h\u04bb\u043d", "i": "i1!\u0456\u03b9\u0131",
    "k": "k\u043a\u03ba", "l": "l1\u0142", "m": "m\u043c",
    "n": "n\u03b7", "o": "o0\u043e\u03bf\u00f8\u0585",
    "p": "p\u0440\u03c1", "r": "r", "s": "s5$\u0455",
    "t": "t7\u0442\u03c4", "u": "u\u03c5", "v": "v\u03bd",
    "w": "w\u03c9", "x": "x\u0445\u03c7", "y": "y\u0443",
}


def _flex_key(key: str) -> str:
    # Optional dressing between EVERY letter: "tok.en",
    # "api/key", "pass word" and an entity/percent-encoded
    # letter ("&#x74;oken") are the same credential key as
    # the plain spelling (reader10c).
    sep = r"(?:[\s_.\-/]|%(?:25)*(?:5f|2d|20|2e|2f))*"
    letters = []
    for c in key.replace(" ", ""):
        cls = _FLEX_LETTERS.get(c, c)
        letters.append(
            f"(?:[{cls}]|&#x?[0-9a-f]+;|%(?:25)*[0-9a-f]{{2}}"
            f"|\\\\u[0-9a-f]{{4}})")
    return sep.join(letters)


_SECRET_KEYS = (
    "api key", "access token", "refresh token", "auth token",
    "client secret", "api secret", "secret key", "access key",
    "private key", "session key", "authorization", "credentials",
    "credential", "passphrase", "passcode", "password", "passwd",
    "secret", "token", "cookie", "session", "bearer", "jwt",
    "auth", "signing key", "encryption key", "master key",
    "seed phrase", "mnemonic", "private seed", "ssh key",
    # Synonym credential keys (data11a): Azure connection-string
    # keys, AWS secret-access-key and pwd/otp leaked plainly.
    "account key", "shared access key", "secret access key",
    "api token", "session token", "connection string",
    "pwd", "otp",
    # Synonym/plain-English credential keys (reader12c):
    # seed/pin/recovery/otp-code dress leaked plainly while
    # the chart scrub already knew these words.
    "seed words", "mnemonic phrase", "wallet seed", "seed",
    "pin code", "pin", "recovery code", "recovery key",
    "recovery phrase", "recovery", "backup code",
    "one time code", "one time pin", "verification code",
    "security code", "access code", "login code",
    "reset code", "auth code", "2fa code", "totp",
    "otp code", "sessionid", "webhook url", "webhook",
    # Key-id dress (data12a): access-key-id leaked plainly.
    "access key id", "secret key id", "api key id")
_SECRET_SEP = (r"(?:\s*(?:::|=>)\s*|\s*[:=;|>]\s*|\uff1a\s*"
               # Plain-English/parenthetical dress (data12a):
               # "token equals <v>", "password is set to <v>",
               # "token (secret): <v>" leaked plainly.
               r"|\s+equals\s+|\s+(?:is\s+)?set\s+to\s+"
               r"|\s*\([^)]{1,32}\)\s*[:=]\s*"
               r"|%(?:25)*3[da]"
               r"|&#0*(?:61|58);|&#x0*3[da];|&equals;|&colon;"
               # Double-entity dress (reader12c):
               # "token&amp;#61;<v>" decodes twice to "=".
               r"|&(?:amp;)+#0*(?:61|58);"
               r"|&(?:amp;)+(?:equals|colon);"
               r"|\t+|\s*\n\s*|\s+(?:is|was)\s+"
               r"|\s+(?:is|was)\s*[:=]\s*"
               # Plain-English dress (reader12c): "token
               # value is <v>", "the password for the
               # account is <v>", "password -- <v>".
               r"|\s+value\s*(?:is|was|[:=])\s*"
               r"|\s+for\s+(?:the\s+|my\s+|your\s+|this\s+)?"
               r"[A-Za-z0-9_-]+\s+(?:is|was)\s+"
               r"|\s+--\s+"
               # Possessive/affix/plain phrases (reader13c):
               # "the token's value is <v>", "token-value:",
               # "password hint is <v>", "secret answer:",
               # "token (the real one) is <v>" leaked plainly.
               r"|\s*['\u2019]s\s+value\s*(?:is|was|[:=])\s*"
               r"|\s*[-_]value\s*[:=]\s*"
               r"|\s+(?:hint|answer)\s*(?:is|was|[:=])\s*"
               r"|\s*\([^)]{1,32}\)\s+(?:is|was)\s+"
               r"|\s+[-\u2013\u2014]\s+|\s*->\s*)")
_SECRET_TEXT_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    # Wrapper dress (data12a): "**token** <v>", "`token`:",
    # "[token]"/"(token)"/"__password__" leaked plainly.
    r"((?:\*\*|__|\\?[\"'`\[(])?(?:"
    + "|".join(_flex_key(k) for k in _SECRET_KEYS)
    + r")s?(?:\*\*|__|\\?[\"'`\])])?" + _SECRET_SEP
    + r"(?:basic|bearer|token)?\s*)"
    + r"(?:\\?\"[^\"]*\\?\"|'[^']*'|[\"']?[^\s\"',}]+)"
    r"|(?<![A-Za-z0-9_])(" + _flex_key("bearer")
    + r"(?:\s*[:=]\s*|\s+))[A-Za-z0-9._~+/=-]{4,}"
    r"|(-----BEGIN [A-Z ]*PRIVATE KEY-----)"
    r"[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\bya29\.[A-Za-z0-9_-]{10,}\b"
    r"|\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"
    r"|\bshpat_[A-Za-z0-9]{16,}\b"
    r"|\bpypi-[A-Za-z0-9_-]{16,}\b"
    r"|\bdapi[0-9a-f]{16,}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}\b"
    r"|\b\d{6,}:[A-Za-z0-9_-]{30,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}\b"
    r"|\bAIza[A-Za-z0-9_-]{35}\b"
    r"|\bglpat-[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"
    r"|\bwhsec_[A-Za-z0-9]{16,}\b"
    r"|\b(?:hf|npm)_[A-Za-z0-9]{20,}\b"
    r"|\b(?:xai-|gsk_)[A-Za-z0-9]{20,}\b"
    r"|\bdop_v1_[a-f0-9]{32,}\b"
    # Dressed separators with a credential-length value:
    # "token, <v>", "token(<v>)", "token/<v>", "token_<v>"
    # leak exactly as "token=<v>" did (reader11c).  The value
    # floor keeps honest prose ("token, count rose") intact.
    r"|(?<![A-Za-z0-9_])((?:\*\*|__|[\" '`\[(])?(?:"
    + "|".join(_flex_key(k) for k in _SECRET_KEYS)
    + r")s?(?:\*\*|__|[\" '`\])])?\s*[,/\\(_]\s*)"
    r"[^\s\"',}]{8,}"
    # Bare-space dress (reader12c): "token <v>" / "here is
    # the token <v>" with a credential-length mixed value;
    # the length+digit floor keeps honest prose intact.
    r"|(?<![A-Za-z0-9_])((?:\*\*|__|\\?[\" '`\[(])?(?:"
    + "|".join(_flex_key(k) for k in _SECRET_KEYS)
    + r")s?(?:\*\*|__|\\?[\" '`\])])?\s+)"
    + r"(?=[^\s]*\d)(?=[^\s]*[A-Za-z])[^\s\"',}]{16,}"
    # URL-embedded credentials and webhook URLs carry the
    # secret in the address itself (reader11c).
    r"|\b[a-z][a-z0-9+.-]*://[^\s/@:]+:[^\s/@]+@[^\s]+"
    r"|\bhooks\.slack\.com/services/[^\s]+"
    r"|\bdiscord(?:app)?\.com/api/webhooks/[^\s]+"
    r"|\bGOCSPX-[A-Za-z0-9_-]{16,}\b"
    r"|\bxapp-[A-Za-z0-9-]{10,}\b")
# Markdown link/image (inline or reference-style, with its link
# definition) or raw HTML: inert in escaped HTML, live in any
# markdown/HTML consumer of the record (intel8b/9b).
_MARKUP_RE = re.compile(
    r"!?\[[^\]]*\]\s*(?:\(|\[[^\]]*\])"
    r"|^\s{0,3}\[[^\]]+\]:\s*(?:https?://|javascript:|data:|//|/)"
    r"|<[a-zA-Z/!][^>]*>|<https?://"
    r"|\b(?:javascript|vbscript):|\bdata:text/html",
    re.IGNORECASE | re.MULTILINE)


# Small-capital letters render as the plain letter and
# compare as another ("ᴛᴏᴋᴇɴ=", "ᴏᴘᴇɴ" column) — NFKC does
# not fold them (data11a).
_SMALL_CAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z"})


# Honest market/account fields whose names merely contain a
# credential stem (reader13c): "token_count=987654",
# "fencing_token: 42", "session_high=3910" were redacted as
# credentials.  Only a numeric/bool/short-enum value is
# sheltered — a credential-shaped value under the honest
# name is still a credential.
_HONEST_FIELD_RE = re.compile(
    r"(?i)\b(?:session_(?:open|high|low|close|volume|count"
    r"|index)|token_count(?:_total)?|fencing_token|pin_bar\w*"
    r"|sweep_index|planned_targets|margin_\w+"
    r"|currency(?:_pair)?|stop_loss|take_profit"
    r"|password_length|cookie_count|secret_question"
    r"|auth_method)\s*[:=]\s*"
    r"(?:\[[0-9.,\s]*\]|[0-9]+(?:\.[0-9]+)?|true|false"
    r"|[A-Za-z]{2,12})\b")
_TAIL_RE = re.compile(r"(\[redacted\])((?:\s+\S+){1,6})")


def _scrub_secret_tails(text: str) -> str:
    """Credential chunks trailing a redacted value are the
    same secret's tail (reader13c): "token = <v> <v>",
    "password is correct horse <v>", grouped "api key:
    chunk chunk chunk" leaked every chunk past the first.
    Only credential-shaped chunks (mixed letter+digit,
    >= 8) inside the next few words are scrubbed; honest
    prose after a redaction keeps its plain words."""
    def _tail(m):
        words = m.group(2).split(" ")
        out = []
        for w in words:
            core = w.strip(".,;:!?()[]{}<>\"'")
            if len(core) >= 8 and any(c.isdigit() for c in core) \
                    and any(c.isalpha() for c in core):
                out.append(w.replace(core, "[redacted]"))
            else:
                out.append(w)
        return m.group(1) + " ".join(out)
    return _TAIL_RE.sub(_tail, text)


def _redact_secrets_uncached(text: str) -> str:
    """Credential-shaped values in plain text, redacted: a
    thesis/reason/record carrying api_key=... must not ride
    into the bundle page or run record (intel8b)."""
    def _sub(m):
        prefix = next((g for g in m.groups() if g), "")
        return prefix + "[redacted]"
    # Shelter honest fields behind a sentinel absent from
    # the text, restored after redaction (reader13c).
    sentinel = next(
        (chr(c) for c in range(0xE000, 0xE100)
         if chr(c) not in text), None)
    sheltered = []
    if sentinel is not None:
        def _shelter(m):
            sheltered.append(m.group(0))
            return f"{sentinel}{len(sheltered) - 1}{sentinel}"
        text = _HONEST_FIELD_RE.sub(_shelter, text)
    out = _scrub_secret_tails(_SECRET_TEXT_RE.sub(_sub, text))
    # Respelled key dressing is the same credential key:
    # fullwidth/math-bold (data10a), small-caps, and
    # zero-width/combining marks inside the key (data11a).
    # The fold runs even when a plain secret already matched —
    # one redaction must not shield a second dressed secret.
    # Honest respelled text with no secret in it keeps its
    # original bytes.
    folded = unicodedata.normalize("NFKD", out)
    folded = folded.translate(_SMALL_CAPS)
    folded = "".join(
        c for c in folded
        if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    if folded != out and _SECRET_TEXT_RE.search(folded):
        out = _scrub_secret_tails(
            _SECRET_TEXT_RE.sub(_sub, folded))
    if sentinel is not None:
        for i, kept in enumerate(sheltered):
            out = out.replace(f"{sentinel}{i}{sentinel}", kept)
    return out


@_functools.lru_cache(maxsize=4096)
def _redact_secrets_cached(text: str) -> str:
    return _redact_secrets_uncached(text)


def redact_secrets(text: str) -> str:
    # Exact verdict memo (battery92): thesis/reason/
    # record text repeats at every bundle revalidation
    # per setup; pure in the exact text.
    if type(text) is str and len(text) <= 8192:
        return _redact_secrets_cached(text)
    return _redact_secrets_uncached(text)


def safe_text(v, cap: int, *, allow_empty: bool = False,
              multiline: bool = False) -> str | None:
    """clean_text + secret redaction, refusing markdown/HTML
    injection constructs outright (intel8b)."""
    plain = clean_text(v, cap, allow_empty=allow_empty,
                       multiline=multiline)
    # The redaction placeholders themselves are honest text,
    # not markup injection (reader13c): "<redacted>" must
    # survive a record round-trip.
    if plain is None or _MARKUP_RE.search(
            plain.replace("<redacted>", "")
            .replace("[redacted]", "")):
        return None
    return redact_secrets(plain)


def _decoded_name(plain: str) -> str:
    """Percent/entity-decoded name (bounded rounds): "%6fpen",
    "%256fpen" and "&#111;pen" are the column "open" wearing
    an encoding, one identity with it (data9a)."""
    for _ in range(8):
        nxt = _unquote(_html.unescape(plain))
        # Escape-encoded letters are the letter wearing an
        # encoding: "\\u006fpen", "\\x6fpen" and quoted-
        # printable "=6Fpen" are "open" (data10a).
        nxt = re.sub(r"\\u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(r"\\x([0-9a-fA-F]{2})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        # Long/legacy escapes (data12a): "\\U0000006fpen"
        # and "%u006fpen" are "open" wearing an encoding.
        nxt = re.sub(r"\\U([0-9a-fA-F]{8})",
                     lambda m: chr(int(m.group(1), 16))
                     if int(m.group(1), 16) < 0x110000
                     else m.group(0), nxt)
        nxt = re.sub(r"%u([0-9a-fA-F]{4})",
                     lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(
            r"=([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16))
            if chr(int(m.group(1), 16)).isalpha() else m.group(0),
            nxt)
        if nxt == plain:
            break
        plain = nxt
    return plain


def fold_key(name) -> str:
    """A record key's respelling fold: case/space/underscore/
    hyphen/confusable variants are ONE identity, so a shadow
    ``" confidence"`` beside ``confidence`` is a duplicate,
    never a second fact (intel8b)."""
    plain = plain_str(name) if isinstance(name, str) else ""
    # NFKD first: NFKC composed "w"+acute into a single
    # precomposed letter the Mn strip then missed, so a
    # combining-mark twin ("low\u0301") folded apart from
    # "low" and served beside it (data10a).
    folded = unicodedata.normalize(
        "NFKD", _decoded_name(plain or ""))
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.strip().casefold().translate(
        _CONFUSABLES).translate(_SMALL_CAPS)
    # Leet respellings are one identity too: "c0nfidence" /
    # "conf1dence" beside "confidence" is a shadow duplicate,
    # and "t0ken" is a credential key (intel9b).
    folded = folded.translate(_LEET)
    return re.sub(r"[\s_\-.\/:;|\"'()\[\]{}=]+", "", folded)


def _plain_key(k, _depth=0):
    """(ok, canonical key): a lying key subclass (eq/hash
    claiming another key) is read as its stored value, never
    allowed to overwrite/collide with the real key (intel7b)."""
    if isinstance(k, str):
        return True, plain_str(k)
    if isinstance(k, bool):
        return True, bool(k)
    if isinstance(k, int):
        return True, int.__int__(k)
    if isinstance(k, float):
        f = float.__float__(k)
        return math.isfinite(f), f
    if isinstance(k, tuple):
        if _depth > 8:
            return False, None
        parts = [_plain_key(x, _depth + 1)
                 for x in tuple.__getitem__(k, slice(None))]
        if not all(ok for ok, _ in parts):
            return False, None
        return True, tuple(v for _, v in parts)
    if isinstance(k, frozenset):
        if _depth > 8:
            return False, None
        parts = [_plain_key(x, _depth + 1)
                 for x in frozenset.__iter__(k)]
        if not all(ok for ok, _ in parts):
            return False, None
        return True, frozenset(v for _, v in parts)
    if k is None or type(k) in (bytes,):
        return True, k
    # An exact-type immutable (Timestamp, date) is honest; an
    # unknown subclass may lie about eq/hash — and a spoofed
    # __module__ ("pandas.core...") must not certify it (data7b).
    return type(k) in (pd.Timestamp, _dt.datetime, _dt.date,
                       _dt.time, _dt.timedelta), k


def plain_dict(v) -> dict | None:
    """Underlying dict with canonical plain keys, or None.  A
    dict subclass whose get/items/contains invent content reads
    as its underlying storage; duplicate keys after
    canonicalization (respelled duplicates) are absent, never
    last-wins."""
    if not isinstance(v, dict) or dict.__len__(v) > 100_000:
        return None
    out: dict = {}
    for k, val in dict.items(v):
        ok, pk = _plain_key(k)
        if not ok:
            return None
        try:
            if pk in out:
                return None
        except TypeError:
            return None
        out[pk] = val
    return out


def plain_list(v) -> list | None:
    """Underlying items of a real list/tuple, or None.  A list
    subclass whose __iter__/__len__ invent sound content reads
    as its underlying storage."""
    if isinstance(v, list):
        if list.__len__(v) > 100_000:
            return None
        return list.__getitem__(v, slice(None))
    if isinstance(v, tuple):
        if tuple.__len__(v) > 100_000:
            return None
        return list(tuple.__getitem__(v, slice(None)))
    return None


def plain_seq(v) -> list | None:
    """``plain_list`` plus real set/frozenset underlying items."""
    out = plain_list(v)
    if out is not None:
        return out
    if isinstance(v, frozenset):
        if frozenset.__len__(v) > 100_000:
            return None
        return list(frozenset.__iter__(v))
    if isinstance(v, set):
        if set.__len__(v) > 100_000:
            return None
        return list(set.__iter__(v))
    return None


def default_m1_dir() -> Path:
    """Where real Dukascopy bid M1 lives.

    Env ``GS_M1_DATA_DIR`` wins; otherwise the repo's ``data/m1``
    (one ``xauusd_bid_m1_YYYY_MM.csv`` per month).  If it is empty,
    ``_load_m1`` fails with a clear message naming how to get the
    data — M1 is never manufactured from a higher timeframe.
    """
    env = os.environ.get("GS_M1_DATA_DIR")
    if env and env.strip():
        return Path(env.strip())
    return Path(__file__).resolve().parents[2] / "data" / "m1"


def plain_tf(tf) -> str | None:
    """``tf`` as a plain known timeframe string, or None.  Every
    TF_MINUTES lookup goes through the plain value: a lying
    subclass hash/eq could otherwise mint another clock's
    duration for this clock's bars."""
    plain = plain_str(tf)
    return plain if plain in TF_MINUTES else None


def valid_tf(tf) -> bool:
    """Exact known timeframe string (unhashable junk is absent)."""
    return plain_tf(tf) is not None


_CLAIM_SYMBOLS = frozenset({
    "take", "live", "executed", "guaranteed", "golden", "hold",
    "owner", "token", "password", "secret", "bearer", "apikey",
    "auth", "credential", "cookie", "authorization"})


def canonical_symbol(v) -> str | None:
    """An instrument symbol in canonical form, or None: a
    claim/secret word dressed as the instrument (TAKE), a
    padded respelling, or junk text is not a symbol; case and
    separator spellings (xauusd, XAU/USD) are the one symbol
    XAUUSD (reader10c; charts' rule, one owner)."""
    text = clean_text(v, 64)
    if text is None or text != text.strip():
        return None
    compact = re.sub(r"[^a-z0-9]", "", text.casefold())
    # Leet-fold the compact form for the claim check only.
    folded = compact.translate(str.maketrans(
        {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "@": "a", "$": "s"}))
    if folded in _CLAIM_SYMBOLS or compact in _CLAIM_SYMBOLS:
        return None
    clean = text.replace("/", "").replace("_", "")
    if clean.endswith(".") or clean.count(".") > 1:
        # "XAUUSD." / "XAUUSD..m" is a respelled identity,
        # not the broker-suffixed symbol (reader11c).
        return None
    if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._#+\-]{0,31}", clean):
        return None
    base, dot, suffix = clean.partition(".")
    return base.upper() + dot + suffix


_MAJOR_FX = ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD",
             "USDCAD", "USDCHF")


def _symbol_band(up: str):
    """(lo, hi) honest price band for a known family, or
    None when the family is not judged here."""
    # Currency-denominated gold (reader13c): XAUJPY trades
    # near 610k, XAUINR near 340k — a 3900 print under
    # either is another series, not gold in that currency.
    if up.startswith("XAUJPY"):
        return (20000.0, 3000000.0)
    if up.startswith("XAUINR"):
        return (50000.0, 2000000.0)
    if up.startswith(("XAU", "GOLD", "GC")):
        return (200.0, 30000.0)
    if up.startswith(_MAJOR_FX):
        return (0.1, 10.0)
    if up.startswith("USDJPY") or up.endswith("JPY"):
        return (20.0, 500.0)
    if up.startswith("XAG"):
        return (2.0, 500.0)
    # Gold-scale prices under a BTC/JPY/oil/index symbol are
    # another series dressed as that instrument (reader11c).
    if up.startswith(("BTC", "XBT")):
        return (10000.0, 500000.0)
    if up.startswith(("USOIL", "XTI", "WTI", "BRENT", "UKOIL")):
        return (5.0, 300.0)
    if up.startswith(("US30", "DJ30", "NAS100", "USTEC")):
        return (5000.0, 200000.0)
    # Gold-scale prices under a metal-ETF / index-ETF / altcoin
    # symbol are another series (reader12c): GLD trades near a
    # tenth of an ounce, IAU near a hundredth, SPY/QQQ in the
    # hundreds, SOL/XRP/ADA/DOGE far below gold.
    if up.startswith("GLD"):
        return (20.0, 3000.0)
    if up.startswith("IAU"):
        return (5.0, 600.0)
    if up.startswith(("SLV", "USO")):
        return (2.0, 500.0)
    if up.startswith(("SPY", "IWM")):
        return (20.0, 2000.0)
    if up.startswith(("QQQ", "DIA")):
        return (50.0, 3000.0)
    if up.startswith(("SOL", "LTC")):
        return (1.0, 2000.0)
    if up.startswith(("XRP", "ADA")):
        return (0.01, 50.0)
    if up.startswith("DOGE"):
        return (0.001, 20.0)
    # Crosses/metals/indices/stocks (data12a): gold-scale
    # prices under EURGBP, platinum, GER40, US500 or AAPL
    # are another series dressed as that instrument.
    if up.startswith("EURGBP"):
        return (0.5, 2.0)
    if up.startswith("XPT"):
        return (200.0, 3000.0)
    if up.startswith("XPD"):
        return (200.0, 3500.0)
    if up.startswith(("GER40", "DE40", "DAX")):
        return (5000.0, 60000.0)
    if up.startswith(("US500", "SPX500")):
        return (5000.0, 20000.0)
    if up.startswith(("JP225", "NIKKEI")):
        return (10000.0, 120000.0)
    if up.startswith(("FTSE", "UK100")):
        return (5000.0, 25000.0)
    if up.startswith(("AAPL", "MSFT", "NVDA", "TSLA",
                      "AMZN", "META", "GOOGL", "NFLX")):
        return (5.0, 2000.0)
    if up.startswith("USDTRY"):
        return (1.0, 200.0)
    if up.startswith("USDZAR"):
        return (1.0, 100.0)
    if up.startswith(("COPPER", "HG")):
        return (1.0, 20.0)
    if up.startswith("NATGAS"):
        return (0.5, 50.0)
    if up.startswith("ETH"):
        return (50.0, 20000.0)
    # Named-metal / index / vol families (reader13c):
    # gold-scale prices under SILVER, DXY, VIX, NGAS, FR40,
    # HK50, AUS200 or BNB minted ok reads.
    if up.startswith("SILVER"):
        return (2.0, 500.0)
    if up.startswith("PLATINUM"):
        return (200.0, 3000.0)
    if up.startswith("PALLADIUM"):
        return (200.0, 3500.0)
    if up.startswith(("DXY", "USDX")):
        return (50.0, 200.0)
    if up.startswith("VIX"):
        return (5.0, 200.0)
    if up.startswith(("US10Y", "TNX")):
        return (0.1, 20.0)
    if up.startswith("NGAS"):
        return (0.5, 50.0)
    if up.startswith("DE30"):
        return (5000.0, 60000.0)
    if up.startswith("FR40"):
        return (5000.0, 15000.0)
    if up.startswith("HK50"):
        return (10000.0, 50000.0)
    if up.startswith("AUS200"):
        return (5000.0, 20000.0)
    if up.startswith("BNB"):
        return (10.0, 3000.0)
    return None



# Inverse pairs (reader13c): USDXAU/USDBTC/USD XAG quote the
# reciprocal (a fraction), USDEUR/USDGBP the reciprocal FX
# rate — gold-scale prices under any of them are another
# series dressed as the inverse instrument.
_INVERSE_TINY = re.compile(
    r"^(?:USD|EUR|GBP|CHF|CAD|AUD|JPY|XAG|XPT)"
    r"(?:XAU|BTC|ETH)$")
_INVERSE_FX = re.compile(r"^(?:USD(?:EUR|GBP|AUD|NZD)"
                         r"|(?:CHF|CAD)USD)$")


def _symbol_scale_interval(up: str):
    """(lo, hi, lo_exclusive) honest interval for the
    compacted symbol, or None when the family is not
    judged here.  Inverse pairs quote the reciprocal;
    a single-letter broker prefix twin is judged as the
    instrument it prefixes (reader13c)."""
    if _INVERSE_TINY.match(up):
        return (0.0, 0.1, True)
    if _INVERSE_FX.match(up):
        return (0.1, 10.0, False)
    band = _symbol_band(up)
    if band is None and len(up) > 1:
        band = _symbol_band(up[1:])
    if band is None:
        return None
    return (band[0], band[1], False)


def _symbol_scale_ok_uncached(symbol, price) -> bool:
    """A price at the named instrument's scale: gold candles
    under EURUSD (or FX/BTC-scale under XAUUSD) are another
    series, never dressed as this one.  Unknown families and
    absent prices are not judged here (reader10c).  A
    broker-prefix affix twin (mEURUSD, mXAUUSD) is judged as
    the instrument it prefixes, and inverse pairs at their
    reciprocal scale (reader13c)."""
    if not isinstance(symbol, str) or price is None:
        return True
    price = finite_number(price)
    if price is None:
        return False
    up = re.sub(r"[^A-Z0-9]", "", plain_str(symbol).upper())
    band = _symbol_scale_interval(up)
    if band is None:
        return True
    lo, hi, exclusive = band
    return (lo < price if exclusive else lo <= price) \
        and price <= hi


# Canonical band memo (battery92): bundle validation
# re-judges every frame/chart candle OHLC at every setup
# revalidation -- millions of calls, far more than any
# per-price cache holds distinct prices, so a per-price
# memo thrashed and paid the full regex/band-chain body
# plus eviction per call.  The verdict is a pure interval
# test once the symbol's band is resolved, and the band
# is pure in the exact symbol text, so memoize the band
# per symbol (honest symbols are few and short) and judge
# each price by comparison alone.  Shape gates are a
# strict subset of the uncached path: exact str (a
# subclass dress reads its underlying value there),
# bounded length (long junk falls through, bounding memo
# keys), exact int/float price (bool/None/str/Decimal/
# numpy dress falls through).  Every band bound is
# finite, so nan/inf/huge-int prices fail the comparison
# exactly as the finite gate refuses them; an unjudged
# family still pays the finite gate.  Int prices compare
# exactly against the float bounds (bounds are <= 3e6,
# far inside float's exact-integer range, and an int
# beyond them is out under either reading).  If the
# band globals are replaced, the identity gate falls
# through to the uncached body, so a poisoned verdict is
# never stored in or served from the canonical memo.
_SCALE_BAND_FN = _symbol_band
_SCALE_TINY_RE = _INVERSE_TINY
_SCALE_FX_RE = _INVERSE_FX


@_functools.lru_cache(maxsize=1024)
def _symbol_scale_band_cached(symbol: str):
    up = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    return _symbol_scale_interval(up)


def symbol_scale_ok(symbol, price) -> bool:
    if type(symbol) is str and len(symbol) <= 64 \
            and type(price) in (int, float) \
            and _symbol_band is _SCALE_BAND_FN \
            and _INVERSE_TINY is _SCALE_TINY_RE \
            and _INVERSE_FX is _SCALE_FX_RE:
        band = _symbol_scale_band_cached(symbol)
        if band is None:
            return finite_number(price) is not None
        lo, hi, exclusive = band
        return (lo < price if exclusive else lo <= price) \
            and price <= hi
    return _symbol_scale_ok_uncached(symbol, price)


def tape_coherent(frame, symbol="XAUUSD") -> bool:
    """One tape, not a splice: no bar whose range spans more
    than half its price and no adjacent close jumping more
    than 50% (reader12c).  A foreign extreme (high at BTC
    scale, low at FX scale, closes gold) or a mid-tape scale
    splice inside the gold band (390 -> 3900, 1950 -> 3900)
    passed every close-scale check and minted ATR/structure/
    contracting reads from two instruments.  Gold/FX/oil/
    index/ETF tapes never move 50% in one bar at any slice
    clock; crypto/unknown families are not judged here.
    Junk/empty frames are coherent (absence is judged by the
    caller's own gates)."""
    if not isinstance(symbol, str):
        return True
    up = re.sub(r"[^A-Z0-9]", "", plain_str(symbol).upper())
    _families = (
        "XAU", "GOLD", "GC", "XAG", "GLD", "IAU", "SLV",
        "SPY", "QQQ", "IWM", "DIA", "USOIL", "XTI", "WTI",
        "BRENT", "UKOIL", "US30", "DJ30", "NAS100", "USTEC",
        "EURGBP", "XPT", "XPD", "GER40", "DE40", "DAX",
        "US500", "SPX500", "JP225", "NIKKEI", "FTSE",
        "UK100", "AAPL", "MSFT", "NVDA", "TSLA", "SILVER",
        "PLATINUM", "PALLADIUM", "DXY", "USDX", "VIX",
        "NGAS", "DE30", "FR40", "HK50", "AUS200",
        *_MAJOR_FX)
    judged = up.startswith(_families) \
        or up[1:].startswith(_families) \
        or up.endswith("JPY")
    if not judged or not isinstance(frame, pd.DataFrame) \
            or not len(frame) \
            or not {"open", "high", "low", "close"} <= {
                plain_str(c) for c in frame.columns
                if isinstance(c, str)}:
        return True
    try:
        cols = {c: frame[c].to_numpy(dtype="float64")
                for c in ("open", "high", "low", "close")}
    except Exception:  # noqa: BLE001 - junk judged elsewhere
        return True
    lo = np.minimum(np.minimum(cols["open"], cols["close"]),
                    cols["low"])
    hi = np.maximum(np.maximum(cols["open"], cols["close"]),
                    cols["high"])
    if not (np.isfinite(lo).all() and np.isfinite(hi).all()
            and (lo > 0).all()):
        return True  # sound_bars owns corrupt-bar absence
    if bool((hi > lo * 1.5).any()):
        return False
    closes = cols["close"]
    return not (len(closes) > 1 and bool(
        ((closes[1:] > closes[:-1] * 1.5)
         | (closes[1:] < closes[:-1] / 1.5)).any()))


def finite_number(v) -> float | None:
    """``v`` as a finite float, or None.  Exact types only: bool,
    Decimal/str/complex are not measurements, and a huge int is
    absent rather than an OverflowError from math.isfinite."""
    if type(v) is float:
        return v if math.isfinite(v) else None
    if type(v) is int:
        try:
            f = float(v)
        except OverflowError:
            return None
        return f if math.isfinite(f) else None
    if isinstance(v, (bool, np.bool_)):
        return None
    try:
        if isinstance(v, int):
            f = float(int.__int__(v))
        elif isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, (np.integer, np.floating)):
            # Stored value via a 0-d array: a scalar subclass
            # whose item()/__float__ claim another number is
            # read as what it IS (intel7b).
            f = float(np.asarray(v).item())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


def exact_int(v, lo: int, hi: int) -> int | None:
    """``v`` as an exact integer in [lo, hi], or None.  Floats
    (1.9, 0.5), bool, Decimal and huge ints are absent — never
    truncated/wrapped into a count."""
    if isinstance(v, (bool, np.bool_)):
        return None
    # A bare __index__ object invents its integer (and can flip
    # it between checks); only a real int / numpy integer counts,
    # read at its underlying value.
    if isinstance(v, int):
        n = int.__int__(v)
    elif isinstance(v, np.integer):
        n = int(np.asarray(v).item())
    else:
        return None
    return n if lo <= n <= hi else None


# ASCII digits only: \d also matches fullwidth/Arabic-Indic
# digits, and a respelled instant is not an instant (intel6a).
_INSTANT_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,9})?)?"
    r"\s*(Z|(?P<off>[+-][0-9]{2}:?[0-9]{2}))?$")


def to_utc(ts) -> pd.Timestamp:
    """Normalize a timestamp to UTC (naive -> localize, aware -> convert).
    Garbage/NaT raises ValueError — a decision instant is never guessed.
    A bare number is NOT an epoch guess: numeric input is refused.
    Relative/partial strings are refused too: "now"/"today" read
    the wall clock and "2026"/"2026-12-14" guessed Jan-1/midnight
    through pd.Timestamp.  Only a full date+time instant (or a
    datetime) is a decision instant."""
    if isinstance(ts, str):
        ts = plain_str(ts)
        m = _INSTANT_RE.match(ts.strip())
        if not m:
            raise ValueError("unusable timestamp")
        off = m.group("off")
        if off:
            # A respelled offset is not an instant: +00:60
            # normalized to +01:00 and +14:01 is outside the
            # real UTC-offset band (intel7b).
            digits = off[1:].replace(":", "")
            oh, om = int(digits[:2]), int(digits[2:])
            if om > 59 or oh * 60 + om > 14 * 60:
                raise ValueError("unusable timestamp")
    elif not isinstance(ts, _dt.datetime):
        # date objects included: midnight is a guess.  The value
        # itself is never echoed: a secret passed as a stamp
        # must not ride the error into logs (data7b).
        raise ValueError("unusable timestamp")  # noqa: TRY004
    else:
        # Stored fields only: a datetime subclass whose tzinfo/
        # astimezone claims another instant is read as what it
        # IS; only exact timezone/ZoneInfo labels are trusted.
        try:
            fields = {name: getattr(_dt.datetime, name).__get__(ts)
                      for name in ("year", "month", "day", "hour",
                                   "minute", "second",
                                   "microsecond", "fold")}
            tz = _dt.datetime.tzinfo.__get__(ts)
            from zoneinfo import ZoneInfo
            if tz is not None and type(tz) not in (
                    _dt.timezone, ZoneInfo):
                raise ValueError("unusable timestamp")
            ts = _dt.datetime(**fields, tzinfo=tz)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError("unusable timestamp") from e
    try:
        ts = pd.Timestamp(ts)
    except Exception as e:
        raise ValueError("unusable timestamp") from e
    if pd.isna(ts) or not 2000 <= ts.year <= 2100:
        raise ValueError("unusable timestamp")
    try:
        out = (ts.tz_localize("UTC") if ts.tzinfo is None
               else ts.tz_convert("UTC"))
    except Exception as e:
        raise ValueError("unusable timestamp") from e
    if not 2000 <= out.year <= 2100:
        # Offset conversion rolled the instant out of band
        # (2100-12-31T23:00-14:00 is 2101 in UTC).
        raise ValueError("unusable timestamp")
    return out


def is_stale(last_ts, tf, as_of) -> bool:
    """Last closed bar too old for its clock: its close is more
    than three bar durations before ``as_of``.  Unknown TF /
    unreadable stamps are stale (absent), never fresh."""
    tf = plain_tf(tf)
    if tf is None:
        return True
    try:
        last, as_of = to_utc(last_ts), to_utc(as_of)
    except ValueError:
        return True
    if last > as_of:
        return True  # a future last bar is absent, never fresh
    if as_of - pd.Timedelta(minutes=TF_MINUTES[tf]) < last < as_of:
        # Inside the forming bar's window: neither a closed
        # bar's open (<= as_of - duration) nor the just-closed
        # instant (== as_of) — an unclosed read claimed fresh
        # (intel8b; a D1 stamped five minutes ago).
        return True
    age = as_of - (last + pd.Timedelta(minutes=TF_MINUTES[tf]))
    return age > pd.Timedelta(minutes=3 * TF_MINUTES[tf])


def exact_frame(frame) -> bool:
    """A real DataFrame on a real DatetimeIndex with a real
    columns Index.  A subclass whose index/asi8/monotonic
    properties claim a clean clock over a reversed, duplicated
    or off-grid stored clock is absent, never read as claimed
    (intel7b)."""
    return type(frame) is pd.DataFrame \
        and type(frame.index) is pd.DatetimeIndex \
        and type(frame.columns) is pd.Index


def grid_defects(frame, tf) -> int:
    """Off-grid + overlapping bars in a sound frame for ``tf``:
    a bar opening off its timeframe grid, or closer than one
    bar duration to its predecessor (1-minute bars filed as
    M5), is not a bar of that clock.  0 = clean clock."""
    if not isinstance(frame, pd.DataFrame):
        return 1  # junk is never a clean clock (intel8b)
    if not len(frame):
        return 0
    tf = plain_tf(tf)
    if tf is None or not exact_frame(frame) \
            or not plain_tz(frame.index.tz) \
            or frame.index.hasnans:
        # An unsound clock is never a clean clock (0 defects).
        return len(frame)
    # Nanosecond epoch: second-truncation let subsecond bars
    # (11:50:00.500 filed as M5) pass as on-grid.
    step = TF_MINUTES[tf] * 60 * 1_000_000_000
    epoch = epoch_ns(frame.index)
    if epoch is None:
        return len(frame)
    defects = int((epoch % step != 0).sum())
    if len(epoch) > 1:
        diffs = np.diff(epoch)
        defects += int((diffs < step).sum())
        # Sparse clock: bars one-per-day filed as M5 are on-grid
        # and never overlap, yet every window reads compressed
        # time as adjacency.  The MEDIAN gap names it — a real
        # frame's median gap is one bar (weekend/daily-break
        # gaps are the tail, never the median).
        tail = diffs[-12:]
        if len(tail) >= 8 and float(np.median(tail)) > step:
            # Recent-sparse clock: dense history cannot dress
            # an hourly tail filed as M5 — the read is made
            # from the recent bars (reader11c).  One daily-
            # break/weekend gap in the tail keeps the median
            # at one bar and stays clean.
            defects += int((tail > step).sum())
        if len(diffs) >= 3 and float(np.median(diffs)) > step:
            # Median gap beyond one bar: bars of a coarser
            # clock filed as this one (hourly as M30 passed
            # the old 2x bound exactly — one sample minting
            # two timeframes, intel8b).  A real frame's
            # median gap is one bar; breaks are the tail.
            defects += int((diffs > step).sum())
    return defects


def closed_bars(frame, tf, as_of) -> pd.DataFrame:
    """Sound bars of ``tf`` closed by ``as_of``.  Unknown TF is
    absent (empty) — it never disables the closed-bar filter."""
    empty = pd.DataFrame(
        columns=["open", "high", "low", "close", "volume"])
    tf = plain_tf(tf)
    if tf is None:
        return empty
    try:
        as_of = to_utc(as_of)
    except ValueError:
        return empty
    out = sound_bars(frame)
    if not len(out):
        return out
    return out[out.index + pd.Timedelta(minutes=TF_MINUTES[tf])
               <= as_of].copy()

def dropped_closed(raw, frame, timeframe, as_of):
    """(timestamps of closed bars sound_bars dropped as corrupt,
    count inside the last 64 closed bars).  A dropped corrupt
    bar compresses time: neighbours become adjacent in every
    window.  Only the recent window poisons the read; genuinely
    missing rows are not counted (a spacing gap is the daily
    break / weekend without a market calendar)."""
    empty = pd.DatetimeIndex([], tz="UTC")
    timeframe = plain_tf(timeframe)
    if timeframe is None or not isinstance(raw, pd.DataFrame) \
            or not len(raw):
        return empty, 0
    if not exact_frame(raw) or not exact_frame(frame) \
            or not plain_tz(raw.index.tz) \
            or not plain_tz(frame.index.tz) \
            or not raw.index.is_monotonic_increasing \
            or raw.index.has_duplicates or raw.index.isna().any():
        # An unsound raw clock poisons the read; reporting
        # zero dropped dressed it clean (intel8b).
        return empty, 1
    try:
        as_of = to_utc(as_of)
        index = raw.index.tz_convert("UTC")
    except Exception:  # noqa: BLE001
        # An unreadable decision instant poisons the read;
        # reporting zero dropped dressed it clean (reader11c).
        return empty, 1
    closed_idx = index[index + pd.Timedelta(
        minutes=TF_MINUTES[timeframe]) <= as_of]
    if not len(closed_idx):
        return empty, 0
    dropped = closed_idx.difference(frame.index)
    recent_start = closed_idx[-min(64, len(closed_idx))]
    return dropped, int((dropped >= recent_start).sum())


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def sound_bars(frame) -> pd.DataFrame:
    """Only geometrically possible bars on a real clock.

    Corrupt bar = absent (never evidence): finite positive OHLC,
    high >= low, open/close inside [low, high], finite non-negative
    volume when present.  A non-datetime, unsorted or duplicated
    clock is not a clock — the whole read is absent (empty), never
    position-order guessed.  Clean frames pass through unchanged
    in values."""
    cols = ["open", "high", "low", "close"]
    if not exact_frame(frame) or not len(frame) \
            or len(frame.columns) > MAX_FRAME_COLUMNS:
        return pd.DataFrame(columns=cols + ["volume"])
    # A naive clock is absent, never localized by guess: consumers
    # comparing it to an aware as_of crashed (or worse, guessed).
    # An unproven tzinfo (claims UTC, shifts +14) likewise.
    if not isinstance(frame.index, pd.DatetimeIndex) \
            or not plain_tz(frame.index.tz) \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates or frame.index.isna().any():
        return pd.DataFrame(columns=cols + ["volume"])
    # Column labels are their underlying plain strings: a lying
    # label claiming "open" over an "evil_open" column is absent,
    # never renamed into a price column downstream.
    plain_cols = [plain_str(c) if isinstance(c, str) else None
                  for c in frame.columns]
    if any(c is None for c in plain_cols) \
            or len(set(plain_cols)) != len(plain_cols) \
            or any(c not in plain_cols for c in cols):
        return pd.DataFrame(columns=cols + ["volume"])
    # Respelled twin beside a real column ("0pen", "%6fpen",
    # "OPEN", Cyrillic-"оpen" at 9999): which print is the
    # price is ambiguous — the whole read is absent, never
    # first-wins (data9a; clean_bars already refused these,
    # the shared gate did not).
    folded = [_fold_header(c) for c in plain_cols]
    if len(set(folded)) != len(folded):
        return pd.DataFrame(columns=cols + ["volume"])
    # Bool/str/object/complex OHLCV is corrupt, not a price:
    # to_numeric coerced True->1.0 and "5"->5.0, fabricating bars,
    # and math.isfinite(complex) crashed.  Only a plain numeric
    # dtype is a measurement — kind alone let category/sparse/
    # custom-extension dress claim values over stored junk.
    for c in cols + (["volume"] if "volume" in plain_cols else []):
        if not plain_numeric_dtype(
                frame.iloc[:, plain_cols.index(c)].dtype):
            return pd.DataFrame(columns=cols + ["volume"])
    # Explicit UTC: a non-UTC aware clock was accepted as-is,
    # and _aggregate's start_day resample then aligned D1 to
    # NY midnight.  Instants are preserved; the clock is UTC.
    try:
        index = frame.index.tz_convert("UTC")
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=cols + ["volume"])
    if index.year.min() < 2000 or index.year.max() > 2100:
        return pd.DataFrame(columns=cols + ["volume"])
    # Canonical clock out: ns resolution (asi8 downstream is
    # ns arithmetic; an s/us unit preserved here refused the
    # honest frame at every grid gate) and no index-name
    # claim ("EURUSD" riding as metadata over gold bars).
    try:
        index = index.as_unit("ns")
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=cols + ["volume"])
    index.name = None
    # Whitelist: extra columns (spread=inf, junk labels) rode
    # through untouched.  real_volume/spread survive only as
    # clean finite non-negative measurements; every other
    # extra is dropped, never handed downstream.
    keep = cols + [c for c in ("volume", "real_volume", "spread")
                   if c in plain_cols
                   and plain_numeric_dtype(
                       frame.iloc[:, plain_cols.index(c)].dtype)]
    out = frame.iloc[:, [plain_cols.index(c) for c in keep]].copy()
    # Forged attrs (feed="gcf_yfinance", a nested dict the
    # caller keeps mutating) are claimed state, never proven
    # state riding through the gate (data8a).
    out.attrs = {}
    out.columns = keep
    out.index = index
    try:
        for c in keep:
            # Nullable Int64: pd.NA -> NaN (that bar absent), and
            # huge ints overflow to inf (filtered below), no crash.
            out[c] = pd.to_numeric(
                out[c], errors="coerce").astype("float64")
    except (TypeError, ValueError, OverflowError):
        return pd.DataFrame(columns=cols + ["volume"])
    # Vectorized finite/geometry mask (reader4 slice C): the
    # per-element .map(math.isfinite) passes were the hot spot on
    # long M1 frames.  Identical predicate: finite positive OHLC,
    # high >= low, open/close inside, finite non-negative volume.
    vals = {c: out[c].to_numpy(dtype="float64") for c in keep}
    ok = np.ones(len(out), dtype=bool)
    for c in cols:
        ok &= np.isfinite(vals[c]) & (vals[c] >= MIN_PRICE) \
            & (vals[c] <= MAX_PRICE)
    ok &= vals["high"] >= vals["low"]
    ok &= (vals["open"] >= vals["low"]) & (vals["open"] <= vals["high"])
    ok &= (vals["close"] >= vals["low"]) \
        & (vals["close"] <= vals["high"])
    if "volume" in vals:
        ok &= np.isfinite(vals["volume"]) & (vals["volume"] >= 0) \
            & (vals["volume"] <= MAX_VOLUME)
    out = out[ok]
    for c in ("real_volume", "spread"):
        if c in out.columns:
            v = vals[c][ok]
            # A denormal spread is not a measured spread.
            if not (np.isfinite(v) & (v >= 0)
                    & (v <= MAX_VOLUME)
                    & ((v == 0) | (v >= MIN_PRICE))).all():
                out = out.drop(columns=[c])
    out.attrs = {}
    return out


def _closed(frame: pd.DataFrame, as_of: pd.Timestamp, tf: str) -> pd.DataFrame:
    """Only bars closed by ``as_of`` (unknown TF = absent)."""
    return closed_bars(frame, tf, as_of)


def _path_or_error(value, what: str) -> Path:
    if isinstance(value, bool) \
            or not isinstance(value, (str, Path)):
        raise ValueError(  # noqa: TRY004 - named refusal
            f"{what} must be a path")
    # Canonical plain path: a str/Path subclass whose __str__ /
    # __fspath__ disagree is checked and used as ONE path.
    raw = plain_str(value) if isinstance(value, str) \
        else os.fspath(value)
    if not isinstance(raw, str) or not raw.strip() \
            or "\x00" in raw:
        raise ValueError(f"{what} must be a path")
    return Path(raw)


def _regular_csv(path: Path) -> None:
    """A csv input is a regular file: symlink/FIFO/device/dir
    refused by name (a FIFO read hangs the loader forever).
    A missing file stays the honest FileNotFoundError."""
    if path.is_symlink():
        raise ValueError(f"{_label(path)}: symlink csv refused")
    if path.exists() and not path.is_file():
        raise ValueError(f"{_label(path)}: not a regular csv file")


def _open_csv(path: Path):
    return io.BytesIO(_csv_bytes_and_stat(path)[0])


def _csv_bytes_and_stat(path: Path):
    """(raw bytes, mtime_ns, size) of the checked csv itself:
    the fd is opened O_NOFOLLOW|O_NONBLOCK and fstat-verified
    regular (the stat names the same file the bytes came
    from), so
    a symlink/FIFO swapped in after any path check is never
    read through or hung on.  Missing stays FileNotFoundError.
    A symlinked ancestor redirects exactly as a symlinked file
    does (data8a — the backtest/modes loaders already refused
    it, intel csv did not), and the bytes are bounded and
    scanned: oversize, a NUL inside a field ("2000\\x00" parsed
    as the price 2000) or a huge line is corrupt tape, refused
    by name instead of parsed into bars."""
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(parent.is_symlink() for parent in absolute.parents):
        raise ValueError(f"{_label(path)}: symlink csv refused")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW
                     | os.O_NONBLOCK)
    except FileNotFoundError:
        raise
    except OSError as e:
        raise ValueError(f"{_label(path)}: csv refused ({e.strerror})") \
            from e
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            # Hardlinked csv: another name owns these bytes;
            # the backtest/modes caches already refused it,
            # the intel loader served it (data13a).
            raise ValueError(f"{_label(path)}: not a regular csv file")
        if info.st_size > MAX_CSV_BYTES:
            raise ValueError(f"{_label(path)}: csv too large")
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(MAX_CSV_BYTES + 1)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    if len(raw) > MAX_CSV_BYTES or b"\x00" in raw or any(
            len(line) > MAX_CSV_LINE
            for line in raw.split(b"\n")):
        raise ValueError(f"{_label(path)}: corrupt csv bytes")
    return raw, info.st_mtime_ns, info.st_size


# Content-keyed parsed-frame cache (battery92): every
# load_frames re-read and re-parsed the same H1/M15/M5 OANDA
# csvs plus the M1 month csvs (acceptance loads frames twice
# per cycle and the second-run test runs the cycle twice;
# batch08 stalled inside that read_csv).  The parse of a csv
# is pure in its exact bytes, so the parsed sound-bars frame
# is cached under (kind, path, mtime_ns, size, sha256 of the
# bytes read through the checked fd above) — a same-size,
# same-mtime rewrite still misses on the hash, and the fd
# checks (symlink/hardlink/FIFO/oversize/corrupt bytes) run
# before every serve, hit or miss.  Only the parse is cached:
# the now/closed filter and the post-filter verdicts (gold
# scale, filename granularity, interior hole) re-run on every
# call, so a forming bar enters exactly when it closes and no
# verdict is frozen; a parse refusal is never cached.  Copy-in
# and copy-out: a served frame is never the stored frame, so a
# consumer's in-place write cannot rewrite the cache.  Bounded
# LRU (entries and total rows); an oversize frame is served
# uncached rather than evicting everything else.
_CSV_FRAME_CACHE: dict = {}
_CSV_FRAME_CACHE_LOCK = threading.Lock()
_CSV_CACHE_MAX_ENTRIES = 16
_CSV_CACHE_MAX_ROWS = 750_000


def _now_utc() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC")


def _csv_cache_key(kind: str, path: Path, raw: bytes,
                   mtime_ns: int, size: int) -> tuple:
    return (kind, str(path), mtime_ns, size,
            hashlib.sha256(raw).hexdigest())


def _csv_cache_get(key: tuple) -> pd.DataFrame | None:
    with _CSV_FRAME_CACHE_LOCK:
        frame = _CSV_FRAME_CACHE.pop(key, None)
        if frame is not None:
            _CSV_FRAME_CACHE[key] = frame  # LRU touch
    if frame is None:
        return None
    return frame.copy(deep=True)


def _csv_cache_put(key: tuple, frame: pd.DataFrame) -> None:
    if len(frame) > _CSV_CACHE_MAX_ROWS:
        return
    stored = frame.copy(deep=True)
    with _CSV_FRAME_CACHE_LOCK:
        _CSV_FRAME_CACHE.pop(key, None)
        _CSV_FRAME_CACHE[key] = stored
        rows = sum(len(f) for f in _CSV_FRAME_CACHE.values())
        while len(_CSV_FRAME_CACHE) > _CSV_CACHE_MAX_ENTRIES \
                or rows > _CSV_CACHE_MAX_ROWS:
            oldest = next(iter(_CSV_FRAME_CACHE))
            rows -= len(_CSV_FRAME_CACHE.pop(oldest))


def _dedupe_divergent(frame: pd.DataFrame) -> pd.DataFrame:
    """Sorted frame, duplicate stamps resolved: a later print
    divergent from the first at its stamp is corrupt and
    dropped (keep-last let a 4600 print replace the real 4000
    bar).  Every OHLC field must agree with the anchor within
    a tight tolerance (0.25% of gold is $10 — a different bar,
    not a re-send) and volume must agree too (a 1e15-volume
    re-send is not the same bar).  Non-divergent re-sends keep
    the last."""
    if not len(frame):
        return frame
    fields = [c for c in ("open", "high", "low", "close")
              if c in frame.columns]
    cols = {c: frame[c].tolist()
            for c in fields + (["volume"]
                               if "volume" in frame.columns else [])}
    keep = []
    anchor_ts, anchor = None, None
    for i, ts in enumerate(frame.index):
        if ts != anchor_ts:
            anchor_ts = ts
            anchor = {c: finite_number(cols[c][i]) for c in cols}
            keep.append(i)
            continue
        agree = True
        for c in fields:
            v, a = finite_number(cols[c][i]), anchor[c]
            if v is None or a is None or abs(v - a) > max(
                    0.05, 1e-5 * abs(a)):
                agree = False
                break
        if agree and "volume" in cols:
            v, a = finite_number(cols["volume"][i]), anchor["volume"]
            if v is None or a is None or not 0 <= v <= MAX_VOLUME \
                    or abs(v - a) > max(1.0, 0.01 * abs(a)):
                agree = False
        if agree:
            keep.append(i)
    out = frame.iloc[keep]
    return out[~out.index.duplicated(keep="last")]


# Confusable fold for CSV headers: a respelled duplicate header
# ("Open", Cyrillic-"оpen", fullwidth, padded) beside the real
# column makes which column is the price ambiguous (data7b).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    "\u0432": "b", "\u043d": "h", "\u043c": "m", "\u0442": "t",
    "\u043a": "k", "\u0455": "s", "\u03b2": "b", "\u03b7": "n",
    "\u03c5": "u", "\u03c9": "w", "\u0131": "i", "\u0142": "l",
    "\u00f8": "o", "\u0585": "o", "\u0251": "a",
    "\u0261": "g",
})
_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
    "8": "b",
    "@": "a", "$": "s", "!": "i",
})


# Synonym/plural/pandas-mangled spellings of one bar column
# are one identity (data11a): "o"/"open_price"/"opens"/
# "open.1" beside "open" is ambiguous tape, never a dropped
# extra.  Keys are in the folded alphabet (i folded to l).
# Distinct measurements (spread, tick_volume, real_volume,
# bid, ask) are NOT synonyms and keep serving.
_BAR_SYNONYMS = {
    "o": "open", "open": "open", "opens": "open",
    "openl": "open", "open2": "open", "openprlce": "open",
    "openlng": "open", "openlngprlce": "open",
    "bldopen": "open", "askopen": "open", "mldopen": "open",
    "h": "high", "hlgh": "high", "hlghs": "high",
    "hlghl": "high", "hlgh2": "high", "hlghprlce": "high",
    "hlghest": "high", "hlghestprlce": "high",
    "l": "low", "low": "low", "lows": "low", "lowl": "low",
    "low2": "low", "lowprlce": "low", "lowest": "low",
    "lowestprlce": "low",
    "c": "close", "close": "close", "closes": "close",
    "closel": "close", "close2": "close",
    "closeprlce": "close", "closlng": "close",
    "closlngprlce": "close", "adjclose": "close",
    "adjustedclose": "close", "last": "close",
    "lastprlce": "close", "prlce": "close",
    "bldclose": "close", "askclose": "close",
    "mldclose": "close",
    "v": "volume", "vol": "volume", "volume": "volume",
    "volumes": "volume", "volumel": "volume",
    "volume2": "volume",
    # Plain-English synonyms (data12a): first/last print,
    # bar/candle open, *_value, max/min price and qty/
    # quantity/traded-volume are the bar columns in words;
    # spread/bid/ask twins likewise collide with the kept
    # extra.  Distinct measurements (open_interest, vwap,
    # mid_price, tick_volume) are NOT synonyms.
    "flrstprlce": "open", "flrstprlnt": "open",
    "lastprlnt": "close", "baropen": "open",
    "candleopen": "open", "barclose": "close",
    "candleclose": "close", "sesslonopen": "open",
    "sesslonclose": "close", "openvalue": "open",
    "closevalue": "close", "hlghvalue": "high",
    "lowvalue": "low", "maxprlce": "high",
    "mlnprlce": "low", "qty": "volume",
    "quantlty": "volume", "volumetraded": "volume",
    "tradedvolume": "volume", "tradevolume": "volume",
    "spread": "spread", "spreads": "spread",
    "spreadprlce": "spread", "bld": "bid",
    "bldprlce": "bid", "ask": "ask", "askprlce": "ask",
    "ts": "timestamp", "tlmestamp": "timestamp",
    "tlme": "timestamp", "date": "timestamp",
    "datetlme": "timestamp", "epoch": "timestamp",
}


def _bar_key(folded: str) -> str:
    return _BAR_SYNONYMS.get(folded, folded)


def _fold_header(name) -> str:
    plain = plain_str(name) if isinstance(name, str) else ""
    folded = unicodedata.normalize(
        "NFKD", _decoded_name(plain or ""))
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.strip().casefold().translate(
        _CONFUSABLES).translate(_SMALL_CAPS).translate(
        _LEET).replace("i", "l")
    # Separator/quote/bracket dressing is one identity
    # (data10a), as are synonym/plural/mangled spellings of a
    # bar column (data11a, _bar_key above).
    folded = re.sub(r"[\s_\-./:;|\"'()\[\]{}=]+", "", folded)
    if folded in _BAR_SYNONYMS:
        return _bar_key(folded)
    # Wrapper/nested vocabulary (data12a): "data.open",
    # "bar[open]", "xauusd_open", "open_usd", "price_open"
    # is the bar column wearing a container/instrument/
    # currency wrapper — one identity, never a dropped extra.
    # Two bar tokens ("high_low_range", "close_to_close") or
    # a non-wrapper word ("open_interest") stay distinct.
    tokens = [t for t in re.split(
        r"[^0-9A-Za-z]+", _decoded_name(plain or "")) if t]
    if len(tokens) > 1:
        folded_tokens = []
        for tok in tokens:
            ft = unicodedata.normalize("NFKD", tok)
            ft = "".join(c for c in ft
                         if unicodedata.category(c)
                         not in ("Cf", "Cc", "Cs", "Mn", "Me")
                         and not unicodedata.combining(c))
            folded_tokens.append(
                ft.casefold().translate(_CONFUSABLES)
                .translate(_SMALL_CAPS).translate(_LEET)
                .replace("i", "l"))
        wrapper = {"data", "bar", "bars", "candle", "candles",
                   "ohlc", "ohlcv", "quote", "payload",
                   "record", "row", "xauusd", "xau", "gold",
                   "usd", "eur", "value", "prlce", "prlnt"}
        identities = [_bar_key(t) for t in folded_tokens
                      if t in _BAR_SYNONYMS and t != "prlce"]
        if len(identities) == 1 and all(
                t in wrapper or t in _BAR_SYNONYMS
                for t in folded_tokens):
            return identities[0]
    # Encoded twins (data12a; modes refused these since
    # feed11b, the intel loader served them): reversed,
    # rot13, base64 and hex spellings of a bar name beside
    # the plain column are ambiguous tape.
    known = {"open", "hlgh", "low", "close", "volume",
             "spread", "bld", "ask"} | set(_BAR_SYNONYMS)
    cands = [folded[::-1]]
    if folded.isalpha():
        cands.append(_codecs.decode(folded, "rot_13"))
    raw = (plain or "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{4,}", raw) \
            and len(raw) % 2 == 0:
        try:
            cands.append(bytes.fromhex(raw).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", raw) \
            and len(raw) >= 4:
        try:
            cands.append(_b64.b64decode(
                raw + "=" * (-len(raw) % 4),
                validate=False).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in cands:
        cand = cand.casefold().replace("i", "l")
        if cand in known:
            return _bar_key(cand)
    return _bar_key(folded)


def _check_csv_headers(df, need, path) -> None:
    """Exact needed headers, no respelled duplicates: any two
    headers folding to one identity, or a header folding to a
    needed name without being it, is a poisoned csv."""
    headers = list(df.columns)
    if len(headers) > MAX_CSV_COLUMNS:
        raise ValueError(f"{_label(path)}: too many csv columns")
    folded = [_fold_header(h) for h in headers]
    folded_need = {_fold_header(n) for n in need}
    if len(set(folded)) != len(folded) or any(
            f in folded_need and h not in need
            for h, f in zip(headers, folded, strict=True)):
        raise ValueError(f"{_label(path)}: respelled duplicate columns")
    missing = [c for c in need if c not in headers]
    if missing or df.columns.has_duplicates:
        raise ValueError(f"{_label(path)}: missing columns {missing}")


def _strict_stamp_text(value):
    """CSV stamp text as a full ASCII instant, or None: time-only
    ("12:00" fabricated today), date+tz, fullwidth digits and
    out-of-band offsets are absent, never guessed (data7b)."""
    if not isinstance(value, str):
        return None
    plain = str.__str__(value).strip()
    m = _INSTANT_RE.match(plain)
    if not m:
        return None
    off = m.group("off")
    if off:
        digits = off[1:].replace(":", "")
        oh, om = int(digits[:2]), int(digits[2:])
        if om > 59 or oh * 60 + om > 14 * 60:
            return None
    return plain

def _label(path) -> str:
    """Path for an error/log line with credential-shaped
    segments redacted: a cache file named "token=....csv"
    must not ride its own refusal into the record (data10a)."""
    return redact_secrets(str(path))


def _gold_scale_ok(frame: pd.DataFrame) -> bool:
    """Every close at gold scale (the modes GC=F band):
    EURUSD/silver-scale bars in a gold file are a foreign
    instrument served as XAUUSD (data10a) — and a bimodal
    splice whose median close is gold is still foreign tape
    spliced into gold history (data11a; modes already judged
    every bar)."""
    if not len(frame) or "close" not in frame.columns:
        return False
    values = frame["close"].to_numpy(dtype=float)
    return bool(((values >= 50.0)
                 & (values <= 1_000_000.0)).all())


def _hole_ok(frame: pd.DataFrame) -> bool:
    """No interior hole beyond calendar (>14d): two clusters
    split by a 90-day gap are not the claimed tape, however
    clean their median spacing is (data11a; the backtest/MTF
    loaders already refused this shape)."""
    if len(frame) < 2:
        return True
    gaps = frame.index[1:] - frame.index[:-1]
    return bool(len(gaps) and gaps.max() <= pd.Timedelta(days=14))


# Filename granularity claim tokens (data11a): the claim is
# judged wherever it sits in the name and however it is
# spelled ("x_M5.csv", "x_m5_2026", "M5_x", "x_5min_2026"),
# not only as "_M5_" — and two conflicting claims prove
# neither timeframe.
_FILENAME_TF_TOKENS = {
    "m1": "M1", "m3": "M3", "m5": "M5", "m15": "M15",
    "m30": "M30", "h1": "H1", "h2": "H2", "h4": "H4",
    "d1": "D1", "1min": "M1", "3min": "M3", "5min": "M5",
    "15min": "M15", "30min": "M30", "60min": "H1",
    "1h": "H1", "2h": "H2", "4h": "H4", "24h": "D1",
    "1hour": "H1", "4hour": "H4", "1day": "D1",
    # yfinance/plain-English spellings (data12a): "x_15m",
    # "x_1d", "x_daily", "x_240m" claimed a granularity the
    # H1 bars did not prove and served anyway.
    "1m": "M1", "3m": "M3", "5m": "M5", "15m": "M15",
    "30m": "M30", "60m": "H1", "240m": "H4", "1440m": "D1",
    "1d": "D1", "1w": "W1", "hourly": "H1", "daily": "D1",
    "weekly": "W1", "monthly": "MN1", "1minute": "M1",
    "3minute": "M3", "5minute": "M5", "15minute": "M15",
    "30minute": "M30", "60minute": "H1", "240minute": "H4",
    "1440minute": "D1", "15minutes": "M15",
    "30minutes": "M30", "60minutes": "H1", "1hr": "H1",
    "2hr": "H2", "4hr": "H4", "24hr": "D1", "2hour": "H2",
}
_TF_CLAIM_MINUTES = {**TF_MINUTES, "W1": 10080, "MN1": 43200}
# Foreign-instrument filename claims (data12a): gold bars in
# an EURUSD/silver/BTC-named file are not this loader's tape.
_FOREIGN_FILE_TOKENS = frozenset({
    "eurusd", "gbpusd", "audusd", "nzdusd", "usdcad",
    "usdchf", "usdjpy", "eurjpy", "gbpjpy", "xagusd",
    "silver", "btcusd", "bitcoin", "ethusd", "ethereum",
    "xptusd", "platinum"})
_FOREIGN_FILE_PAIRS = frozenset({
    ("eur", "usd"), ("gbp", "usd"), ("aud", "usd"),
    ("nzd", "usd"), ("usd", "cad"), ("usd", "chf"),
    ("usd", "jpy"), ("eur", "jpy"), ("gbp", "jpy"),
    ("xag", "usd"), ("btc", "usd"), ("eth", "usd"),
    ("xpt", "usd")})


def _filename_tf_claims(name: str) -> set:
    tokens = re.split(r"[^a-z0-9]+", name.casefold())
    return {_FILENAME_TF_TOKENS[t] for t in tokens
            if t in _FILENAME_TF_TOKENS}


def _filename_granularity_ok(frame: pd.DataFrame, name: str,
                             default_tf: str | None = None) -> bool:
    """A filename claiming a timeframe must prove it: H1 bars
    in the M5-named file (median step/grid) are a granularity
    mismatch served as requested (data10a).  No claim in the
    name is not judged here; conflicting claims refuse."""
    claims = _filename_tf_claims(name)
    if len(claims) > 1:
        return False
    tf = claims.pop() if claims else default_tf
    if tf is None or len(frame) < 2:
        return True
    minutes = _TF_CLAIM_MINUTES[tf]
    diffs = frame.index.to_series().diff().dropna() \
        .dt.total_seconds() / 60.0
    if not len(diffs) or (diffs < 0.9 * minutes).any():
        return False
    if minutes <= 240:
        epoch = epoch_ns(frame.index)
        if epoch is None or bool(
                (epoch % int(minutes * 60 * 1_000_000_000)
                 != 0).any()):
            return False
    elif (frame.index.minute != 0).any() \
            or (frame.index.second != 0).any() \
            or (frame.index.microsecond != 0).any() \
            or (frame.index.nanosecond != 0).any():
        # D1/W1/MN1 opens sit on the hour (OANDA D1 21/22Z);
        # a :30/subsecond daily stamp is offset dress the
        # median step cannot see (data13a).
        return False
    if len(frame) < 10:
        # Too few bars for a median: at least one adjacent
        # pair must sit at the claimed step (a uniformly
        # coarser tape proves a different granularity).
        return bool(diffs.min() <= 1.02 * minutes)
    return bool(0.98 * minutes <= diffs.median()
                <= 1.02 * minutes)


_CLAIM_SYMBOL_COLS = ("symbol", "instrument", "ticker")
_CLAIM_OK = {
    "currency": {"USD"},
    "units": {"", "USD", "OZ", "OUNCE", "OUNCES", "USDOZ"},
    "unit": {"", "USD", "OZ", "OUNCE", "OUNCES", "USDOZ"},
    "timezone": {"UTC", "GMT", "Z", "0000"},
    "tz": {"UTC", "GMT", "Z", "0000"},
}


def claim_columns_ok(df, symbols) -> bool:
    """Identity claim columns judged, never dropped unread:
    a gold file carrying symbol=EURUSD / currency=EUR /
    units=cents / timezone=EST columns served as USD gold
    bars because the extra columns were silently discarded
    (data13a).  Only exact claim names are judged — honest
    extras (currency_pair, margin_used, stop_loss, note1)
    are not claims about this tape's identity."""
    if type(df) is not pd.DataFrame \
            or type(df.columns) is not pd.Index:
        return False
    accepted = {re.sub(r"[^A-Z0-9]", "", str(v).upper())
                for v in symbols}
    for col in df.columns:
        if not isinstance(col, str):
            continue
        name = str.__str__(col).strip().lower()
        if name in _CLAIM_SYMBOL_COLS:
            allowed = accepted
        elif name in _CLAIM_OK:
            allowed = _CLAIM_OK[name]
        else:
            continue
        series = df[col]
        if type(series) is not pd.Series:
            return False  # duplicate claim columns
        for v in series.tolist():
            if v is None:
                continue
            if not isinstance(v, str):
                try:
                    if pd.isna(v):
                        continue
                except (TypeError, ValueError):
                    return False
            if not isinstance(v, str):
                return False
            compact = re.sub(
                r"[^A-Z0-9]", "", str.__str__(v).upper())
            if compact not in allowed:
                return False
    return True


def _load_oanda(path: Path) -> pd.DataFrame:
    path = _path_or_error(path, "oanda csv path")
    _tokens = [t for t in re.split(
        r"[^a-z0-9]+", path.name.casefold()) if t]
    if any(t in _FOREIGN_FILE_TOKENS for t in _tokens) or any(
            pair in _FOREIGN_FILE_PAIRS
            for pair in itertools.pairwise(_tokens)):
        raise ValueError(
            f"{_label(path)}: foreign-instrument filename")
    raw, mtime_ns, size = _csv_bytes_and_stat(path)
    key = _csv_cache_key("oanda", path, raw, mtime_ns, size)
    out = _csv_cache_get(key)
    if out is None:
        out = _parse_oanda(raw, path)
        _csv_cache_put(key, out)
    # Closed bars only: a future bar cannot exist yet and the
    # still-forming bar of the filename's timeframe is not a
    # final print — serving either as file history is
    # lookahead the closed-bar consumers had to re-filter
    # (data11a).  No filename claim: future opens still drop.
    # Judged on every call, cache hit or miss: time passing is
    # not in the cache key, so this filter and the verdicts
    # below must never be frozen into the cached frame.
    claims = _filename_tf_claims(path.name)
    now = _now_utc()
    if not len(out):
        pass
    elif len(claims) == 1:
        step = pd.Timedelta(
            minutes=_TF_CLAIM_MINUTES[claims.pop()])
        out = out[out.index + step <= now]
    else:
        out = out[out.index <= now]
    if len(out) and not _gold_scale_ok(out):
        raise ValueError(
            f"{_label(path)}: foreign-scale bars in gold file")
    if not _filename_granularity_ok(out, path.name):
        raise ValueError(
            f"{_label(path)}: bars do not prove the filename "
            "granularity")
    if not _hole_ok(out):
        raise ValueError(
            f"{_label(path)}: interior hole in gold file")
    return out


def _parse_oanda(raw: bytes, path: Path) -> pd.DataFrame:
    """The byte-pure half of _load_oanda: parse + sound bars,
    before the now/closed filter and its verdicts."""
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except pd.errors.EmptyDataError as e:
        raise ValueError(f"{_label(path)}: empty csv") from e
    except pd.errors.ParserError as e:
        raise ValueError(f"{_label(path)}: corrupt csv") from e
    need = ["ts", "open", "high", "low", "close", "volume"]
    _check_csv_headers(df, need, path)
    if not claim_columns_ok(df, ("XAUUSD", "XAU", "GOLD")):
        raise ValueError(
            f"{_label(path)}: foreign identity claim column")
    if not len(df):
        raise ValueError(f"{_label(path)}: no rows")
    if df["ts"].dtype.kind in "fiu":
        # Epoch SECONDS (the raw terminal shape): read as ns
        # every bar landed in 1970.  Sane band only — a
        # millisecond stamp is out of band, never guessed.
        secs = pd.to_numeric(df["ts"], errors="coerce").astype(
            "float64")
        lo = pd.Timestamp("2000-01-01", tz="UTC").timestamp()
        hi = pd.Timestamp("2100-01-01", tz="UTC").timestamp()
        # Whole seconds only: a fractional epoch is a subsecond
        # bar, never an H1/M15/M5 open (data7b).
        secs = secs.where((secs >= lo) & (secs < hi)
                          & (secs % 1 == 0))
        df["ts"] = pd.to_datetime(secs, unit="s", utc=True,
                                  errors="coerce")
    elif df["ts"].dtype.kind == "b":
        df["ts"] = pd.Series(pd.NaT, index=df.index,
                             dtype="datetime64[ns, UTC]")
    else:
        # String stamps must be full ASCII instants; date-only,
        # time-only and respelled strings never guess one.
        df["ts"] = df["ts"].map(_strict_stamp_text)
        df["ts"] = pd.to_datetime(df["ts"], utc=True,
                                  errors="coerce")
    df = df[df["ts"].notna()
            & (df["ts"].dt.year >= 2000)
            & (df["ts"].dt.year <= 2100)]
    if not len(df):
        raise ValueError(f"{_label(path)}: no parseable timestamps")
    df = df.set_index("ts").sort_index(kind="stable")
    df = _dedupe_divergent(
        df[["open", "high", "low", "close", "volume"]])
    return sound_bars(df)


def _parse_m1_month(raw: bytes, path: Path,
                    month: pd.Timestamp) -> pd.DataFrame:
    """The byte-pure half of one M1 month file: parse, stamp
    and month-identity checks, OHLC frame (possibly empty)."""
    try:
        d = pd.read_csv(io.BytesIO(raw))
    except pd.errors.EmptyDataError as e:
        raise ValueError(f"{_label(path)}: empty csv") from e
    except pd.errors.ParserError as e:
        raise ValueError(
            f"{_label(path)}: corrupt csv") from e
    need = ["timestamp", "open", "high", "low", "close"]
    _check_csv_headers(d, need, path)
    if not claim_columns_ok(d, ("XAUUSD", "XAU", "GOLD")):
        raise ValueError(
            f"{_label(path)}: foreign identity claim "
            "column")
    if not len(d):
        return d[["open", "high", "low", "close"]]
    if d["timestamp"].dtype.kind not in "fiu":
        raise ValueError(
            f"{_label(path)}: timestamp must be epoch ms numbers")
    stamps = pd.to_numeric(
        d["timestamp"], errors="coerce").astype("float64")
    # Epoch ms must be exact whole milliseconds on
    # the minute: a fractional-ms stamp is a
    # subsecond bar, never an M1 open.
    if not bool(((stamps % 60000) == 0).all()):
        raise ValueError(
            f"{_label(path)}: timestamp must be whole-minute "
            "epoch ms")
    d["ts"] = pd.to_datetime(d["timestamp"], unit="ms",
                             utc=True, errors="coerce")
    d = d[d["ts"].notna()]
    d = d.set_index("ts").sort_index()
    # The month filename is the identity: another
    # month's bars in this file are not this
    # month's M1 tape, even when the requested
    # window matches the bars (data11a).
    month_end = month + pd.DateOffset(months=1)
    if len(d) and (d.index.min() < month
                   or d.index.max() >= month_end):
        raise ValueError(
            f"{_label(path)}: bars outside the "
            "filename month")
    return d[["open", "high", "low", "close"]]


def _load_m1(m1_dir: Path, start: pd.Timestamp,
             end: pd.Timestamp) -> pd.DataFrame:
    """Real Dukascopy bid M1 bars in [start, end].  One CSV per month;
    timestamps are epoch milliseconds, UTC."""
    m1_dir = _path_or_error(m1_dir, "m1 dir")
    start, end = to_utc(start), to_utc(end)
    if end < start:
        raise ValueError(f"m1 window {start}..{end} is inverted")
    frames: list[pd.DataFrame] = []
    month = pd.Timestamp(start.year, start.month, 1, tz="UTC")
    last = pd.Timestamp(end.year, end.month, 1, tz="UTC")
    while month <= last:
        path = m1_dir / f"xauusd_bid_m1_{month.year}_{month.month:02d}.csv"
        if path.exists() or path.is_symlink():
            # Per-month-file parse cached by content (see
            # _CSV_FRAME_CACHE); the window, dedupe, sound,
            # now/closed filter and verdicts below re-run on
            # every call, so no window or verdict is frozen.
            raw, mtime_ns, size = _csv_bytes_and_stat(path)
            key = _csv_cache_key("m1", path, raw, mtime_ns, size)
            frame = _csv_cache_get(key)
            if frame is None:
                frame = _parse_m1_month(raw, path, month)
                _csv_cache_put(key, frame)
            if len(frame):
                frames.append(frame)
        month += pd.DateOffset(months=1)
    if not frames:
        raise FileNotFoundError(
            f"no M1 data in {_label(m1_dir)} for {start}..{end} — "
            "M1 is real Dukascopy bid M1 (xauusd_bid_m1_YYYY_MM.csv, "
            "one file per month); point GS_M1_DATA_DIR at a directory "
            "holding those files, or place them in data/m1/")
    out = pd.concat(frames).sort_index(kind="stable")
    out = out[(out.index >= start) & (out.index <= end)]
    out["volume"] = 0  # Dukascopy bid file carries no volume
    out = _dedupe_divergent(out)
    out = sound_bars(out[["open", "high", "low", "close", "volume"]])
    # Closed M1 bars only: the forming current minute (and
    # any future bar) is not a final print (data11a).
    if len(out):
        out = out[out.index + pd.Timedelta(minutes=1)
                  <= _now_utc()]
    if len(out) and not _gold_scale_ok(out):
        raise ValueError("foreign-scale bars in gold M1 file")
    if not _filename_granularity_ok(out, "", default_tf="M1"):
        raise ValueError(
            "M1 file bars do not prove the M1 granularity")
    if not _hole_ok(out):
        raise ValueError("interior hole in gold M1 file")
    return out


def _aggregate(lower: pd.DataFrame, rule: str, minutes: int,
                as_of: pd.Timestamp | None = None,
                lower_minutes: int | None = None) -> pd.DataFrame:
    """Aggregate a higher timeframe from a lower frame's bars.

    ``rule`` is the pandas resample rule (``"24h"`` / ``"4h"`` /
    ``"2h"`` / ``"30min"`` / ``"3min"``), aligned to the UTC day
    start so H2 sits on even hours, D1 on midnight, M30 on :00/:30
    and M3 on 3-minute boundaries.  A window with no lower bars
    produces NO bar (dropna — the gap is never forward-filled).
    When ``as_of`` is given, a bar whose window has not closed by
    ``as_of`` is dropped — the derived frame is closed-bars-only
    for ANY as_of, so the snapshot's last-close assertion holds
    (this also fixes the latent H4 case: the old ``_h4_from_h1``
    kept a forming H4 bar whenever as_of fell inside its window).
    When ``as_of`` is None (forward replay), bars are returned by
    their open time with no closed filter — the replay reads them
    as completed bars, like the native forward frames.  Coverage
    (below) applies either way: a derived bar is never minted
    from concentrated, offset, or half-empty lower bars."""
    # Exact rule/minutes pairs only: a mismatch (4h rule, 5
    # minutes) leaked the forming bar past the closed filter, and
    # 1ns/0min/huge rules were an OOM/ZeroDiv/OutOfBounds vector.
    allowed = {"3min": 3, "30min": 30, "2h": 120, "4h": 240,
               "24h": 1440}
    mins = exact_int(minutes, 1, 1440)
    rule = plain_str(rule)
    if mins is None or rule is None \
            or allowed.get(rule) != mins:
        raise ValueError("unusable aggregate rule/minutes")
    declared = None
    if lower_minutes is not None:
        declared = exact_int(lower_minutes, 1, 1440)
        if declared is None or declared >= mins \
                or mins % declared != 0:
            raise ValueError("unusable lower clock")
    if as_of is not None:
        as_of = to_utc(as_of)
    lower = sound_bars(lower)
    if not len(lower):
        return lower
    if "volume" not in lower.columns:
        lower = lower.assign(volume=0.0)
    agg = lower.resample(rule, origin="start_day").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last",
         "volume": "sum"})
    agg = agg.dropna(subset=["open", "high", "low", "close"])
    if as_of is not None:
        # Closed bars only: window end <= as_of.
        agg = agg[agg.index + pd.Timedelta(minutes=mins) <= as_of]
    if len(agg):
        # Coverage, closed or forward: a derived bar must be
        # substantially covered by lower bars OF THEIR OWN
        # CLOCK.  Half-count alone let 12 morning H1 bars pose
        # as a D1 and 120 M1 bars (2h) pose as an H4; :30-offset
        # H1 bars are not H1 bars at all.  So: lower bars sit
        # on the inferred lower grid, at least three-quarters
        # of the window's bars are present with no internal
        # hole beyond one missing bar (the D1 daily-break /
        # holiday-early-close hole excepted, below), they span
        # at least half
        # the window, and both halves carry bars.
        # Edge-completeness stays too strict for real gold
        # hours (the daily break eats the midnight/last H1).
        epoch = epoch_ns(lower.index)
        if epoch is None:
            return sound_bars(agg.iloc[0:0])
        diffs = np.diff(epoch)
        if declared is not None:
            # The declared lower clock is the coverage clock:
            # spacing inference let 12 morning H1 bars pose as
            # H2-spaced coverage and an off-grid :30 bar's high
            # leak into the D1 (intel7b).  Every lower bar sits
            # on the declared grid or the derived bar is absent.
            step = declared * 60 * 10**9
        else:
            step = int(diffs.min()) if len(diffs) else None
            # Undeclared: the inferred step must itself be a
            # real timeframe clock — two bars 12h apart do not
            # mint a D1 (intel7b).
            if step is not None and step // (60 * 10**9) \
                    not in TF_MINUTES.values():
                step = None
        if step is None or step <= 0 or step >= mins * 60 * 10**9 \
                or (mins * 60 * 10**9) % step != 0 \
                or bool((epoch % step != 0).any()):
            agg = agg.iloc[0:0]
        else:
            expected = mins * 60 * 10**9 / step
            complete = []
            for ts in agg.index:
                lo_i = int(np.searchsorted(epoch, ts.value))
                hi_i = int(np.searchsorted(
                    epoch, ts.value + mins * 60 * 10**9))
                count = hi_i - lo_i
                if count * 4 < expected * 3 or count == 0:
                    # Half coverage minted a D1 from two
                    # concentrated clusters (intel8b) and
                    # evenly-thin two-thirds coverage (every
                    # third H1 missing) minted one missing
                    # every third extreme (intel9b);
                    # three-quarters is the floor (the
                    # daily-break H4 is exactly 3/4, a real
                    # D1 is 23/24).
                    continue
                if count > 1:
                    _gaps = np.diff(epoch[lo_i:hi_i])
                    _bad_hole = False
                    for _gi in np.flatnonzero(_gaps > 2 * step):
                        # One exemption: a D1 hole that IS the
                        # market's daily break widened by a
                        # holiday early close (Labor/Memorial
                        # Day: H1 19/20/21Z absent, reopen
                        # 22Z; Thanksgiving 20/21/22Z, reopen
                        # 23Z — 21/24 bars, both halves, full
                        # span).  The missing interval must
                        # cover a daily-break hour start
                        # (21Z summer / 22Z winter, 17:00 ET)
                        # and span at most 3h of missing bars:
                        # the market was closed, so no extreme
                        # exists to miss.  A mid-session hole
                        # (intel9b's missing 10/11Z) is missing
                        # DATA and still refuses the bar —
                        # rejecting the real holiday D1 also
                        # shifted swing confirmation a day and
                        # flattened the D1 bias (battery52).
                        _gap = int(_gaps[_gi])
                        _miss_lo = int(epoch[lo_i + _gi]) + step
                        _miss_hi = _miss_lo + _gap - step
                        _break = any(
                            (_t // 10**9 // 3600) % 24 in (21, 22)
                            and (_t // 10**9) % 3600 == 0
                            for _t in range(_miss_lo, _miss_hi,
                                            step))
                        if not (mins == 1440 and _break
                                and _gap - step
                                <= 3 * 3600 * 10**9):
                            _bad_hole = True
                            break
                    if _bad_hole:
                        continue  # internal hole beyond the one
                        # missing bar of the daily break:
                        # clusters, not coverage
                # Edge truncation: 18 morning H1 bars are not
                # a D1 whose close is the 17:00 print, and 18
                # late bars are not a D1 missing its open.
                # The daily break / Friday close eats at most
                # an eighth of the window at either edge
                # (reader11c).
                edge = max(1, int(expected // 8)) * step
                if epoch[lo_i] > ts.value + edge or \
                        epoch[hi_i - 1] < ts.value \
                        + mins * 60 * 10**9 - edge - step:
                    continue
                span = (epoch[hi_i - 1] - epoch[lo_i]) / 1e9
                if span * 2 < mins * 60 - step / 1e9:
                    continue
                mid = ts.value + mins * 30 * 10**9
                first_half = int(np.searchsorted(
                    epoch, mid)) - lo_i
                if first_half == 0 or first_half == count:
                    continue
                complete.append(ts)
            agg = agg.loc[complete]
    # Volume sum can overflow to inf/NaN: that bar is absent,
    # never a NaN-volume bar handed downstream.
    return sound_bars(agg)


def _h4_from_h1(h1_closed: pd.DataFrame,
                as_of: pd.Timestamp) -> pd.DataFrame:
    """H4 bars from closed H1 bars, aligned to UTC day start."""
    return _aggregate(h1_closed, "4h", 240, as_of,
                      lower_minutes=60)


def load_frames(as_of: pd.Timestamp, data_dir: Path | str | None = None,
                m1_dir: Path | str | None = None,
                m1_lookback_days: int = 10) -> dict[str, pd.DataFrame]:
    """Load all nine slice timeframes as closed-bars-only frames.

    Returns ``{"D1": df, "H4": df, "H2": df, "H1": df, "M30": df,
    "M15": df, "M5": df, "M3": df, "M1": df}`` where every bar in
    every frame closed at or before ``as_of``.  D1/H4/H2 are derived
    from closed H1; M30 from closed M15; M3 from closed M1; M1 is
    real Dukascopy bid M1.
    """
    as_of = to_utc(as_of)
    lookback = finite_number(m1_lookback_days)
    if lookback is None or not 0 < lookback <= 366:
        raise ValueError(
            "m1_lookback_days must be finite, positive, <= 366")
    # data_dir=0/False/"" silently read the REAL default dir.
    data_dir = (_path_or_error(data_dir, "data_dir")
                if data_dir is not None else DEFAULT_DATA_DIR)
    if m1_dir is None:
        m1_dir = default_m1_dir()
    m1_dir = _path_or_error(m1_dir, "m1_dir")

    h1 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_H1_20241001_20261012.csv"),
                 as_of, "H1")
    m15 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_M15_20241001_20261012.csv"),
                  as_of, "M15")
    m5 = _closed(_load_oanda(data_dir / "OANDA_XAU_USD_M5_20260401_20261012.csv"),
                 as_of, "M5")
    m1_start = as_of - pd.Timedelta(days=lookback)
    m1 = _closed(_load_m1(m1_dir, m1_start, as_of), as_of, "M1")
    d1 = _aggregate(h1, "24h", 1440, as_of, lower_minutes=60)
    h4 = _h4_from_h1(h1, as_of)
    h2 = _aggregate(h1, "2h", 120, as_of, lower_minutes=60)
    m30 = _aggregate(m15, "30min", 30, as_of, lower_minutes=15)
    m3 = _aggregate(m1, "3min", 3, as_of, lower_minutes=1)

    # Keep a bounded history per timeframe (enough for structure/ATR).
    # H1 is kept long enough to cover the D1 window (60 D1 bars =
    # 1440 H1 bars) and the H4 window (300 H4 bars = 1200 H1 bars)
    # so the frames stay consistent.  M15 is kept long enough to
    # cover the M30 window (400 M30 bars = 800 M15 bars).
    keep = {"D1": 60, "H4": 300, "H2": 300, "H1": 1500, "M30": 400,
            "M15": 900, "M5": 1200, "M3": 1200, "M1": 8000}
    # Deep copies: a tail view shares blocks with the full
    # internal frame, so a consumer's in-place write (CoW off)
    # would rewrite bars other frames were derived from.
    frames = {tf: src.tail(keep[tf]).copy(deep=True)
              for tf, src in (("D1", d1), ("H4", h4), ("H2", h2),
                              ("H1", h1), ("M30", m30),
                              ("M15", m15), ("M5", m5),
                              ("M3", m3), ("M1", m1))}
    for tf, df in frames.items():
        if len(df) == 0:
            raise ValueError(f"no closed {tf} bars at or before {as_of}")
    return frames


def load_forward(as_of: pd.Timestamp, tf: str,
                 hours: float = 8.0,
                 data_dir: Path | str | None = None,
                 m1_dir: Path | str | None = None) -> pd.DataFrame:
    """Forward replay bars in [as_of, as_of+hours) (simulation
    only).  The bar opening AT as_of is included — it was not
    closed at the decision instant, so the decision never read
    it — and no bar (native or derived) carries data from at
    or after the horizon end.  These are never used for the
    decision; the replay records what happened after it."""
    as_of = to_utc(as_of)
    tf = plain_tf(tf)
    if tf is None:
        raise ValueError(f"no forward loader for {tf!r}")
    hrs = finite_number(hours)
    if hrs is None or not 0 < hrs <= 24 * 366:
        raise ValueError(
            "forward hours must be finite, positive, <= 8784")
    data_dir = (_path_or_error(data_dir, "data_dir")
                if data_dir is not None else DEFAULT_DATA_DIR)
    if m1_dir is not None:
        _path_or_error(m1_dir, "m1_dir")  # junk refused, any tf
    end = as_of + pd.Timedelta(hours=hrs)
    # Replay window [as_of, end): the bar OPENING at as_of is
    # the first forward bar (it was not closed at the decision
    # instant, so the decision never read it); a bar opening
    # at end lies wholly beyond the horizon.  Derived bars
    # must complete inside the window — aggregating the whole
    # lower file let a D1 bar carry a high from after end.
    if tf == "M1":
        if m1_dir is None:
            m1_dir = default_m1_dir()
        frame = _load_m1(_path_or_error(m1_dir, "m1_dir"), as_of, end)
    elif tf == "M5":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_M5_20260401_20261012.csv")
    elif tf == "M15":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_M15_20241001_20261012.csv")
    elif tf == "H1":
        frame = _load_oanda(
            data_dir / "OANDA_XAU_USD_H1_20241001_20261012.csv")
    elif tf in ("D1", "H4", "H2", "M30", "M3"):
        if tf == "M3":
            if m1_dir is None:
                m1_dir = default_m1_dir()
            lower = _load_m1(_path_or_error(m1_dir, "m1_dir"),
                             as_of, end)
            rule = "3min"
        elif tf == "M30":
            lower = _load_oanda(
                data_dir / "OANDA_XAU_USD_M15_20241001_20261012.csv")
            rule = "30min"
        else:
            lower = _load_oanda(
                data_dir / "OANDA_XAU_USD_H1_20241001_20261012.csv")
            rule = {"D1": "24h", "H4": "4h", "H2": "2h"}[tf]
        lower = lower[(lower.index >= as_of)
                      & (lower.index < end)]
        frame = _aggregate(
            lower, rule, TF_MINUTES[tf],
            lower_minutes={"D1": 60, "H4": 60, "H2": 60,
                           "M30": 15, "M3": 1}[tf])
        if not len(frame):
            return frame
        return frame[(frame.index >= as_of)
                     & (frame.index + pd.Timedelta(
                         minutes=TF_MINUTES[tf]) <= end)].copy()
    else:
        raise ValueError(f"no forward loader for {tf}")
    # Complete inside the horizon, native too: a bar opening
    # inside a sub-bar horizon carries data from after the
    # horizon end (intel7b).
    return frame[(frame.index >= as_of)
                 & (frame.index + pd.Timedelta(
                     minutes=TF_MINUTES[tf]) <= end)].copy()


def feed_snapshot_id(as_of: pd.Timestamp) -> str:
    """One snapshot ID for a bundle: the as_of instant + the data
    versions it was read from."""
    return (f"slice-{to_utc(as_of).strftime('%Y%m%dT%H%M%SZ')}"
            f"-oanda20261012-dukascopy-m1-202610")
