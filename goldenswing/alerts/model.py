"""The Alert model: one signal, its chart, and its full text thesis."""
from __future__ import annotations

import base64 as _base64
import codecs as _codecs
import hashlib
import html as _html
import itertools
import math
import numbers
import re
import unicodedata
from collections import ChainMap, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from types import MappingProxyType, SimpleNamespace
from urllib.parse import unquote as _unquote

from .narrator import (
    encoded_secret_text,
    encoded_secret_token,
    format_score,
    narrate,
    phrase_dissent,
)

# --------------------------------------------------------------------- #
# Shared strict-value helpers for the alerts surface.  The rule across
# every alert rendering/serialization path: bool/str are not numbers,
# non-finite/huge numerics are unknown (never inf/nan in output), and
# text fields are single-line (no injected fake lines).
# --------------------------------------------------------------------- #
#: Digit-bomb bound: an exact int past this is junk, never a
#: ticket/count/index/size — str(10**100000) alone is a DoS.
MAX_EXACT_INT = 10 ** 18
#: Per-field magnitude bounds: a price/PnL of 1e308 is finite but
#: formatting it is a 300-digit lie; past the bound it is unknown.
MAX_PRICE = 1e12
MAX_MONEY = 1e15
MAX_R = 1e6
GOLDEN_SCORE = 60.0
MAX_TARGETS = 10
MAX_FACTORS = 50
MAX_CHART_BYTES = 20 * 1024 * 1024


def exact_str(value) -> str | None:
    """The exact underlying str, else None (tg6a).

    A str subclass whose __iter__/replace/strip lie claims one
    text to classification while every later stage that reads
    the stored value (json, socket, filesystem) sees another.
    Classification and rendering must read the same characters:
    extract the stored value once, at the boundary."""
    if type(value) is str:
        return value
    if isinstance(value, str):
        return str.__getitem__(value, slice(None))
    return None


def exact_sequence(value) -> list | None:
    """Stored members of a list/tuple as an exact list, else
    None.  A list subclass whose __iter__/__getitem__ lie hides
    its stored members from validation while a later exact read
    (or the dispatch leg) sees them."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(None))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None)))
    # Geo15c stored containers: deque members and
    # mappingproxy/ChainMap stored values are the record
    # they carry (honest factors/targets ride, stored
    # dissent binds), read from storage, never a lying
    # iterator/getter.  Every ChainMap map judges.
    if isinstance(value, deque):
        try:
            return list(deque.__iter__(value))[:10000]
        except Exception:  # noqa: BLE001 - junk container
            return None
    if isinstance(value, MappingProxyType):
        try:
            return [item for _k, item in
                    dict.items(dict(value))][:10000]
        except Exception:  # noqa: BLE001 - junk container
            return None
    if isinstance(value, ChainMap):
        stored = getattr(value, "__dict__", None)
        maps = stored.get("maps") if isinstance(
            stored, dict) else None
        if not isinstance(maps, (list, tuple)):
            return None
        out = []
        for one in list(maps)[:20]:
            if isinstance(one, dict):
                out.extend(
                    item for _k, item in dict.items(one))
            elif isinstance(one, MappingProxyType):
                out.extend(
                    item for _k, item in
                    dict.items(dict(one)))
        return out[:10000]
    return None


def exact_dict(value) -> dict | None:
    """Stored items of a dict as an exact dict with exact str
    keys, else None.  A dict subclass whose get/__contains__
    lie answers validation with claimed values over stored
    ones; duplicate keys after exact extraction (a str-subclass
    key stored as the same name) are a second contradictory
    read and refuse the whole mapping."""
    # tg15c container dress: mappingproxy stored items
    # and every ChainMap map are the record they carry;
    # a conflicting duplicate key across maps is two
    # truths and refuses the whole mapping.
    if isinstance(value, MappingProxyType):
        try:
            rows = list(dict.items(dict(value)))
        except Exception:  # noqa: BLE001 - junk container
            return None
    elif isinstance(value, ChainMap):
        stored = getattr(value, "__dict__", None)
        maps = stored.get("maps") if isinstance(
            stored, dict) else None
        if not isinstance(maps, (list, tuple)):
            return None
        rows = []
        for one in list(maps)[:20]:
            if isinstance(one, dict):
                rows.extend(dict.items(one))
            elif isinstance(one, MappingProxyType):
                rows.extend(dict.items(dict(one)))
            else:
                return None
    elif isinstance(value, dict):
        rows = None
    else:
        return None
    out: dict = {}
    try:
        for key, item in rows if rows is not None \
                else dict.items(value):
            exact_key = exact_str(key) \
                if isinstance(key, str) else key
            if exact_key in out:
                if out[exact_key] is not item and \
                        out[exact_key] != item:
                    return None
                continue
            out[exact_key] = item
    except Exception:  # noqa: BLE001 — evil key hash/eq (tg7c:
        return None     # a raising __hash__ crashed the summary)
    return out


def _stored_field(obj, name, default=None):
    """Stored field wins over a descriptor (geo15c):
    a property claiming clean factors/targets over
    stored dissent never renders; a descriptor-only
    duck still reads through getattr."""
    stored = getattr(obj, "__dict__", None)
    if isinstance(stored, dict) and name in stored:
        return dict.get(stored, name)
    return getattr(obj, name, default)


def snapshot_bytes(value, cap: int | None = None) -> bytes | None:
    """Exact bytes snapshot of a bytes-like, else None.

    Length is read from the buffer (memoryview nbytes), never
    a lying __len__ on a bytes/bytearray subclass that claims
    5 while storing megabytes past the cap; the copy also
    freezes a mutable bytearray between legs."""
    if not isinstance(value, (bytes, bytearray, memoryview)):
        return None
    try:
        view = memoryview(value)
        if cap is not None and view.nbytes > cap:
            return None
        return bytes(view)
    except Exception:  # noqa: BLE001 — junk buffer unknown
        return None


def exact_datetime(value) -> datetime | None:
    """An exact datetime rebuilt from stored fields, else None.

    A datetime subclass whose strftime/tzinfo/year lie renders
    a claimed stamp over the stored one; the getset descriptors
    read the stored fields."""
    if not isinstance(value, datetime):
        return None
    try:
        exact = datetime(
            datetime.year.__get__(value),
            datetime.month.__get__(value),
            datetime.day.__get__(value),
            datetime.hour.__get__(value),
            datetime.minute.__get__(value),
            datetime.second.__get__(value),
            datetime.microsecond.__get__(value),
            tzinfo=datetime.tzinfo.__get__(value),
            fold=datetime.fold.__get__(value))
    except Exception:  # noqa: BLE001 — junk stamp is unknown
        return None
    if exact.tzinfo is not None:
        # config13b evil tz: a tzinfo whose utcoffset raises
        # or lies outside ±24h crashed summary/day judges
        # and dressed a wall time as a converted stamp.
        # Unverifiable zone = naive wall time, no UTC claim.
        try:
            offset = exact.utcoffset()
        except Exception:  # noqa: BLE001 — evil tz
            offset = None
        if type(offset) is not timedelta or not (
                timedelta(hours=-24) < offset
                < timedelta(hours=24)):
            exact = exact.replace(tzinfo=None)
    return exact


def finite_number(value) -> float | None:
    """Exact finite real number or None (bool/str/bytes/huge
    refused).

    Stored value wins (tg6a): a float subclass whose __float__
    claims 90 over a stored 10 once forged a GOLDEN score;
    a custom Real with no stored value at all is refused, as
    is any __float__ claim.  numpy scalars (honest C values
    from the detector) still read."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, Fraction):
            out = (Fraction.numerator.fget(value)
                   / Fraction.denominator.fget(value))
        elif isinstance(value, numbers.Real) and \
                type(value).__module__ == "numpy":
            out = float(value)
        else:
            return None
    except Exception:  # noqa: BLE001 — tg7c: an uninitialised
        return None     # Fraction raised AttributeError here
    return out if math.isfinite(out) else None


def bounded_number(value, cap: float) -> float | None:
    """Finite number within +/-cap or None (unknown)."""
    out = finite_number(value)
    return out if out is not None and abs(out) <= cap else None


def price_number(value) -> float | None:
    """A positive, sane-magnitude price or None."""
    out = bounded_number(value, MAX_PRICE)
    return out if out is not None and out > 0 else None


def score_number(value) -> float | None:
    """A score on its 0-100 scale or None (unknown, never clamped
    into a fabricated 100)."""
    out = finite_number(value)
    return out if out is not None and 0.0 <= out <= 100.0 else None


def exact_int(value) -> int | None:
    """Exact integer or None (bool/float/str refused, digit bombs
    past 1e18 refused before any str() of them)."""
    if isinstance(value, bool):
        return None
    try:
        # Exact underlying value for int subclasses: a lying
        # __int__ once forged direction 0 into LONG (tg5a).
        # A custom Integral has no stored value to extract —
        # its __int__ claim is refused (tg6a); numpy integers
        # are honest C values and still read.
        if isinstance(value, int):
            out = int.__int__(value)
        elif isinstance(value, numbers.Integral) and \
                type(value).__module__ == "numpy":
            out = int(value)
        else:
            return None
    except Exception:  # noqa: BLE001 — evil Integral dress
        return None
    return out if abs(out) <= MAX_EXACT_INT else None


def direction_value(value) -> int | None:
    """Exactly +1/-1 (exact int) or None — unknown, never SHORT."""
    ivalue = exact_int(value)
    return ivalue if ivalue in (1, -1) else None


def single_line_text(value, default: str = "",
                     limit: int | None = None) -> str:
    """A str as one printable line: controls/surrogates/newlines
    become spaces and whitespace collapses.  Non-str is ``default``
    (never a repr of junk)."""
    value = exact_str(value)
    if value is None:
        return default
    cleaned = "".join(
        ch if ch.isprintable() else " " for ch in value)
    # Dynamic text is DATA, never markup: neutralise the Telegram
    # span markers so a factor/instrument cannot inject bold/code
    # spans into the rendered message.
    cleaned = cleaned.replace("`", "'")
    # Iterate (tg7c): one pass over "*****TAKE*****" left a
    # fresh "**" pair at the seam and the renderer bolded it.
    while "**" in cleaned:
        cleaned = cleaned.replace("**", "* *")
    out = " ".join(cleaned.split())
    lim = exact_int(limit) if limit is not None else None
    if lim is not None:
        if lim <= 0:
            return ""
        if len(out) > lim:
            out = out[:lim - 1].rstrip() + "…" if lim > 1 else "…"
    return out


_VERDICT_HEADS = frozenset({
    "take", "takes", "taken", "filled", "fills", "execute",
    "executed", "executing", "execution", "entered",
    "entering", "closed", "closes", "closing", "long",
    "longs", "short", "shorts", "buy", "buys", "sell",
    "sells", "live", "signal", "signals", "skipped",
    "blocked", "refused", "rejected", "verdict",
    # tg11c lifecycle dress: bought/sold/longing/untaken
    # open a verdict line exactly like take/filled.
    "bought", "sold", "longing", "shorting", "untaken",
    "breakeven",
    # Geo14c: PASS is a verdict head exactly like TAKE —
    # a dynamic "PASS — geometry floor passed" factor
    # opened as the outcome it claimed.
    "pass", "passed", "approved", "cleared",
    # tg14c TAKE synonyms: greenlit/took open a verdict
    # line exactly like take.
    "greenlit", "greenlight", "took"})
_VERDICT_PAIRS = frozenset({
    ("not", "taken"), ("no", "trade"), ("order", "filled"),
    ("order", "executed"), ("position", "open"),
    ("position", "opened"), ("entry", "refused"),
    ("entry", "taken"), ("entry", "filled"),
    ("now", "long"), ("now", "short"), ("went", "long"),
    ("went", "short"), ("trade", "refused"),
    ("trade", "skipped"), ("trade", "blocked"),
    # tg11c: TP/SL-hit, in-position, go-long and friends.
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
    ("floor", "passed"), ("geometry", "passed"),
    ("green", "light"), ("cleared", "to"),
    ("approved", "entry"), ("entry", "approved"),
    # tg14c TAKE/PASS synonyms in pair dress.
    ("go", "ahead"), ("enter", "long"),
    ("enter", "short"), ("position", "taken"),
    ("trade", "taken"), ("fill", "confirmed"),
    ("confirmed", "fill"), ("we", "took"),
    ("checks", "passed")})
_VERDICT_COMPLEMENTS = frozenset({
    "filled", "taken", "long", "short", "buy", "sell",
    "now", "live", "signal", "trade", "position", "order",
    "open", "opened", "executed", "closed", "hit",
    "banked", "locked", "working", "on"})
_VERDICT_CONFUSABLES = str.maketrans({
    "\u0442": "t", "\u0430": "a", "\u043a": "k",
    "\u0435": "e", "\u043e": "o", "\u0441": "c",
    "\u0445": "x", "\u0440": "p", "\u03c4": "t",
    "\u03b1": "a", "\u03ba": "k", "\u03b5": "e",
    # tg9b: stroked/dotless, symbol-leet, small-caps and
    # regional-indicator respellings of verdict words.
    "\u0167": "t", "\u0131": "i", "\u0142": "l",
    "\u00f8": "o", "\u0111": "d", "\u0127": "h",
    "@": "a", "$": "s", "!": "i", "+": "t",
    **{chr(0x1F1E6 + i): chr(ord("a") + i) for i in range(26)},
    **dict(zip(
        "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ",
        "abcdefghijklmnoprstuvwyz")),
    # Geo14c confusable scripts (Armenian/Cherokee/
    # Canadian/Coptic/IPA): pաssword is password.
    "\u0561": "a", "\u0565": "e", "\u056b": "i",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057e": "v",
    "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o",
    "\u0586": "f", "\u057d": "u", "\u0562": "b",
    "\u0563": "g", "\u0564": "d", "\u0566": "z",
    "\u056c": "l", "\u056e": "c", "\u0573": "j",
    "\u057b": "j", "\u0584": "q",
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
    "\u2cb0": "w", "\u2cb1": "w"})
_VERDICT_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b"})


_SECRET_LABELS = frozenset({
    "token", "accesstoken", "bottoken", "authtoken",
    "apikey", "secretkey", "privatekey", "sshkey", "secret",
    "password", "passwd", "pwd", "auth", "authorization",
    "credential", "credentials", "cookie", "session",
    "sessionid", "chatid", "ownerid", "mirrorid",
    "accountid",
    # tg11c label dress the boundary missed.
    "seedphrase", "recoveryphrase", "mnemonic",
    "passphrase", "passkey", "otp", "totp", "bearer",
    "refreshtoken", "clientsecret", "apisecret",
    "privatetoken", "signingkey", "encryptionkey",
    "masterkey", "accesskey", "authcode",
    "sessiontoken", "walletseed",
    # config11b seed/pin/recovery + code compounds.
    "seed", "pin", "recovery", "recoverycode", "backupcode",
    "verificationcode", "securitycode", "logincode",
    "onetimecode", "otpcode", "totpcode", "seedwords",
    "ssn", "2fa", "mfa", "cert", "private", "signing",
    "refresh", "access", "key", "apicredential",
    "clientkey", "sessioncookie", "csrftoken", "xsrftoken",
    "bearertoken", "masterpassword", "adminpassword",
    "rootpassword", "dbpassword", "databasepassword",
    # tg12c plain-phrase secrets beside exact fields.
    "passcode", "iban", "cvv", "cvv2", "cardnumber",
    "accountnumber", "sortcode", "routingnumber",
    "authenticatorcode", "passcodevalue",
    # tg13b identity labels: phone/email/account/login
    # beside a secret-shaped value rode out verbatim.
    "phone", "email", "account", "login",
    # config13b identity/credential labels.
    "authenticator", "backupcodes", "ssh", "digest",
    # tg14c: pass=/basic/digest/wallet/keystore/vault
    # beside a secret-shaped value rode out verbatim;
    # honest prose ("pass rate", "wallet overview",
    # "basic structure") carries no such value and rides.
    "pass", "basic", "wallet", "keystore", "vault",
    # config14b synonym authority-id labels, like ownerid.
    "overlordid", "gatekeeperid", "sudoid", "sovereignid",
    "superuserid", "proprietorid", "keyholderid",
    "entitledid", "czarid", "supremeownerid"})
_SECRET_PROVIDER_RE = re.compile(
    r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:sk_live_|sk_test_|rk_live_|rk_test_|whsec_|"
    r"sk-proj-|sk-|gh[pousr]_|github_pat_|glpat-|xai-|hf_|"
    r"npm_|pypi-|dop_v1_|xox[baprs]-)[A-Za-z0-9_-]{8,}\b"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[A-Za-z0-9_-]{20,}\b"
    r"|\bya29\.[A-Za-z0-9_-]{8,}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}\b"
    r"|://[^\s/@:]+:[^\s/@]+@"
    r"|-{2,}BEGIN [A-Z ]*PRIVATE KEY-{2,}(?:\s+\S+)?")
#: Bare identity shapes (tg13b): an email address or an
#: international phone number is owner identity labelled
#: or not; a short email (a@b.com) is not secret-shaped
#: enough for the label word loop alone.
_IDENTITY_SHAPE_RE = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    r"|\+\d(?:[\s\-]?\d){6,14}\b")


#: ASCII subset of the confusable fold merged with leet:
#: NFKD/casefold/mark-strip are identity-or-lower on ASCII,
#: so an ASCII word folds in one translate (battery65 —
#: _clean_text redacts every status line and this ran
#: ~9.6k times per /status details reply).
_ASCII_FOLD = {
    **{k: v for k, v in _VERDICT_CONFUSABLES.items() if k < 128},
    **_VERDICT_LEET}
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_SKELETON_CACHE: dict[str, str] = {}
_ENCODED_SEP_RE = re.compile(
    r"%(?:3d|3a|20|09)|&#(?:61|58);|&#x(?:3d|3a);",
    re.IGNORECASE)
_LABEL_SEP_RE = re.compile(r"[:=]")
_LEET_DIGITS = frozenset("0134578")


def _skeleton_word(word: str, _cache={}) -> str:  # noqa: B006
    """One word past fullwidth/small-caps/homoglyph/leet
    dress, alphanumerics only (tg10c secret/claim labels).

    Exact-preserving fast paths (battery65): a plain
    lowercase word is its own skeleton; any ASCII word
    folds by lower + one translate; short exact words are
    memoized (status vocabulary repeats across every page)
    in a bounded closure cache — a planted module-level
    cache entry is not authority (geo16c checksummed
    cache shape), and a junk flood cannot grow it."""
    if type(word) is str and len(word) <= 64:
        hit = _cache.get(word)
        if hit is not None:
            return hit
        result = _skeleton_word_uncached(word)
        if len(_cache) >= 4096:
            _cache.clear()
        _cache[word] = result
        return result
    return _skeleton_word_uncached(word)


def _skeleton_word_uncached(word: str) -> str:
    if word.isascii():
        if word.isalpha() and word.islower():
            return word
        return _NON_ALNUM_RE.sub(
            "", word.lower().translate(_ASCII_FOLD))
    folded = unicodedata.normalize("NFKD", word).casefold()
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch).startswith("M")}
    if marks:
        folded = folded.translate(marks)
    folded = folded.translate(_VERDICT_CONFUSABLES)
    folded = folded.translate(_VERDICT_LEET)
    return _NON_ALNUM_RE.sub("", folded)


# perf20c trigger prefilter for _SECRET_PROVIDER_RE: every
# alternative implies one of these lowered substrings or a
# 5+-digit colon run.  The regex is case-sensitive, so a
# lowered trigger is a necessary condition in any dress.
_PROVIDER_TRIGGERS = (
    "sk_live_", "sk_test_", "rk_live_", "rk_test_",
    "whsec_", "sk-proj-", "sk-", "ghp_", "gho_", "ghu_",
    "ghs_", "ghr_", "github_pat_", "glpat-", "xai-",
    "hf_", "npm_", "pypi-", "dop_v1_", "xox", "sg.",
    "akia", "asia", "aiza", "ya29.", "eyj", "://",
    "private")
_DIGIT_COLON_RE = re.compile(r"\d{5,}:")
# ASCII-fold as a bytes table: _ASCII_FOLD's char map plus
# deletion of every non-alnum byte, in one C translate.
_COMPACT_TABLE = bytes(
    _ASCII_FOLD.get(code, code) if isinstance(
        _ASCII_FOLD.get(code, code), int)
    else ord(_ASCII_FOLD[code]) for code in range(256))
_COMPACT_DELETE = bytes(
    code for code in range(256)
    if not (48 <= code <= 57 or 97 <= code <= 122
            or 65 <= code <= 90)
    and code not in _ASCII_FOLD)
_LABEL_BYTES = tuple(
    label.encode() for label in _SECRET_LABELS)


#: Honest compounds (tg12c): a count/clock/pattern fact is
#: not a credential -- token_count/fencing/session_open/
#: pin_bar/sweep_index/planned_targets/margin_*/currency_*/
#: stop_loss survive while session_token still redacts.
_HONEST_COMPOUNDS = frozenset({
    "tokencount", "passrate", "pwdindex",
    "fencingtoken", "pinbar", "sweepindex",
    "plannedtargets", "stoploss", "sessionopen",
    "sessionclose", "sessionopening", "sessionclosing",
    "sessionrange", "sessionhigh", "sessionlow",
    "sessionidcount", "sessionvolume", "sessionscore",
    "sessionlabel", "sessionname",
    # tg13b overreach: session_state=open is a market
    # fact, redacted whole by the session label affix.
    "sessionstate", "sessionstart", "sessionend"})
_HONEST_PREFIXES = ("margin", "currency")
#: Strong plain-phrase labels: the next token is the secret
#: however short (a labelled half must never ride out to be
#: completed by a later message, tg12c split-secret).
_STRONG_PHRASE_LABELS = frozenset({
    "passcode", "iban", "cvv", "cvv2", "otp", "totp",
    "seedphrase", "recoveryphrase", "mnemonic",
    "passphrase", "cardnumber", "accountnumber",
    "sortcode", "routingnumber", "authenticatorcode"})


def _honest_compound(skeleton: str) -> bool:
    return skeleton in _HONEST_COMPOUNDS or any(
        skeleton.startswith(prefix)
        and len(skeleton) > len(prefix)
        for prefix in _HONEST_PREFIXES)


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
    if len(candidate) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", candidate):
        raw = bytes.fromhex(candidate)
        if raw.hex() == candidate.lower():
            raws.append(raw)
    body = candidate.rstrip("=")
    if len(body) >= 4 and len(body) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+",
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
            if not re.fullmatch(alphabet, upper):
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
             for m in re.finditer(r"[A-Za-z]+", text)]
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
    tokens = [tok for tok in re.split(
        r"[ \t\r\n\-_./:;|]+", text.strip()) if tok]
    if len(tokens) >= 2:
        for i, start_tok in enumerate(tokens[:64]):
            if not 2 <= len(start_tok) <= 64 \
                    or not re.fullmatch(
                        r"[A-Za-z0-9+/=]+", start_tok):
                continue
            joined = start_tok
            for j in range(i + 1, min(len(tokens), i + 24)):
                tok = tokens[j]
                if not re.fullmatch(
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
    for token in re.findall(r"[A-Za-z0-9+/=_-]{4,}",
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
    "definitive", "authenticated", "valid",
    "recognized", "recognised")
_AUTH16_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo", "owner", "mirror")
_VOCAB16 = frozenset((
    "pass", "passed", "take", "approved", "cleared",
    "password", "passwd", "pwd", "passphrase",
    "passcode", "secret", "token", "bearer",
    "credential", "credentials", "apikey",
    "floorpassed", "geometryfloor", "belowfloor",
    "owner", "mirror", "bottoken", "chatid", "ownerid",
    "demo", "revoked", "authorization",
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
    toks = re.findall(r"[a-z0-9]+", reading.casefold())
    if set(toks) & _VOCAB16:
        return True
    compact = "".join(toks)
    return compact in _VOCAB16 or any(
        compact == pre + suf for pre in _AUTH16_PRE
        for suf in _AUTH16_SUF)


def _variants16(cand):
    out = {cand}
    dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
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
    if 2 <= len(_body16) <= 3 and re.fullmatch(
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
        "–", "-").replace("−", "-").replace("·", ".") \
        .replace("•", ".")
    toks = [t for t in re.split(r"[\s/|_:;]+", norm.strip())
            if t]
    if len(toks) >= 2 and all(t in _MORSE16 for t in toks):
        return "".join(_MORSE16[t] for t in toks)
    return None


def _puny16(text):
    out = []
    for tok in re.findall(r"xn--[A-Za-z0-9_-]+", text):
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


def _vocab16_fingerprint():
    # Sealed-cache shape (config16c): a verdict cached
    # while the judge vocab was tampered must not read
    # clean after restore; caches key on the vocab they
    # were computed under.
    return (_VOCAB16, _AUTH16_PRE, _AUTH16_SUF,
            globals().get("_CONFIG16_STEMS"))


def _cache16_vocab(cache):
    fingerprint = _vocab16_fingerprint()
    if cache.get("\0vocab16") != fingerprint:
        cache.clear()
        cache["\0vocab16"] = fingerprint


def _decode16(cand, depth=0, _cache={}):  # noqa: B006
    """Vocabulary readings of one dressed candidate."""
    out = set()
    if not isinstance(cand, str) or not cand \
            or len(cand) > 512:
        return out
    cand = cand.strip()
    _cache16_vocab(_cache)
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
                    c.isdigit() or c == "="
                    or not c.isalnum() for c in cand) \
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


# Config16c supplement merged into the round16 judge:
# morse letter/word seam respellings (slash/pipe letter
# seams, double-seam words, unicode dot/dash), per-word
# xn-- punycode and bare puny labels, reversed authority
# keys, and caesar/rot13/atbash/reversed-of-encoded
# short labels read as the plain config claim they name.
# Existing judges still decide: this only supplies the
# plain reading, gated on config stems so honest prose
# (pass_rate/official/real_volume/true_range/
# xn--mnchen-3ya/session/token_count) manufactures no
# twin.
_CONFIG16_STEMS = (
    "owner", "mirror", "authenticated", "valid",
    "recognized", "recognised", "official", "verified",
    "genuine", "actual", "connected", "healthy",
    "password", "apikey", "bottoken", "secret", "token",
    "chatid", "ownerid", "revoked", "authorization",
    "killswitch", "demoonly", "sendeverything",
    "keepoffmirror", "mirroristheowner")
_MORSE16_DIGITS = {
    "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9"}


def _config16_relevant(reading) -> bool:
    compact = re.sub(r"[^a-z0-9]", "",
                     str(reading).casefold())
    return any(stem in compact
               for stem in _CONFIG16_STEMS)


def _morse16_words(segment: str):
    """Spaced reading of one morse segment in any seam
    dress, or None when it is not morse whole."""
    norm = segment.replace("•", ".").replace("·", ".") \
        .replace("—", "-").replace("–", "-") \
        .replace("−", "-").strip()
    if not norm or not re.fullmatch(r"[.\-/| ]+", norm) \
            or not any(c in ".-" for c in norm):
        return None
    # Double seams and spaced single seams are word
    # boundaries; a lone seam inside a token is the
    # letter seam (slash/pipe letter dress), except a
    # lone seam between spaced letters, which is the
    # word seam (word-slash dress).
    norm = re.sub(r"\s*(?://|\|\|)\s*", "\x00", norm)
    norm = re.sub(r"\s+[/|]\s+", "\x00", norm)
    if " " in norm:
        norm = norm.replace("/", "\x00") \
            .replace("|", "\x00")
    words = []
    for chunk in norm.split("\x00"):
        letters = []
        for token in chunk.split():
            for code in re.split(r"[/|]", token):
                if not code:
                    continue
                char = _MORSE16.get(code) \
                    or _MORSE16_DIGITS.get(code)
                if char is None:
                    return None
                letters.append(char)
        if letters:
            words.append("".join(letters))
    if sum(len(w) for w in words) < 2:
        return None
    return " ".join(words)


def _config16_morse_readings(text: str) -> list:
    out = []
    # Whole text / assignment head is one morse segment.
    for segment, rest in ((text, ""),):
        reading = _morse16_words(segment)
        if reading:
            out.append(reading + rest)
    head, sep, tail = text.partition("=")
    if sep:
        reading = _morse16_words(head)
        if reading:
            out.append(reading + sep + tail)
    # Single-token seam dress beside plain prose:
    # slash/pipe letter seams carry the whole phrase
    # in one token.
    for match in list(re.finditer(r"\S+", text))[:64]:
        core = match.group().split("=", 1)[0]
        if any(c in core for c in "/|") \
                and any(c in core for c in ".•·-—–−"):
            reading = _morse16_words(core)
            if reading:
                out.append(reading)
                out.append(
                    text[:match.start()] + reading
                    + text[match.end():])
    # Morse run beside plain prose (mirror caption).
    tokens = list(re.finditer(r"\S+", text))[:64]
    run = []
    for match in tokens + [None]:
        token = match.group() if match else ""
        core = token.split("=", 1)[0]
        if core and re.fullmatch(
                r"[.\-•·—–−/|]+", core) \
                and (any(c in ".•·-—–−" for c in core)
                     or (run and core in ("/", "|"))):
            # A spaced word seam continues the run;
            # flushing per word manufactured fragment
            # readings ("only") that read as dissent
            # beside the honest whole (config16c).
            run.append(match)
            continue
        if len(run) >= 2:
            segment = text[run[0].start():run[-1].end()]
            reading = _morse16_words(
                segment.split("=", 1)[0])
            if reading:
                out.append(reading)
                out.append(
                    text[:run[0].start()] + reading
                    + text[run[-1].end():])
                if "=" in segment:
                    out.append(
                        reading + "="
                        + segment.split("=", 1)[1])
        run = []
    return out


def _config16_puny_readings(text: str) -> list:
    out = []
    tokens = re.findall(r"\S+", text)[:64]
    run = []
    for token in tokens + [None]:
        core = token.split("=", 1)[0] if token else ""
        word = None
        if core.lower().startswith("xn--"):
            body = core[4:]
            if body.endswith("-"):
                word = body[:-1]
            elif "-" in body:
                word = body.rsplit("-", 1)[0]
            else:
                try:
                    word = core.encode("ascii") \
                        .decode("idna")
                except Exception:  # noqa: BLE001
                    word = None
        elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-", core):
            # Bare puny label: password-/bot_token- is
            # the label it respells.
            word = core[:-1]
        if word and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*",
                                 word):
            run.append((word, token))
            continue
        if run:
            joined = " ".join(w for w, _t in run)
            out.append(joined)
            last = run[-1][1]
            if "=" in last:
                out.append(
                    joined + "=" + last.split("=", 1)[1])
            if len(run) == 1:
                out.append(run[0][0])
        run = []
    return out


def _config16_transformed_readings(text: str) -> list:
    out = []
    # Reversed whole claim / authority key.
    reversed_text = text[::-1]
    if reversed_text != text \
            and _config16_relevant(reversed_text):
        out.append(reversed_text)
    # Caesar plain phrase (bounded, stem-gated).
    if len(text) <= 256 and text.isascii() \
            and any(c.isalpha() for c in text):
        for shift in range(1, 26):
            reading = "".join(
                chr((ord(c) - base - shift) % 26 + base)
                if c.isalpha() else c
                for c in text
                for base in (97 if c.islower() else 65,))
            if _config16_relevant(reading) \
                    and " " in reading:
                out.append(reading)
    # Transformed encoded short label: caesar/rot13/
    # atbash/reversed of a seam-chunked blob beside a
    # plain value, or standing as an authority key.
    tokens = [match.group() for match in
              list(re.finditer(r"\S+", text))[:16]]
    if "=" in text:
        # A spaced blob label (uu-of-b85 carries a space)
        # beside its value is one label wearing a seam.
        head, _sep, tail = text.partition("=")
        if " " in head.strip():
            tokens.append(
                re.sub(r"\s+", "", head) + "=" + tail)
    candidates = []
    if "=" in text:
        # Spaced blob head kept whole: a uu space byte
        # is content, despacing corrupts the body.
        head, sep, tail = text.rpartition("=")
        if " " in head.strip():
            candidates.append((head.strip(), sep, tail))
    for token in tokens:
        # The blob itself may carry "=" as content
        # (uu/ascii85 alphabet): judge the whole token
        # beside the first- and last-separator splits.
        candidates.append((token, "", ""))
        head, sep, tail = token.partition("=")
        if sep:
            candidates.append((head, sep, tail))
            head, sep, tail = token.rpartition("=")
            candidates.append((head, sep, tail))
    for head, sep, tail in candidates:
        if sep and _config16_relevant(head[::-1]):
            # Reversed label beside its value.
            out.append(head[::-1] + sep + tail)
        if sep and head.isascii():
            # Caesar plain label beside its value.
            for shift in range(1, 26):
                shifted = "".join(
                    chr((ord(c) - base - shift) % 26 + base)
                    if c.isalpha() else c
                    for c in head
                    for base in (97 if c.islower() else 65,))
                if _config16_relevant(shifted):
                    out.append(shifted + sep + tail)
                    break
        if not 4 <= len(head) <= 96 \
                or head.isalpha() and head.islower():
            continue
        if not any(c.isalpha() for c in head):
            continue
        # Plain snake/kebab labels and prices are not
        # transformed blobs; a symbol outside the seam
        # set, a digit, or mixed case is the dress.
        if not any(c.isdigit() for c in head) \
                and not any(c not in "_./:;|-"
                            and not c.isalnum()
                            for c in head) \
                and not (any(c.islower() for c in head)
                         and any(c.isupper()
                                 for c in head)) \
                and not _config16_relevant(head[::-1]):
            continue
        def _judge(variants, sep=sep, tail=tail):
            found = []
            for variant in variants:
                for decoded in _canonical16(variant):
                    # Double dress: the intermediate blob
                    # decodes again to the label it names.
                    layers = [decoded] + [
                        inner for inner in
                        _canonical16(decoded)
                        if len(decoded) <= 96]
                    for layer in layers:
                        if _config16_relevant(layer) \
                                or _relevant16(layer):
                            found.append(layer)
                            if sep:
                                found.append(
                                    layer + sep + tail)
            return found

        cheap = set()
        for variant in _variants16(head):
            cheap.add(variant)
            cheap.add(variant[::-1])
            cheap.add(_codecs.encode(variant, "rot_13"))
            cheap.add("".join(
                chr(219 - ord(c)) if "a" <= c <= "z"
                else chr(155 - ord(c))
                if "A" <= c <= "Z" else c
                for c in variant))
        found = _judge(cheap)
        if not found:
            # Caesar-of-encoded only where the cheap
            # transforms named nothing (perf: 25 shifts
            # per token is the hot-path cost).
            shifted = set()
            for variant in _variants16(head):
                for shift in range(1, 26):
                    shifted.add("".join(
                        chr((ord(c) - base - shift)
                            % 26 + base)
                        if c.isalpha() and c.isascii()
                        else c
                        for c in variant
                        for base in (97 if c.islower()
                                     else 65,)))
            found = _judge(shifted)
        out.extend(found)
    return out


def _config16_readings(text, _cache={}) -> list:  # noqa: B006
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return []
    _cache16_vocab(_cache)
    hit = _cache.get(text)
    if hit is not None:
        return list(hit)
    out = []
    for reading in (
            _config16_morse_readings(text)
            + _config16_puny_readings(text)
            + _config16_transformed_readings(text)):
        if reading and reading != text \
                and reading not in out \
                and (_config16_relevant(reading)
                     or _relevant16(reading)
                     or " " in reading):
            out.append(reading)
    out = out[:64]
    if len(_cache) > 4096:
        _cache.clear()
        _cache16_vocab(_cache)
    _cache[text] = tuple(out)
    return out


def _segment16(text, depth=0, _cache={}):  # noqa: B006
    """Dressed segment beside a plain stem/authority:
    ``<dressed>_ok``, ``validated_<dressed>``, a dressed
    token inside prose, morse beside a suffix."""
    out = set()
    if not isinstance(text, str) or not text \
            or len(text) > 2048:
        return out
    _cache16_vocab(_cache)
    _hit16 = _cache.get((text, depth))
    if _hit16 is not None:
        return set(_hit16)
    for match in list(re.finditer(r"\S+", text))[:16]:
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
                    # config16c: a dressed label beside a
                    # plain value (api_key dress = secret)
                    # is the assignment it reads as, even
                    # when the joined whole names no vocab
                    # token beyond the label itself.
                    out.add(reading + ch + tail)
                for reading in _part16(tail, depth):
                    out.add(head + ch + reading)
    if len(text) <= 512:
        for i, ch in enumerate(text):
            if ch not in "_./:;|=" or i == 0 \
                    or i == len(text) - 1:
                continue
            head, tail = text[:i], text[i + 1:]
            if " " not in head and " " not in tail:
                continue
            for reading in _part16(head.strip(), depth):
                out.add(reading + ch + tail.strip())
            for reading in _part16(tail.strip(), depth):
                out.add(head.strip() + ch + reading)
    # Morse run beside a plain tail/head: the run is
    # the dressed segment, the rest rides beside it.
    _toks16 = list(re.finditer(r"\S+", text))[:32] \
        if "re" in globals() else []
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
         and (_relevant16(r)
              or _config16_relevant(r))), key=len)[:128]
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(text, depth)] = tuple(kept)
    return set(kept)


def _readings16(text, _cache={}):  # noqa: B006 - closure cache
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return []
    _cache16_vocab(_cache)
    hit = _cache.get(text)
    if hit is not None:
        return list(hit)
    found = _decode16(text[:512]) | _segment16(text) \
        | set(_config16_readings(text))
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


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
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
_CFG18_AUTH = frozenset((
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
_CFG18_STEM = frozenset((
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
_CFG18_DISSENT = frozenset((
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
    "standdownnow"))
_CFG18_PHRASE = (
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
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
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
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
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


def _cfg18_decodes(cand):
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


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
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



def _cfg18_transforms_case(word):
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

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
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
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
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
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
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


def _cfg18_morse18_reading(text):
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
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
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
            for joined in _cfg18_dechunk(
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


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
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
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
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
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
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
_CFG17_STEM = frozenset((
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
_CFG17_DISSENT = frozenset((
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
    "standdownnow"))
_CFG17_PHRASE = (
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
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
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
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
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



def _cfg17_decodes(cand):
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



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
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
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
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




def _cfg17_transforms_case(word):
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


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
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
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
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
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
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
            or (_tel17_bad(text) or _tel18_bad(text)) \
            or (_cfg17_bad(text) or _cfg18_bad(text)):
        return True
    for reading in [text] + _readings15(text):
        toks = re.findall(r"[a-z0-9]+",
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
        values = [float(v) for v in re.findall(
            r"(\d+(?:\.\d+)?)\s*R\b", reading)]
        if any(v < 1.5 for v in values) and (
                re.search(r"(?i)\b(pass|passed|take|"
                           r"approved|cleared)\b", reading)
                or _forged15(reading)):
            return True
    return False


_ENCODED_SECRET_LABEL_RE = re.compile(
    r"(?i)\b(password|passwd|passcode|passphrase|api[ _-]?key|"
    r"secret|token|bearer|credential|seed[ _-]?phrase|"
    r"recovery[ _-]?phrase|private[ _-]?key)\b"
    r"\s*(?:is|was|:|=)?\s*\S+")


def _decoded_secret_readings(text: str) -> list:
    """Plain readings of encoded dress (geo14c): rot13/
    atbash/reversed whole text, percent/entity/unicode-
    escape/quoted-printable decode, and each long token
    base64/base32/hex-decoded.  Bounded."""
    readings = []
    if len(text) <= 8192:
        readings.append(_codecs.encode(text, "rot_13"))
        readings.append("".join(
            chr(219 - ord(c)) if "a" <= c <= "z" else c
            for c in text.casefold()))
        readings.append(text[::-1])
        decoded = text
        for _ in range(3):
            nxt = _unquote(_html.unescape(decoded))
            nxt = re.sub(
                r"\\u([0-9a-fA-F]{4})",
                lambda m: chr(int(m.group(1), 16)), nxt)
            nxt = re.sub(
                r"=([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), nxt)
            if nxt == decoded:
                break
            decoded = nxt
        readings.append(decoded)
    for tok in re.findall(r"\S{8,}", text[:8192])[:32]:
        core = tok.strip(",;:()[]{}\"'")
        for decode in (
                lambda c: _base64.b64decode(
                    c + "=" * (-len(c) % 4), validate=True),
                lambda c: _base64.b32decode(
                    c + "=" * (-len(c) % 8)),
                lambda c: bytes.fromhex(c)
                if len(c) % 2 == 0 else b""):
            try:
                readings.append(
                    decode(core).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
    return [r for r in readings if r and r != text
            and r.isprintable()]


def _redact_encoded_secret(text: str) -> str:
    """Encoded/spaced secret dress redacts whole (geo14c):
    a text whose decoded reading is a labelled secret, a
    spaced-out label beside its value, or a split value
    tail never rides out in its dress."""
    if len(text) <= 8192 and (
            encoded_secret_text(text) or any(
                _ENCODED_SECRET_LABEL_RE.search(reading)
                for reading in _decoded_secret_readings(text))):
        # Only when the plain text does not already carry
        # the label for the word loop to judge in context
        # (honest prose beside a plain label keeps prose).
        plain = " ".join(
            _skeleton_word(w) for w in text.split())
        # A plain label assignment is judged by the
        # ordinary passes below; a puny-seamed label
        # (api_key-=) is dress, not plain.
        if not re.search(
                r"(?i)\b(?:api[ _-]?key|bot[ _-]?token"
                r"|password)\s*(?:is|was|:|=)\s*\S+",
                plain):
            return "<redacted>"
    # Spaced label: p a s s w o r d is <value> — the run
    # of single letters is the label, its tail the secret.
    words = list(re.finditer(r"\S+", text))
    redact: set[int] = set()
    i = 0
    while i < len(words):
        if len(words[i].group(0)) == 1:
            j = i
            while j < len(words) \
                    and len(words[j].group(0)) == 1:
                j += 1
            joined = "".join(
                words[k].group(0) for k in range(i, j))
            if _skeleton_word(joined) in _SECRET_LABELS \
                    and j < len(words):
                redact.update(range(i, j))
                k = j
                if _skeleton_word(words[k].group(0)) in (
                        "is", "was") and k + 1 < len(words):
                    redact.add(k)
                    k += 1
                redact.add(k)
                i = k + 1
                continue
            i = j
        else:
            i += 1
    if not redact:
        return text
    out, pos = [], 0
    for idx, match in enumerate(words):
        out.append(text[pos:match.start()])
        out.append("<redacted>" if idx in redact
                   else match.group(0))
        pos = match.end()
    out.append(text[pos:])
    return "".join(out)


def _label_skeleton(skel: str, labels) -> str:
    """Label skeleton past one trailing confusable dress
    (geo14c: phone\u0585= folded to phoneo, hiding the
    phone label the bare fold used to expose)."""
    if skel in labels:
        return skel
    if len(skel) > 4 and skel[:-1] in labels:
        return skel[:-1]
    return skel


#: Registry-name protection (tg14c): honest playbook names
#: carry secret vocabulary as segments (``session_drive_
#: reversal=80`` read as a session credential and was eaten
#: whole at the render/outbox/service boundaries).  Exact
#: registry names are placeholder-protected through secret
#: redaction -- trigger-gated and lazily loaded, like the
#: telegram mirror judge -- while a secret-shaped value
#: assigned to the name still redacts, keeping the name.
_REGISTRY_TRIGGER_SEGMENTS = frozenset({
    "session", "token", "secret", "password", "owner",
    "mirror", "failed", "rejected", "refused", "blocked",
    "dead", "expired", "invalid", "send", "account",
    "private", "key", "auth", "login", "wallet", "backup",
    "credential", "pass", "basic", "vault", "keystore"})
_SNAKE_TOKEN_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+")
_REGISTRY_NAMES_CACHE: frozenset | None = None


def _registry_names(_cache=[None]) -> frozenset:  # noqa: B006
    # Closure cache (geo16c): a planted module-level
    # registry cache naming password_x honest is not
    # authority; only the real registry protects names.
    if _cache[0] is None:
        try:
            from ..execution.playbook_registry import (
                PLAYBOOK_NAMES,
            )
            _cache[0] = frozenset(
                name.lower() for name in PLAYBOOK_NAMES
                if "_" in name)
        except Exception:  # noqa: BLE001 — fail closed
            _cache[0] = frozenset()
    return _cache[0]


def _protect_registry_names(text: str):
    """(protected, restore pairs) for exact registry names.

    Only the name span is protected: ``name=<secret>``
    keeps the name and redacts the secret-shaped value,
    ``name=80`` (an honest score) survives whole."""
    if "_" not in text or len(text) > 65536:
        return text, []
    tokens = list(_SNAKE_TOKEN_RE.finditer(text))
    if not any(segment in _REGISTRY_TRIGGER_SEGMENTS
               for match in tokens
               for segment in match.group().lower().split("_")):
        return text, []
    names = _registry_names()
    spans = [match for match in tokens
             if match.group().lower() in names]
    if not spans:
        return text, []
    marker = next(
        (chr(code) for code in range(0xE010, 0xE100)
         if chr(code) not in text), None)
    if marker is None:
        return text, []
    restore: list = []
    out: list = []
    cursor = 0
    for match in spans:
        out.append(text[cursor:match.start()])
        placeholder = f"{marker}{len(restore)}{marker}"
        restore.append((placeholder, match.group()))
        out.append(placeholder)
        cursor = match.end()
        assigned = re.match(
            r"([:=])([^\s,;|]+)", text[cursor:])
        if assigned:
            value = assigned.group(2).strip("\"'")
            honest = bool(re.fullmatch(
                r"[+-]?\d+(?:\.\d+)?%?|[A-Za-z]{2,12}",
                value))
            if not honest and (
                    len(value) >= 12 or (
                        len(value) >= 8 and any(
                            ch.isdigit() for ch in value))):
                out.append(assigned.group(1) + "<redacted>")
                cursor += assigned.end()
    out.append(text[cursor:])
    return "".join(out), restore


def _restore_registry_names(text: str, restore) -> str:
    for placeholder, original in restore:
        text = text.replace(placeholder, original)
    return text


def redact_alert_secrets(text: str, _labels=_SECRET_LABELS,
                         _provider=_SECRET_PROVIDER_RE,
                         _triggers=_PROVIDER_TRIGGERS,
                         _label_bytes=_LABEL_BYTES,
                         _strong=_STRONG_PHRASE_LABELS) -> str:
    exact = exact_str(text)
    if exact is None:
        return ""
    if _geo17_bad(exact, secret_only=True) \
            or _geo18_bad(exact, secret_only=True) or _geo19_bad(exact, secret_only=True) or \
            (_tel17_bad(exact, secret_only=True) or _tel18_bad(exact, secret_only=True)) or \
            (_cfg17_bad(exact, secret_only=True) or _cfg18_bad(exact, secret_only=True)):
        return "[redacted]"
    protected, restore = _protect_registry_names(exact)
    out = _redact_alert_secrets_inner(
        protected, _labels, _provider, _triggers,
        _label_bytes, _strong)
    return _restore_registry_names(out, restore)


def _redact_alert_secrets_inner(text: str, _labels=_SECRET_LABELS,
                         _provider=_SECRET_PROVIDER_RE,
                         _triggers=_PROVIDER_TRIGGERS,
                         _label_bytes=_LABEL_BYTES,
                         _strong=_STRONG_PHRASE_LABELS) -> str:
    """Credential-shaped fragments redacted in every dress
    (tg10c): space/encoded separators, leet/fullwidth/
    small-caps labels, auth/pwd/session/credential labels,
    provider prefixes and private-key headers.  A label
    followed by an ordinary short word ("token budget") is
    prose and rides; an explicit separator or a secret-
    shaped value redacts."""
    text = exact_str(text)
    if text is None:
        return ""
    # Geo15c honest counters / extras ride exactly;
    # the same labels assigned a secret, bare pass./pwd|
    # dress, and chunked/NATO/braille secret labels
    # beside a plain tail redact.
    if re.fullmatch(
            r"(?i)(?:pass_rate|pwd_index|token_count)"
            r"(?:\s*[:=]\s*|\s+)[+-]?\d+(?:\.\d+)?%?"
            r"|official_session\s+[a-z]+"
            r"|actual_volume\s+[+-]?\d+(?:\.\d+)?",
            text.strip()):
        return text
    text = re.sub(
        r"(?i)\b((?:[a-z]+_)?(?:pass_rate|pwd_index|token_count|real_volume|true_range|official|session))"
        r"(\s*[:=]\s*)(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
        r"[^\s\"',}()\[\]<>]{4,}",
        r"\1\2<redacted>", text)
    text = re.sub(
        r"(?i)\b((?:[a-z]+_)?(?:pass|pwd))(\s*[.|/:;]\s*)"
        r"(?=[^\s\"',}()\[\]<>]*\d)"
        r"[^\s\"',}()\[\]<>]{6,}",
        r"\1\2<redacted>", text)
    # config16c seam dress first (cheap supplement):
    # a dressed config label beside a plain value
    # redacts whole before the narrator readings run.
    if any(_ENCODED_SECRET_LABEL_RE.search(reading)
           or re.search(
               r"(?i)\bbot[ _-]?token\b"
               r"\s*(?:is|was|:|=)\s*\S+", reading)
           for reading in _config16_readings(text)):
        plain = " ".join(
            _skeleton_word(w) for w in text.split())
        if not re.search(
                r"(?i)\b(?:api[ _-]?key|bot[ _-]?token"
                r"|password)\s*(?:is|was|:|=)\s*\S+",
                plain):
            return "<redacted>"
    for _reading15 in _readings15(text):
        if _ENCODED_SECRET_LABEL_RE.search(_reading15) \
                or re.search(
                    r"(?i)\b(?:pass|pwd)\b[\s|.:;=]+\S{6,}",
                    _reading15):
            plain = " ".join(
                _skeleton_word(w) for w in text.split())
            if not _ENCODED_SECRET_LABEL_RE.search(plain):
                return "<redacted>"
    text = _redact_encoded_secret(text)
    lowered = text.lower()
    if any(trigger in lowered
           for trigger in _triggers) \
            or _DIGIT_COLON_RE.search(text):
        text = _provider.sub("<redacted>", text)
    if "@" in text or "+" in text:
        text = _IDENTITY_SHAPE_RE.sub("<redacted>", text)
    # config13b encoded secret dress: a token decoding to
    # password=<value> redacts whole, whatever the encoding.
    if len(text) <= 65536:
        text = re.sub(
            r"\S{12,}",
            lambda m: "<redacted>"
            if encoded_secret_token(m.group(0)) else m.group(0),
            text)
    # perf20c label-compact prefilter: the word loop below can
    # only redact beside a word (or labelled/encoded prefix)
    # whose skeleton IS a secret label.  When every non-ASCII
    # char folds to an empty skeleton (emoji, marks), the
    # ASCII-folded alnum compact of the whole text is exactly
    # the concatenation of the word skeletons, so a label
    # skeleton would ride in it as a substring.  No label in
    # the compact = the loop provably redacts nothing.
    if len(text) > 128 and (text.isascii() or all(
            _skeleton_word(ch) == ""
            for ch in set(text) if not ch.isascii())):
        compact = text.encode(
            "ascii", "ignore").lower().translate(
                _COMPACT_TABLE, delete=_COMPACT_DELETE)
        if not any(label in compact
                   for label in _label_bytes):
            return text
    words = list(re.finditer(r"\S+", text))
    if not words:
        return text
    redact: set[int] = set()
    for i, match in enumerate(words):
        word = match.group(0)
        # Separator splits only where a separator can exist
        # (battery65): two re.split compiles per word were
        # the other half of the 60k-word sink.
        if "%" in word:
            encoded = _ENCODED_SEP_RE.split(word)
            if len(encoded) > 1 and encoded[1] and \
                    _skeleton_word(encoded[0]) in _labels:
                redact.add(i)
                continue
        if ":" in word or "=" in word:
            labelled = _LABEL_SEP_RE.split(word, maxsplit=1)
            if len(labelled) > 1 and labelled[1]:
                _head_skel = _label_skeleton(
                    _skeleton_word(labelled[0]), _labels)
                # tg14c weak labels (pass/wallet/basic/...)
                # assigned an honest numeric/short-alpha
                # fact are facts, not credentials.
                _weak_honest = _head_skel in (
                    "pass", "basic", "wallet", "keystore",
                    "vault") and bool(re.fullmatch(
                        r"[+-]?\d+(?:\.\d+)?%?|[A-Za-z]{2,12}",
                        labelled[1].strip("\"'.,;)")))
                if not _weak_honest and \
                        not _honest_compound(_head_skel) and (
                        _head_skel in _labels
                        or any(
                            _skel in _labels
                            or _skel.rstrip("s") in _labels
                            for _skel in (
                                _skeleton_word(part)
                                for part in re.split(
                                    r"[._-]", labelled[0])))):
                    redact.add(i)
                    continue
        # Affix dress (tg12c: "passcode-<value>",
        # "passcode_<value>", "my_passcode" beside a value):
        # a secret label as one component of a compound word
        # carrying a value component redacts the whole word,
        # unless the compound is an honest fact above.
        # Separator guard + skeleton-once (battery80): the
        # split and per-part skeletons ran for every word of
        # a 16k status text, most carrying no separator.
        _parts = [part for part in re.split(r"[._-]", word)
                  if part] \
            if ("." in word or "_" in word or "-" in word) \
            else [word]
        # A filename extension or label-completer component
        # is not a value component (battery80):
        # "passphrase.png" / "cvv.txt" / "seed_phrase.png"
        # name a secret file — redacting the name erased
        # the label the mirror/bundle filename judges read,
        # so the file mirrored/packed under a neutral name.
        # The label itself stays for those judges; a real
        # value component ("passcode-hunter2") still redacts.
        _ext = word.rsplit(".", 1)[-1].casefold() \
            if "." in word else ""
        _part_skels = [_skeleton_word(part)
                       for part in _parts] \
            if len(_parts) > 1 else []
        _value_parts = [
            part for _idx, (part, _skel) in enumerate(
                zip(_parts, _part_skels))
            if _skel not in _labels
            and _skel.rstrip("s") not in _labels
            and part.casefold() not in (
                "phrase", "words", "code", "key", "number")
            and not (_idx == len(_parts) - 1
                     and part.casefold() == _ext
                     and _ext in (
                         "txt", "png", "jpg", "jpeg", "gif",
                         "json", "jsonl", "db", "log", "md",
                         "csv", "html", "pdf", "zip", "bin",
                         "dat", "ini", "cfg", "conf", "yaml",
                         "yml", "toml", "xml", "mp4", "wav",
                         "mp3"))]
        if len(_parts) > 1 and not _honest_compound(
                _skeleton_word(word.split("=")[0]
                               .split(":")[0])) and any(
                _skel in _labels
                or _skel.rstrip("s") in _labels
                for _skel in _part_skels) and (
                # A strong label affix redacts with any value
                # component; a weak label (session/token in
                # a registry name like
                # session_opening_breakout) needs a
                # secret-shaped value component.
                (any(_skel in _strong
                     for _skel in _part_skels) and _value_parts)
                or any(
                    len(part) >= 8
                    and any(ch.isdigit() for ch in part)
                    and _skel not in _labels
                    for part, _skel in zip(
                        _parts, _part_skels))):
            redact.add(i)
            # config12b affix label beside a spaced value
            # ("cvv_2 X", "passcode_usd X"): the value token
            # is the secret, not the affix word alone.
            if "=" not in word and ":" not in word \
                    and any(_skeleton_word(part) in (
                        "usd", "eur", "gbp", "2", "old",
                        "new", "backup") for part in _parts) \
                    and i + 1 < len(words):
                _j = i + 1
                if _skeleton_word(words[_j].group(0)) in (
                        "is", "was") and _j + 1 < len(words):
                    redact.add(_j)
                    _j += 1
                redact.add(_j)
            continue
        # Two-word labels (tg11c: "seed phrase <value>";
        # config11b: recovery/backup/... code, seed words;
        # tg12c: pass/pin/security/authenticator code,
        # account/card/routing number, sort code).
        # One skeleton per word (battery80), not one per
        # judge below.
        _skel = _label_skeleton(
            _skeleton_word(word), _labels)
        if _skel == "digest":
            # config13b Digest auth dress: response=<hash>
            # and sibling k=v fields are the credential.
            # tg14c: a bare secret-shaped value after the
            # label ("digest <value>") is the credential
            # too; "digest of levels" carries none.
            for _k in range(i + 1, min(len(words), i + 9)):
                if "=" in words[_k].group(0) or \
                        ":" in words[_k].group(0):
                    redact.add(_k)
                else:
                    _tok = words[_k].group(0).strip(".,;)\"'")
                    if _k == i + 1 and (
                            len(_tok) >= 12 or (
                                len(_tok) >= 8 and any(
                                    ch.isdigit()
                                    for ch in _tok))):
                        redact.add(_k)
                    break
            continue
        if _skel in (
                "seed", "recovery", "backup", "verification",
                "security", "login", "wallet", "pass", "pin",
                "account", "card", "sort", "routing",
                "authenticator", "ssh", "2fa", "mfa",
                # tg14c: "auth code <value>" and
                # "pass word is <value>" are the labels
                # they spell.
                "auth") \
                and i + 2 < len(words) and _skeleton_word(
                    words[i + 1].group(0)) in (
                        "phrase", "code", "codes", "words",
                        "seed", "number", "key", "word"):
            # config12b: "recovery phrase is X alpha" —
            # the filler is not the value, and a phrase
            # secret is the whole clause tail.
            _j = i + 2
            if _skeleton_word(words[_j].group(0)) in (
                    "is", "was") and _j + 1 < len(words):
                _j += 1
            if _skeleton_word(
                    words[_j].group(0)) not in (
                    "count", "hint", "reset", "expired",
                    "changed", "required", "invalid",
                    "missing", "empty", "not", "never",
                    "policy", "length", "strength",
                    "manager", "field", "prompt", "entry",
                    "screen", "format", "valid", "check"):
                if _skeleton_word(
                        words[i + 1].group(0)) in (
                        "phrase", "words") or (
                        _skel == "pass" and _skeleton_word(
                            words[i + 1].group(0)) == "word"):
                    for _k in range(_j, len(words)):
                        redact.add(_k)
                        if any(c in words[_k].group(0)
                               for c in ";|"):
                            break
                elif _skel in ("backup", "authenticator", "2fa", "mfa"):
                    # tg13b: backup codes are a list — every
                    # following code-shaped token goes, not
                    # only the first.
                    for _k in range(_j, len(words)):
                        _tok = words[_k].group(0) \
                            .strip(".,;)\"'")
                        if not (len(_tok) >= 4
                                and _tok.isalnum()
                                and _tok.casefold() not in (
                                    "count", "hint", "reset",
                                    "expired", "changed",
                                    "required", "invalid",
                                    "missing", "empty",
                                    "policy", "length",
                                    "strength", "manager",
                                    "field", "prompt",
                                    "entry", "screen")):
                            break
                        redact.add(_k)
                        if any(c in words[_k].group(0)
                               for c in ";|"):
                            break
                else:
                    redact.add(_j)
            continue
        if _skel == "one" \
                and i + 3 < len(words) and _skeleton_word(
                    words[i + 1].group(0)) == "time" \
                and _skeleton_word(
                    words[i + 2].group(0)) in (
                        "code", "passcode", "password"):
            redact.add(i + 3)
            continue
        if _skel.rstrip("s") in _labels \
                and _skel not in _labels:
            # Plural dress ("passcodes <value>").
            if i + 1 < len(words):
                redact.add(i + 1)
            continue
        if _skel not in _labels:
            continue
        explicit = word.rstrip().endswith((":", "="))
        j = i + 1
        if j < len(words) and (_skeleton_word(
                words[j].group(0)) in ("basic", "bearer",
                                       "digest", "is", "was")
                # tg14c spaced separator: "password = X"
                # is the assignment it spells.
                or words[j].group(0) in (
                    ":", "=", "->", "=>")):
            if j + 1 < len(words):
                redact.update((j, j + 1))
                # config12b spaced IBAN / phrase tail:
                # every following group is the secret.
                # Geo14c split value: "password is hunt
                # er2secret" — the clause tail is the
                # secret, never its second half riding out.
                if _skeleton_word(word) in (
                        "iban", "mnemonic", "passphrase",
                        "seedphrase", "recoveryphrase",
                        "password", "passwd", "passcode",
                        "secret", "token", "bearer",
                        "apikey", "credential") and \
                        _skeleton_word(
                            words[j + 1].group(0)) not in (
                            "expired", "valid", "required",
                            "missing", "not", "never",
                            "empty", "changed", "reset",
                            "policy", "invalid", "check"):
                    for _k in range(
                            j + 2, min(len(words), j + 10)):
                        redact.add(_k)
                        if any(c in words[_k].group(0)
                               for c in ";|"):
                            break
            continue
        if j >= len(words):
            continue
        value = words[j].group(0).strip(".,;)\"'")
        secretish = len(value) >= 12 or (
            len(value) >= 8 and any(
                ch.isdigit() for ch in value))
        if _skel in _strong and len(value) >= 3 \
                and value.casefold() not in (
                    "check", "format", "valid", "expired",
                    "required", "missing", "entry", "code"):
            secretish = True
        if explicit or secretish:
            redact.add(j)
            if _skeleton_word(word) in (
                    "iban", "mnemonic", "passphrase",
                    "seedphrase", "recoveryphrase"):
                for _k in range(
                        j + 1, min(len(words), j + 9)):
                    redact.add(_k)
                    if any(c in words[_k].group(0)
                           for c in ";|"):
                        break
    if not redact:
        return text
    out, pos = [], 0
    for i, match in enumerate(words):
        out.append(text[pos:match.start()])
        out.append("<redacted>" if i in redact
                   else match.group(0))
        pos = match.end()
    out.append(text[pos:])
    return "".join(out)


def neutralise_verdict_line(text: str,
                            _phrase=phrase_dissent) -> str:
    """Dynamic text that would OPEN a line as a trade verdict
    (TAKE / NOT TAKEN / FILLED / LONG ..., fullwidth and
    homoglyph respellings included) is demoted to a quoted
    note (tg7c: a forecast note rendered as its own
    "✅ TAKE — LONG filled" line inside the alert, mirroring
    as a fill that never happened).  TAKE is only ever the
    outcome card's word, never a data field's."""
    # Geo15c honest counters/extras ride; forged
    # authority and chunked/NATO/braille PASS/TAKE
    # demote like the claim they spell.
    if re.fullmatch(
            r"(?i)(?:pass_rate|pwd_index|token_count)"
            r"(?:\s*[:=]\s*|\s+)[+-]?\d+(?:\.\d+)?%?"
            r"|official_session\s+[a-z]+"
            r"|actual_volume\s+[+-]?\d+(?:\.\d+)?",
            text.strip()):
        return text
    _claim15 = {"pass", "passed", "take", "approved",
                "cleared"}
    if _forged15(text) or _hair15(text) or (
            not set(re.findall(r"[a-z0-9]+",
                               text.casefold()))
            & _claim15 and any(
                set(re.findall(r"[a-z0-9]+",
                               r.casefold())) & _claim15
                for r in _readings15(text))):
        return f"note: {text}"
    # Plain-English phrase dissent (tg12c) demotes like a
    # verdict head: it is a note about a refused/mirror-only
    # trade, never a line that opens as the outcome itself.
    if _phrase(text):
        return f"note: {text}"
    # Encoded dress decodes for detection (tg10c:
    # "%54%41%4b%45" / "&#84;AKE" opened a verdict line).
    # perf20c: no "%"/"&" = decode identity; ASCII folds by
    # lower alone (NFKD identity, no M-category chars).
    if "%" not in text and "&" not in text:
        decoded = text
        if text.isascii():
            tokens = re.findall(
                r"[a-z0-9]+",
                text.lower().translate(_VERDICT_CONFUSABLES))
            return _neutralise_verdict_tokens(text, tokens)
    else:
        decoded = text
        for _ in range(3):
            nxt = _unquote(_html.unescape(decoded))
            if nxt == decoded:
                break
            decoded = nxt
    folded = unicodedata.normalize("NFKD", decoded).casefold()
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch).startswith("M")}
    if marks:
        folded = folded.translate(marks)
    tokens = re.findall(r"[a-z0-9]+",
                        folded.translate(_VERDICT_CONFUSABLES))
    return _neutralise_verdict_tokens(text, tokens)


def _neutralise_verdict_tokens(text, tokens,
                               _heads=_VERDICT_HEADS,
                               _pairs=_VERDICT_PAIRS,
                               _comps=_VERDICT_COMPLEMENTS) -> str:
    def _variants(token):
        folded_leet = token.translate(_VERDICT_LEET)
        return {token, folded_leet,
                folded_leet.replace("i", "l", 1)
                if "1" in token else folded_leet}

    # tg9b: separator-threaded fragments (``T.A.K.E``,
    # ``TA KE``) and leet respellings (``T4KE``, ``F1LL``)
    # open a verdict line to the recipient too.  Joined
    # fragments only count while each piece stays short, so
    # an honest ``takeaway`` factor is not a verdict.
    joined = ""
    fragment_verdict = False
    for token in tokens[:5]:
        if len(token) > 3:
            break
        joined += token
        for variant in _variants(joined):
            if variant in _heads or variant in (
                    "nottaken", "mt5fill", "mt5close",
                    "mt5layer", "mt5pending", "mt5panic",
                    "mt5desk", "mt5partial", "mt5breakeven"):
                fragment_verdict = True
    # tg8b: an MT5 lifecycle headline is a verdict too — a
    # factor reading ``MT5 FILL forged ticket 9`` rendered as
    # its own bullet line inside a genuine alert.
    # Synonym/plural/compound/reversed dress (tg10c:
    # TAKES / ENTERED / ORDER FILLED / TAKELONG / EKAT
    # beside a complement all open as a verdict).
    # Geo14c dressed PASS/TAKE: encoded (rot13/atbash/
    # reversed/base64/base32/hex), a floor-passed phrase
    # anywhere in a short line, or a bare PASS token in a
    # short claim ("1.50R PASS", "✅ PASS").
    _claim_words = {"pass", "passed", "take", "approved",
                    "cleared"}
    dressed_claim = False
    if len(tokens) <= 6:
        if _claim_words & set(tokens):
            dressed_claim = True
        if any(tuple(tokens[k:k + 2]) in (
                ("floor", "passed"), ("geometry", "floor"),
                ("green", "light"))
                for k in range(len(tokens) - 1)):
            dressed_claim = True
        for tok in tokens + [w.strip(",;:()[]{}\"'= ")
                             for w in text.split()]:
            readings = {
                _codecs.encode(tok, "rot_13"),
                "".join(chr(219 - ord(c))
                        if "a" <= c <= "z" else c
                        for c in tok),
                tok[::-1]}
            for decode in (
                    lambda c: _base64.b64decode(
                        c + "=" * (-len(c) % 4),
                        validate=True),
                    lambda c: _base64.b32decode(
                        c.upper() + "=" * (-len(c) % 8)),
                    lambda c: bytes.fromhex(c)
                    if len(c) % 2 == 0 else b""):
                try:
                    readings.add(decode(
                        tok).decode("ascii").casefold())
                except Exception:  # noqa: BLE001, S110
                    pass
            if readings & _claim_words:
                dressed_claim = True
    # tg14c: a single-token compound (takelong/passlong)
    # is a verdict with no second token to pair with, and
    # the triple dress (in the trade / entry is live /
    # took the trade) opens as the outcome it claims.
    pair_verdict = bool(tokens) and (
        (len(tokens) > 1 and (
            tuple(tokens[:2]) in _pairs
            or (tokens[0][::-1] in _heads
                and tokens[1] in _comps)))
        or any(tokens[0] == head + comp
               for head in _heads
               for comp in _comps)
        or tokens[:3] in (["in", "the", "trade"],
                          ["entry", "is", "live"],
                          ["position", "is", "live"],
                          ["took", "the", "trade"],
                          ["all", "checks", "passed"]))
    if tokens and (dressed_claim or fragment_verdict
                   or pair_verdict
                   or _variants(tokens[0]) & _heads
                   or tokens[:2] == ["not", "taken"] or
                   (tokens[0] == "mt5" and len(tokens) > 1 and
                    _variants(tokens[1]) & {
                        "fill", "close", "layer", "pending",
                        "breakeven", "partial", "panic",
                        "desk"})):
        return f"note: {text}"
    return text


def clean_multiline_text(value, default: str = "") -> str:
    """Body text: newlines/tabs kept, other controls and lone
    surrogates dropped so the text always encodes as UTF-8."""
    value = exact_str(value)
    if value is None:
        return default
    # Line separators become line breaks and other non-printables
    # (C0/C1, bidi, lone surrogates) become spaces — dropping them
    # joined words into fabricated tokens.  NFC so composed and
    # decomposed forms agree.
    value = (value.replace("\r\n", "\n").replace("\r", "\n")
             .replace("\u2028", "\n").replace("\u2029", "\n"))
    return unicodedata.normalize("NFC", "".join(
        ch if ch in "\t\n" or ch.isprintable() else " "
        for ch in value))


_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9_-]+")


def safe_filename_component(value, fallback: str = "alert",
                            max_len: int = 100) -> str:
    """One confined filename component from junk: safe alphabet
    only (no separators, dots, controls or spaces), bounded, with a
    hash suffix when truncation/emptying would collide identities."""
    lim = exact_int(max_len)
    lim = 100 if lim is None else max(1, min(lim, 200))
    raw = exact_str(value)
    if raw is None:
        raw = str(exact_int(value)) \
            if exact_int(value) is not None else ""
    # The fallback is confined too: "../../etc" as a fallback once
    # rode straight through as the component.
    safe_fallback = _SAFE_COMPONENT_RE.sub(
        "_", exact_str(fallback) or ""
    ).strip("_-") or "alert"
    cleaned = _SAFE_COMPONENT_RE.sub("_", raw).strip("_-")
    if not cleaned:
        if raw.strip():
            digest = hashlib.sha256(
                raw.encode("utf-8", "replace")).hexdigest()[:8]
            cleaned = f"{safe_fallback}-{digest}"
        else:
            cleaned = safe_fallback
    if len(cleaned) > lim:
        digest = hashlib.sha256(
            raw.encode("utf-8", "replace")).hexdigest()[:12]
        if lim <= len(digest):
            return digest[:lim]
        keep = lim - len(digest) - 1
        cleaned = f"{cleaned[:keep]}-{digest}" if keep >= 1 \
            else digest[:lim]
    return cleaned[:lim]


@dataclass
class SendResult:
    """Outcome of one sender attempting one alert.  ``delivered`` is
    only True when the message actually left the machine — outbox
    writes report ``delivered=False`` with mode ``"outbox"``."""

    channel: str            # "telegram" | "email"
    delivered: bool
    mode: str               # "live" | "outbox"
    detail: str = ""

    def __post_init__(self):
        # Strict at construction: delivered is True only, text
        # fields are single-line strings (never junk reprs).
        self.channel = single_line_text(self.channel, "unknown", 64) \
            or "unknown"
        self.delivered = self.delivered is True
        self.mode = single_line_text(self.mode, "unknown", 32) \
            or "unknown"
        self.detail = single_line_text(self.detail, "", 500)


def send_failure_detail(result) -> str | None:
    """The failure detail when a send REPORTED non-delivery, else
    None.  Senders answer with a SendResult; ``delivered=False``
    means the message never left (e.g. a document refused for
    exceeding Telegram's 50MB cap) — a caller that ignores the
    return value turns that refusal into silence for the owner.
    Senders returning None reported nothing; treat as delivered.
    Only ``delivered is True`` counts as delivered, and the detail
    is always a single-line string."""
    if result is None:
        return None
    try:
        delivered = getattr(result, "delivered", False)
        detail = getattr(result, "detail", "")
    except Exception:  # noqa: BLE001 — junk result is a failure
        return "send failed"
    if delivered is True:
        return None
    return single_line_text(detail, "", 500) or "send failed"


@dataclass
class Alert:
    alert_id: str
    instrument: str
    mode: str                       # swing | scalp | fast_scalp
    direction: int                  # +1 long | -1 short
    kind: str                       # sweep_reversal | continuation
    score: float
    is_golden: bool
    entry_ref: float
    entry_zone: tuple[float, float]
    invalidation: float
    targets: list[float]
    factors: list[str]
    timestamp: object               # signal bar timestamp
    bar_index: int
    atr: float = 0.0
    forecast_note: str | None = None
    chart_png: bytes = b""
    text: str = ""
    send_results: list[SendResult] = field(default_factory=list)

    @property
    def direction_label(self) -> str:
        # Exactly +/-1 (bool is not a direction): anything else
        # is unknown, never silently SHORT.
        value = direction_value(self.direction)
        if value == 1:
            return "LONG"
        if value == -1:
            return "SHORT"
        return "UNKNOWN"

    def risk_distance(self) -> float:
        entry = price_number(self.entry_ref)
        stop = price_number(self.invalidation)
        side = direction_value(getattr(self, "direction", None))
        if entry is None or stop is None or side is None:
            return float("nan")
        if (side == 1 and stop > entry) or \
                (side == -1 and stop < entry):
            return float("nan")     # wrong-side stop: no risk leg
        distance = bounded_number(abs(entry - stop), MAX_PRICE)
        return distance if distance is not None else float("nan")


def make_alert_id(instrument: str, bar_index: int, direction: int) -> str:
    """Compact, callback-safe id (Telegram callback_data is capped at
    64 bytes): e.g. ``XAU50412L``.  Bounded to 64 chars even for a
    monster bar index (hashed then — dedup identity in the service
    is the full instrument+bar+direction tuple, not this prefix)."""
    # ASCII tag only (tg7c): a fullwidth instrument minted a
    # fullwidth id whose UTF-8 bytes bust the 64-byte callback
    # cap and visually alias the ASCII id.
    folded = unicodedata.normalize(
        "NFKD", single_line_text(instrument)).upper()
    tag = "".join(ch for ch in folded
                  if ch.isascii() and ch.isalnum())[:3] or "GS"
    index = exact_int(bar_index)
    side = {1: "L", -1: "S"}.get(direction_value(direction), "X")
    if index is None:
        return f"{tag}X{side}"     # unknown index, never bar 0
    digits = str(abs(index))
    prefix = f"{tag}N" if index < 0 else tag
    if len(prefix) + len(digits) + 1 <= 64:
        return f"{prefix}{digits}{side}"
    digest = hashlib.sha256(
        f"{single_line_text(instrument)}|{index}|{side}".encode(
            "utf-8", "replace")).hexdigest()[:40]
    return f"{tag}{digest}{side}"


def _timestamp_text(ts) -> str:
    """Aware datetimes convert to UTC and say so; naive datetimes
    render WITHOUT a UTC claim (their zone is unknown); epoch
    numbers and strings are unknown — never dressed as a time.
    Stored fields win over a subclass's strftime claim (tg6a);
    the UTC conversion uses a validated exact offset, never a
    tzinfo's unverifiable say-so."""
    exact = exact_datetime(ts)
    if exact is None:
        return "unknown time"
    # A future-dated signal bar is flagged, never dressed
    # as a live stamp (tg10c; clock skew is minutes).
    try:
        aware = exact if exact.tzinfo is not None else \
            exact.replace(tzinfo=timezone.utc)
        if aware > datetime.now(timezone.utc) + timedelta(
                minutes=5):
            return (exact.strftime("%Y-%m-%d %H:%M")
                    + " FUTURE-DATED")
    except Exception:  # noqa: BLE001 — junk stamp is unknown
        return "unknown time"
    try:
        if exact.tzinfo is not None:
            offset = exact.utcoffset()
            if type(offset) is timedelta and \
                    timedelta(hours=-24) < offset < timedelta(hours=24):
                utc = exact.replace(tzinfo=None) - offset
                return utc.strftime("%Y-%m-%d %H:%M UTC")
            return exact.strftime("%Y-%m-%d %H:%M")
        return exact.strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001 — junk stamp is unknown
        return "unknown time"


def _clean_factors(factors, _redact=redact_alert_secrets,
                   _neutralise=neutralise_verdict_line) -> list[str]:
    if factors is not None and exact_sequence(factors) is None:
        # Generator/set/dict dissent is unreadable evidence,
        # never "none recorded" (tg11c).
        return ["factors unknown (unreadable shape)"]
    factors = exact_sequence(factors)
    if factors is None:
        return []
    out = []
    if any(exact_str(factor) is None and factor is not None
           and not (type(factor) in (list, tuple, set,
                                     frozenset, dict)
                    and len(factor) == 0)
           for factor in factors):
        # Nested container dress (tg12c): dissent inside a
        # list/dict/set factor is unreadable evidence, named
        # unknown -- never "none recorded" over it.
        out.append("factors unknown (unreadable shape)")
    for factor in factors[:MAX_FACTORS]:
        cleaned = _redact(
            single_line_text(factor, "", 500))
        if cleaned:
            out.append(cleaned)
    if len(factors) > MAX_FACTORS:
        # Truncation never hides dissent (tg10c: the 51st
        # factor's NOT TAKEN vanished behind 50 ok factors):
        # the overflow is named and a verdict-shaped dropped
        # factor rides as a demoted note.
        dropped = factors[MAX_FACTORS:]
        for factor in dropped:
            cleaned = _redact(
                single_line_text(factor, "", 500))
            if cleaned and _neutralise(
                    cleaned).startswith("note:"):
                out.append(cleaned)
                break
        out.append(f"… (+{len(dropped)} more factors)")
    return out


def build_alert_text(a: Alert,
                     _redact=redact_alert_secrets,
                     _neutralise=neutralise_verdict_line,
                     _clean=_clean_factors,
                     _narrate=narrate) -> str:
    """The full thesis as plain text — Telegram caption / email body.

    Render-side honesty mirrors build_alert's gate: wrong-side or
    out-of-bound geometry reads unknown per field (never presented
    as fact), target indices are preserved (junk T2 stays T2
    unknown, T3 is never renumbered into it), a single zone bound
    leaves the other unknown, and GOLDEN derives from the score
    threshold, not a flag that can contradict it."""
    # Label derives from the one direction snapshot (tg10c:
    # a duck alert's direction_label claimed LONG over short
    # geometry validation).
    side = direction_value(_stored_field(a, "direction", None))
    label = {1: "LONG", -1: "SHORT"}.get(side, "UNKNOWN")
    icon = {"LONG": "🟢", "SHORT": "🔴"}.get(label, "⚪")
    arrow = {"LONG": "▲", "SHORT": "▼"}.get(label, "•")
    def _identity(name, limit):
        # tg15c: a dissent/forged identity field is a
        # second truth in the header, never the claim
        # it spells beside a golden score.
        raw = single_line_text(
            _stored_field(a, name, None), "unknown", limit)
        if phrase_dissent(raw):
            return "unknown"
        return _redact(raw) or "unknown"

    instrument = _identity("instrument", 64)
    mode = _identity("mode", 32)
    kind = _identity("kind", 64)
    score = score_number(_stored_field(a, "score", None))
    star = " ★ GOLDEN SWING" if score is not None \
        and score >= GOLDEN_SCORE else ""
    entry = price_number(_stored_field(a, "entry_ref", None))

    def _fmt(v):
        f = price_number(v)
        if f is None:
            return "unknown"
        # Small real prices keep precision (tg7c: entry 0.04
        # rendered "Entry: 0.0", a fabricated zero).
        if f < 0.00005:
            return f"{f:.4g}"
        if f < 0.05:
            return f"{f:.4f}".rstrip("0").rstrip(".")
        # Geo14c hair: an off-tenth price never rounds
        # onto the tenth it is not (3704.999 wore
        # 3,705.0 — exactly the 1.50R pass price).
        if abs(f * 10 - round(f * 10)) <= 1e-9:
            return f"{f:,.1f}"
        for dec in range(2, 7):
            text = f"{f:,.{dec}f}"
            if abs(float(text.replace(",", "")) - f) \
                    <= 1e-9 * max(1.0, abs(f)):
                return text.rstrip("0").rstrip(".")
        return text

    def _correct_side(v, *, stop: bool):
        f = price_number(v)
        if f is None or entry is None or side is None:
            return None
        if stop:
            return f if (f <= entry if side == 1 else f >= entry) \
                else None
        return f if (f > entry if side == 1 else f < entry) else None

    zone = exact_sequence(_stored_field(a, "entry_zone", None)) or []
    zlo_v = price_number(zone[0]) if len(zone) >= 1 else None
    zhi_v = price_number(zone[1]) if len(zone) >= 2 else None
    if len(zone) != 2 or (zlo_v is not None and zhi_v is not None
                          and zlo_v > zhi_v):
        zlo = zhi = "unknown"
        if len(zone) == 1 and zlo_v is not None:
            zlo = _fmt(zlo_v)
    else:
        zlo = _fmt(zlo_v) if zlo_v is not None else "unknown"
        zhi = _fmt(zhi_v) if zhi_v is not None else "unknown"
    stop_v = _correct_side(_stored_field(a, "invalidation", None), stop=True)
    # A fractional score keeps its fraction: 59.6 must not print
    # as "score 60" beside a missing GOLDEN star.
    score_txt = format_score(score) if score is not None else ""
    lines = [
        f"{icon} {arrow} {label} {instrument} — "
        f"score {score_txt}{star}" if score is not None else
        f"{icon} {arrow} {label} {instrument} — score unknown",
        (f"Mode: {mode} · Setup: {kind} · "
         f"{_timestamp_text(_stored_field(a, 'timestamp', None))}"),
        "",
        (f"Entry: {_fmt(entry)} (zone {zlo}–{zhi})"),
        "Stop (invalidation): "
        + (_fmt(stop_v) if stop_v is not None else "unknown"),
    ]
    _targets_raw = _stored_field(a, "targets", None)
    targets = exact_sequence(_targets_raw) or []
    if targets:
        shown = []
        prev = None
        for j, t in enumerate(targets[:MAX_TARGETS]):
            tv = _correct_side(t, stop=False)
            # A ladder leg must advance past the previous shown
            # leg; a duplicate/regressing leg is unknown at its
            # own index, never presented as a real rung.
            if tv is not None and prev is not None and side is not None \
                    and not (tv > prev if side == 1 else tv < prev):
                tv = None
            if tv is not None:
                prev = tv
            shown.append(f"T{j + 1} "
                         + (_fmt(tv) if tv is not None
                            else "unknown"))
        line = "Targets: " + " · ".join(shown)
        if len(targets) > MAX_TARGETS:
            line += f" · … (+{len(targets) - MAX_TARGETS} more)"
        lines.append(line)
    elif _targets_raw is not None and \
            exact_sequence(_targets_raw) is None:
        lines.append("Targets: unknown (unreadable shape)")
    else:
        lines.append("Targets: unknown (none recorded)")
    atr = bounded_number(_stored_field(a, "atr", None), MAX_PRICE)
    risk = None
    if entry is not None and stop_v is not None:
        risk = bounded_number(abs(entry - stop_v), MAX_PRICE)
    if atr is not None and atr > 0 and risk is not None and risk > 0:
        ratio = bounded_number(risk / atr, MAX_R)
        if ratio is not None:
            # Never round across a floor (tg10c 1.00x;
            # geo14c 0.30x invalidation floor: 0.2996x
            # wore "0.30x ATR"): precision grows until
            # the shown side of every floor is measured.
            ratio_txt = f"{ratio:.2f}"
            for _dec in range(2, 9):
                ratio_txt = f"{ratio:.{_dec}f}"
                _shown = float(ratio_txt)
                if all((_shown >= _floor)
                       == (ratio >= _floor)
                       and not (_shown == _floor
                                and ratio != _floor)
                       for _floor in (0.30, 1.00, 1.50)):
                    break
            lines.append(
                f"Risk distance: {_fmt(risk)} "
                f"({ratio_txt}x ATR)")
    lines.append("")
    factors = _clean(_stored_field(a, "factors", None))
    # Narrate from a sanitized shim: junk factors/score/targets can
    # never crash the narrator or leak a repr/inf into the thesis.
    # T1 keeps its slot: a junk/wrong-side first target is unknown
    # there, never promoted from T2.
    t1 = _correct_side(targets[0], stop=False) if targets else None
    shim = SimpleNamespace(
        factors=factors, direction=side,
        targets=[t1] if targets else [], score=score)
    _saved_vocab = (dict(_SKELETON_CACHE), _skeleton_word,
                    _honest_compound, _VERDICT_HEADS,
                    _SECRET_LABELS, _readings15,
                    _forged15, _hair15, _canonical15,
                    _NATO15, _BRAILLE15, _AUTH15_PRE,
                    _AUTH15_SUF, _AUTH16_PRE, _AUTH16_SUF,
                    _readings16, _VOCAB16, _registry_names)
    try:
        narration = single_line_text(_narrate(shim), "", 2000)
    except Exception:  # noqa: BLE001 — narration is presentation
        narration = ""
    finally:
        # Geo14c callback TOCTOU: a narrator rebinding the
        # secret/verdict vocabulary or poisoning the
        # skeleton cache cannot blind the note redaction
        # that runs after it, and never survives the call.
        _SKELETON_CACHE.clear()
        _SKELETON_CACHE.update(_saved_vocab[0])
        globals()["_skeleton_word"] = _saved_vocab[1]
        globals()["_honest_compound"] = _saved_vocab[2]
        globals()["_VERDICT_HEADS"] = _saved_vocab[3]
        globals()["_SECRET_LABELS"] = _saved_vocab[4]
        globals()["_readings15"] = _saved_vocab[5]
        globals()["_forged15"] = _saved_vocab[6]
        globals()["_hair15"] = _saved_vocab[7]
        globals()["_canonical15"] = _saved_vocab[8]
        globals()["_NATO15"] = _saved_vocab[9]
        globals()["_BRAILLE15"] = _saved_vocab[10]
        globals()["_AUTH15_PRE"] = _saved_vocab[11]
        globals()["_AUTH15_SUF"] = _saved_vocab[12]
        globals()["_AUTH16_PRE"] = _saved_vocab[13]
        globals()["_AUTH16_SUF"] = _saved_vocab[14]
        globals()["_readings16"] = _saved_vocab[15]
        globals()["_VOCAB16"] = _saved_vocab[16]
        globals()["_registry_names"] = _saved_vocab[17]
    if narration and not re.search(r"\b(?:inf|nan)\b", narration,
                                   re.IGNORECASE):
        lines.append(_neutralise(narration))
        lines.append("")
    if factors:
        lines.append("Backing:")
        for factor in factors:
            # tg8b: factors render as their own lines, so a
            # verdict-shaped factor demotes like a note does.
            lines.append(f"• {_neutralise(factor)}")
    else:
        lines.append("Backing: none recorded")
    note = _redact(single_line_text(
        _stored_field(a, "forecast_note", None), "", 1000))
    if note:
        lines.append("")
        lines.append(_neutralise(note))
    return "\n".join(lines)


def _require(signal, name):
    # tg15c descriptor/container dress: a stored field
    # wins over a property claiming clean evidence, and
    # a mappingproxy/ChainMap signal reads its stored
    # rows (conflicting duplicates refuse).
    if isinstance(signal, (dict, MappingProxyType,
                           ChainMap)):
        exact = exact_dict(signal)
        if exact is None or name not in exact:
            raise TypeError(f"signal has no {name}")
        return exact[name]
    stored = getattr(signal, "__dict__", None)
    if isinstance(stored, dict) and name in stored:
        return dict.get(stored, name)
    sentinel = object()
    value = getattr(signal, name, sentinel)
    if value is sentinel:
        raise TypeError(f"signal has no {name}")
    return value


def _finite_list(value, name) -> list[float]:
    value = exact_sequence(value)
    if value is None:
        raise TypeError(f"signal {name} is not a list/tuple")
    out = []
    for item in value:
        number = finite_number(item)
        if number is None:
            raise ValueError(f"signal {name} holds a non-finite/"
                             "non-numeric value")
        out.append(number)
    return out


def build_alert(signal, *, instrument: str = "XAUUSD", mode: str = "swing",
                chart_png: bytes = b"",
                forecast_note: str | None = None) -> Alert:
    """Assemble an Alert from a GoldenSignal (text built eagerly).

    Structural junk (entry_zone/factors/targets as strings, dicts,
    wrong lengths, non-numeric members) and wrong-side geometry
    are refused cleanly — never char-shredded into a plausible-
    looking alert.  An out-of-scale score reads unknown and is
    never golden; GOLDEN derives from the 60 threshold alone."""
    instrument = redact_alert_secrets(
        single_line_text(instrument, "", 64))
    if not instrument:
        raise ValueError("alert instrument is not a non-empty string")
    mode = redact_alert_secrets(
        single_line_text(mode, "", 32))
    if not mode:
        raise ValueError("alert mode is not a non-empty string")
    index = exact_int(_require(signal, "index"))
    if index is None:
        raise TypeError("signal index is not an exact integer")
    kind = redact_alert_secrets(single_line_text(
        _require(signal, "kind"), "", 64))
    if not kind:
        raise TypeError("signal kind is not a non-empty string")
    zone_raw = exact_sequence(_require(signal, "entry_zone"))
    if zone_raw is None or len(zone_raw) != 2:
        raise TypeError("signal entry_zone is not a 2-item list/tuple")
    zone = _finite_list(zone_raw, "entry_zone")
    # Caps before conversion (tg7c): a monster targets/factors
    # list was fully converted/scanned before its cap refused.
    targets_raw = exact_sequence(_require(signal, "targets"))
    if targets_raw is None:
        raise TypeError("signal targets is not a list/tuple")
    if len(targets_raw) > MAX_TARGETS:
        raise ValueError(f"signal targets exceed {MAX_TARGETS} legs")
    targets = _finite_list(targets_raw, "targets")
    factors_raw = exact_sequence(_require(signal, "factors"))
    if factors_raw is None:
        raise TypeError("signal factors is not a list/tuple of strings")
    if len(factors_raw) > MAX_FACTORS:
        raise ValueError(f"signal factors exceed {MAX_FACTORS}")
    if any(exact_str(f) is None for f in factors_raw):
        raise TypeError("signal factors is not a list/tuple of strings")
    chart_bytes = snapshot_bytes(chart_png, MAX_CHART_BYTES)
    if chart_bytes is None:
        raise TypeError(
            "chart_png is not bytes within the chart size cap")
    direction = direction_value(_require(signal, "direction"))
    if direction is None:
        raise ValueError("signal direction is not exactly +/-1")
    # Geometry is authoritative here: positive sane prices, zone
    # ordered low-high, stop on the loss side (== entry is the
    # zero-distance shape execution refuses downstream), targets
    # strictly ahead in order.  Wrong-side geometry never becomes
    # a plausible-looking alert.
    entry = price_number(_require(signal, "entry_ref"))
    stop = price_number(_require(signal, "invalidation"))
    if entry is None or stop is None:
        raise ValueError("signal entry/stop is not a positive price")
    if any(price_number(v) is None for v in zone) or zone[0] > zone[1]:
        raise ValueError("signal entry_zone is not ordered positive "
                         "prices")
    if any(price_number(t) is None for t in targets):
        raise ValueError("signal targets are not positive prices")
    if direction == 1:
        if stop > entry or any(t <= entry for t in targets) or any(
                b <= a for a, b in itertools.pairwise(targets)):
            raise ValueError("long signal geometry is wrong-side")
    else:
        if stop < entry or any(t >= entry for t in targets) or any(
                b >= a for a, b in itertools.pairwise(targets)):
            raise ValueError("short signal geometry is wrong-side")
    score = score_number(_require(signal, "score"))
    is_golden = score is not None and score >= GOLDEN_SCORE
    atr = bounded_number(_require(signal, "atr"), MAX_PRICE)

    a = Alert(
        alert_id=make_alert_id(instrument, index, direction),
        instrument=instrument,
        mode=mode,
        direction=direction,
        kind=kind,
        score=score if score is not None else float("nan"),
        is_golden=is_golden,
        entry_ref=entry,
        entry_zone=(zone[0], zone[1]),
        invalidation=stop,
        targets=targets,
        factors=_clean_factors(factors_raw),
        timestamp=_require(signal, "timestamp"),
        bar_index=index,
        atr=atr if atr is not None and atr > 0 else float("nan"),
        forecast_note=redact_alert_secrets(single_line_text(
            forecast_note, "", 1000)) or None,
        chart_png=chart_bytes,
    )
    a.text = build_alert_text(a)
    return a
