"""Shared round13 dissent shapes for the feed organs.

One home for the shapes every feed seam must judge the
same way (feed13a audit): Armenian/Cherokee/Canadian/IPA/
accented confusables, invisible-tag/bidi/variation-
selector dress, encoded (rot13/base32/base64/hex/quoted-
printable) dissent keys and secret assignments, nested/
container/generator/set dissent dropped beside a healthy
claim, secret tails, and evil tzinfo.  Each organ keeps
its own norm function and vocabulary; this module only
supplies the spellings and the bounded scanners.
"""
from __future__ import annotations

import base64
import codecs
import quopri
import re
import unicodedata
from datetime import datetime, timedelta, timezone

# Confusables past the round12 tables: Armenian, Cherokee,
# Canadian syllabics, IPA, Coptic, Latin-extended and
# small-cap lookalikes respell the same key ("compl<arm-e>te",
# "trade<cherokee-go>able", "<canadian-t>oken", "p<ipa-a>ssword")
# past every feed fold.
CONFUSABLE13 = {
    # Armenian
    "\u0561": "a", "\u0562": "b", "\u0564": "d", "\u0565": "e",
    "\u0567": "e", "\u056b": "i", "\u056d": "x", "\u056f": "k",
    "\u0570": "h", "\u0571": "d", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u0578": "n", "\u057a": "p", "\u057c": "r",
    "\u057d": "u", "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o", "\u0586": "f",
    # Cherokee
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a", "\u13ac": "e",
    "\u13b3": "w", "\u13bb": "h", "\u13be": "o", "\u13c1": "k",
    "\u13cd": "s", "\u13d2": "r", "\u13d3": "t", "\u13d4": "o",
    "\u13da": "s", "\u13de": "l", "\u13df": "c", "\u13e2": "v",
    "\u13f4": "b",
    # Canadian syllabics
    "\u1401": "a", "\u1407": "e", "\u141f": "i", "\u142f": "k",
    "\u146f": "t", "\u1470": "o",
    # IPA / phonetic
    "\u0251": "a", "\u0252": "a", "\u0254": "o", "\u0256": "d",
    "\u0259": "e", "\u025b": "e", "\u025f": "j", "\u0261": "g",
    "\u0262": "g", "\u0263": "y", "\u0266": "h", "\u0269": "i",
    "\u026a": "i", "\u026b": "l", "\u026d": "l", "\u026e": "l",
    "\u026f": "w", "\u0270": "w", "\u0271": "m", "\u0272": "n",
    "\u0274": "n", "\u0275": "o", "\u0278": "f", "\u0279": "r",
    "\u027a": "r", "\u027c": "r", "\u027d": "r", "\u027e": "r",
    "\u0280": "r", "\u0282": "s", "\u0283": "s", "\u0284": "j",
    "\u0287": "t", "\u0288": "t", "\u0289": "u", "\u028a": "u",
    "\u028b": "v", "\u028c": "v", "\u028d": "w", "\u028e": "y",
    "\u028f": "y", "\u0290": "z", "\u0291": "z", "\u0292": "z",
    "\u0293": "z", "\u0295": "r", "\u0296": "c", "\u0297": "c",
    "\u0298": "o", "\u0299": "b", "\u029a": "e", "\u029b": "g",
    "\u029c": "h", "\u029d": "j", "\u029e": "k", "\u029f": "l",
    # Coptic
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e", "\u2c8b": "h",
    "\u2c8d": "i", "\u2c8f": "k", "\u2c91": "m", "\u2c93": "n",
    "\u2c95": "o", "\u2c97": "p", "\u2c99": "r", "\u2c9b": "n",
    "\u2c9d": "u", "\u2ca4": "s", "\u2ca6": "t", "\u2cbb": "w",
    # Latin-extended / accented bases NFKD leaves whole
    "\u00e6": "ae", "\u0153": "oe", "\u00f0": "d", "\u00fe": "p",
    "\u00f8": "o", "\u0111": "d", "\u0142": "l", "\u0127": "h",
    "\u0167": "t", "\u014b": "n", "\u0192": "f", "\u0180": "b",
    "\u0188": "c", "\u0196": "i", "\u019a": "l", "\u01ad": "t",
    "\u01b0": "u", "\u01b1": "u", "\u01b2": "v", "\u01b3": "y",
    "\u01b5": "z", "\u01bd": "t", "\u01bf": "w", "\u0237": "j",
    "\u00df": "s",
    # Cyrillic / Greek past the round12 tables
    "\u0433": "r", "\u0437": "s", "\u043b": "l", "\u043f": "n",
    "\u044d": "e", "\u0454": "e", "\u04bb": "h", "\u04cf": "l",
    "\u04d9": "a", "\u04e9": "o", "\u04af": "y", "\u0493": "r",
    "\u048f": "r", "\u0501": "d", "\u051b": "q", "\u051d": "w",
    "\u0525": "p", "\u03b2": "b", "\u03b3": "y", "\u03b4": "d",
    "\u03b6": "z", "\u03b7": "n", "\u03bb": "l", "\u03bc": "u",
    "\u03c0": "n", "\u03c3": "o", "\u03c2": "c", "\u03c6": "o",
    "\u03c8": "y", "\u03c9": "w", "\u03f2": "c", "\u03f3": "j",
    "\u03f5": "e", "\u03f9": "c", "\u03fa": "m", "\u03fd": "c",
    # Small caps / modifier letters
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d", "\u1d07": "e",
    "\u1d0a": "j", "\u1d0b": "k", "\u1d0c": "l", "\u1d0d": "m",
    "\u1d0f": "o", "\u1d18": "p", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u1d22": "z", "\ua730": "f",
    "\ua731": "s", "\u1d3a": "n", "\u1d3c": "o", "\u1d3e": "p",
    "\u1d3f": "r", "\u1d50": "m", "\u1d58": "u", "\u1d65": "v",
    "\u02b0": "h", "\u02b2": "j", "\u02b3": "r", "\u02b7": "w",
    "\u02b8": "y", "\u02e1": "l", "\u02e2": "s", "\u02e3": "x",
}

CONFUSABLE13.update({
    k.upper(): v for k, v in list(CONFUSABLE13.items())
    if len(k.upper()) == 1 and k.upper() != k})

# Honest telemetry / ledger names that must survive twin
# judging and redaction whole (overreach is a bug too).
HONEST_NORM_EXACT = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets",  # stop_loss: honest extra, but a
    # twin beside sl on a position record (feed10a)
    # margin_*/currency_* telemetry survives as an extra,
    # but margin_usd / currency_usd beside the account
    # margin/currency is still a currency-dress twin
    # (feed12a), so the honest set is exact, not a prefix.
    "marginused", "marginfree", "marginlevel",
    "margininitial", "marginmaintenance",
    "currencypair", "currencycode", "currencystrength",
})
_SESSION_SECRET_NORMS = frozenset({
    "sessionid", "sessiontoken", "sessionkey",
    "sessionsecret", "sessioncookie", "sessionauth",
})


def honest_norm(norm: str) -> bool:
    if norm in HONEST_NORM_EXACT:
        return True
    if norm.startswith("session"):
        return norm not in _SESSION_SECRET_NORMS
    return False


def untag(text: str) -> str:
    """Invisible tag chars (U+E0020-E007E) encode ASCII
    invisibly: b<tag-i>d is bid to a machine."""
    if not any("\U000e0020" <= ch <= "\U000e007f"
               for ch in text):
        return text
    return "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in text)


def strip_invisible(text: str) -> str:
    """Drop tag/bidi/variation-selector/format dress:
    bid<tag-b> and b<bidi>id both read bid."""
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
        and not 0xFE00 <= ord(ch) <= 0xFE0F
        and not 0xE0100 <= ord(ch) <= 0xE01EF)


def fold_key_text(text: str) -> str:
    """One spelling for secret-key text: untag, strip
    invisible dress, accent-fold, confusable-fold."""
    text = strip_invisible(untag(text))
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text
                   if not unicodedata.combining(c))
    return "".join(CONFUSABLE13.get(c, c) for c in text)


def _printable_word(raw: bytes):
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(text) < 2 or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_ -]*", text):
        return None
    return text


def decoded_spellings(plain: str) -> set:
    """Encoded dress of one key: rot13 / base64 / base32 /
    hex / quoted-printable spellings decode to the plain
    key they twin (ovq / Ymlk / MJUWI=== / 626964 / b=69d
    beside bid).  Only canonical encodings of a printable
    word count, so honest names never decode into twins."""
    out = set()
    if not plain or len(plain) > 128:
        return out
    if re.fullmatch(r"[A-Za-z_]+", plain):
        out.add(codecs.encode(plain, "rot_13"))
    compact = plain.strip()
    if re.fullmatch(r"[0-9a-fA-F]+", compact) \
            and len(compact) % 2 == 0 and len(compact) >= 4:
        word = _printable_word(bytes.fromhex(compact))
        if word:
            out.add(word)
    if "=" in plain and re.fullmatch(
            r"(?:[A-Za-z0-9_ -]|=[0-9A-Fa-f]{2})+", plain):
        word = _printable_word(
            quopri.decodestring(plain.encode()))
        if word:
            out.add(word)
    body = compact.rstrip("=")
    if len(body) >= 3 and re.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4),
                validate=True)
        except Exception:  # noqa: BLE001 - not base64
            raw = None
        if raw is not None and base64.b64encode(
                raw).decode().rstrip("=") == body:
            word = _printable_word(raw)
            if word:
                out.add(word)
    if len(body) >= 4 and re.fullmatch(r"[A-Z2-7]+", body):
        try:
            raw = base64.b32decode(
                body + "=" * (-len(body) % 8))
        except Exception:  # noqa: BLE001 - not base32
            raw = None
        if raw is not None and base64.b32encode(
                raw).decode().rstrip("=") == body:
            word = _printable_word(raw)
            if word:
                out.add(word)
    out.discard(plain)
    return out


def key_norm_variants(name, normfn) -> set:
    """Every norm one key can wear: plain, untagged,
    invisible-stripped, and encoded decodings."""
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except UnicodeDecodeError:
            return set()
    if not isinstance(name, str):
        return set()
    plain = str.__str__(name)
    forms = {plain, untag(plain), strip_invisible(plain),
             fold_key_text(plain)}
    variants = set()
    for form in forms:
        variants.add(normfn(form))
        for decoded in decoded_spellings(form):
            variants.add(normfn(decoded))
            variants.add(normfn(fold_key_text(decoded)))
    return {v for v in variants if v}


_PHRASE_DISSENT_RE = re.compile(
    r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
    r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
    r"nasdaq|eurusd|gbpusd|usdjpy)\b"
    r"|\b(?:bar|candle)\s+still\s+forming\b"
    r"|\bstill\s+forming\b"
    r"|(?<!not )\bfeed\s+(?:is\s+)?disconnected\b"
    r"|\bconnection\s+lost\b|\bfeed\s+(?:is\s+)?down\b"
    r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
    r"|\bwrong\s+(?:symbol|instrument)\b"
    r"|\bforeign\s+series\b"
    r"|(?<!not )\bdata\s+is\s+stale\b"
    r"|(?<!not )\bstale\s+data\b"
    r"|\bcomplete\s*=\s*false\b"
    r"|\btradeable\s*=\s*false\b"
    r"|\bhalted\b|\boffline\b)")
_PHRASE_WHOLE = frozenset({
    "disconnected", "offline", "stale", "forming",
    "do not use", "not gold", "connection lost", "halted"})


def phrase_dissent(value) -> bool:
    if not isinstance(value, str):
        return False
    plain = " ".join(
        fold_key_text(str.__str__(value)).split())[:512]
    return plain.casefold() in _PHRASE_WHOLE or bool(
        _PHRASE_DISSENT_RE.search(plain))


_NESTED_WORDS = (
    "bid", "ask", "open", "high", "low", "close", "mid",
    "price", "time", "timestamp", "symbol", "instrument",
    "ticker", "pair", "complete", "forming", "tradeable",
    "tradable", "volume", "spread", "token", "password",
    "secret", "credential", "api_key", "session_id", "pin",
    "otp", "cookie", "authorization", "bearer", "jwt",
    "disconnected", "stale", "halted", "offline", "foreign",
    "balance", "equity", "leverage", "login", "granularity",
    "timeframe",
)
_NESTED_CACHE: dict = {}


def _nested_vocab(normfn) -> frozenset:
    vocab = _NESTED_CACHE.get(id(normfn))
    if vocab is None:
        vocab = frozenset(normfn(w) for w in _NESTED_WORDS)
        _NESTED_CACHE[id(normfn)] = vocab
    return vocab


def nested_dissent(value, normfn, _depth=0) -> bool:
    """Dissent buried in a container extra: {"meta":
    {"complete": false}}, {"notes": {"feed disconnected"}},
    a generator/set/list carrying the second truth beside
    the healthy claim.  Bounded depth/size; an iterator
    extra cannot be inspected without consuming it, so it
    is absent evidence, never an ignorable extra.  Honest
    nested telemetry (session_*/pin_bar/...) stands."""
    if _depth > 4:
        return True
    if isinstance(value, str):
        return phrase_dissent(value)
    if isinstance(value, dict):
        vocab = _nested_vocab(normfn)
        items = list(dict.items(value))[:200]
        if len(dict.items(value)) > 200:
            return True
        for key, item in items:
            variants = key_norm_variants(key, normfn)
            if variants and not any(
                    honest_norm(v) for v in variants) \
                    and variants & vocab:
                return True
            if nested_dissent(item, normfn, _depth + 1):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)):
        if len(value) > 200:
            return True
        return any(nested_dissent(item, normfn, _depth + 1)
                   for item in value)
    return hasattr(value, "__next__") and hasattr(
        value, "__iter__")


_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|passcode|"
    r"secret|credential|api[_-]?key|private[_-]?key|"
    r"session[_-]?id|authorization|bearer|response|"
    r"(?<!fencing[_-])token(?![_-]count\b))"
    r"(?:\s+is\s+|\s*(?:[:=;]|->|\|)\s*)"
    r"(?:\"([^\"]*)\"|'([^']*)'|([^\s,;\"']+))")
_ENCODED_LABEL_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|"
    r"credential|api[_-]?key|private[_-]?key|"
    r"session[_-]?id|authorization|bearer|response|"
    r"(?<!fencing[_-])token(?![_-]count\b))"
    r"\s*(?:\((?:rot13|base32|base64|hex|"
    r"quoted-printable|qp|encoded)\)"
    r"|\[(?:rot13|base32|base64|hex|"
    r"quoted-printable|qp|encoded)\])"
    r"\s*(?:is\s+)?[:=]?\s*\S+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_%-]{12,}")


def _decoded_assignments(token: str) -> bool:
    """A whole token that is an encoded secret assignment:
    base64/base32/hex/quoted-printable/rot13 of
    "password=<v>" is the credential in another alphabet."""
    candidates = []
    try:
        candidates.append(codecs.encode(token, "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    if "=" in token:
        try:
            candidates.append(quopri.decodestring(
                token.encode()).decode("ascii", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    body = token.rstrip("=")
    for decoder, pad in (
            (base64.b64decode, 4), (base64.b32decode, 8)):
        try:
            candidates.append(decoder(
                body + "=" * (-len(body) % pad)).decode(
                    "ascii", "ignore"))
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
    if len(token) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", token):
        try:
            candidates.append(bytes.fromhex(token).decode(
                "ascii", "ignore"))
        except ValueError:
            pass
    return any(_SECRET_ASSIGN_RE.search(c)
               for c in candidates)


def redact_encoded_dress(text: str) -> str:
    """Encoded-label tails, whole encoded assignments and
    secret tails (the second copy after the first was
    redacted) never ride a status line verbatim."""
    text = _ENCODED_LABEL_RE.sub("[redacted]", text)
    for token in set(_TOKEN_RE.findall(text)):
        if _decoded_assignments(token):
            text = text.replace(token, "[redacted]")
    # Secret tail: capture each assigned value and redact
    # every later bare copy of it too.
    values = []
    for match in _SECRET_ASSIGN_RE.finditer(text):
        value = next(g for g in match.groups() if g)
        if len(value) >= 6 and value not in (
                "<redacted>", "[redacted]") \
                and value.casefold() not in (
                    "digest", "basic", "bearer", "token"):
            values.append(value)
    # Bearer/basic scheme values tail the same way.
    for match in re.finditer(
            r"(?i)\b(?:bearer|basic)\s+(\S+)", text):
        if len(match.group(1)) >= 6:
            values.append(match.group(1))
    for value in values:
        text = text.replace(value, "[redacted]")
    return text


def snapshot_tz(value):
    """Plain datetime with a snapshotted, real fixed offset,
    or None.  An evil tzinfo flips/fabricates utcoffset
    after the gate approved, returns +15:00 / sub-minute
    offsets, or raises: the stamp is absent evidence.
    Honest fixed offsets (-12:00..+14:00, whole minutes)
    rebuild exactly."""
    if not isinstance(value, datetime):
        return None
    try:
        tz = datetime.tzinfo.__get__(value)
        fields = (
            datetime.year.__get__(value),
            datetime.month.__get__(value),
            datetime.day.__get__(value),
            datetime.hour.__get__(value),
            datetime.minute.__get__(value),
            datetime.second.__get__(value),
            datetime.microsecond.__get__(value))
        naive = datetime(*fields)
        if tz is None:
            return naive
        if type(tz) is timezone:
            offset = timezone.utcoffset(tz, None)
            offsets = (offset, offset)
        elif type(tz).__module__ == "zoneinfo":
            offsets = (tz.utcoffset(naive), tz.utcoffset(naive))
        else:
            # A custom tzinfo can flip after any number of
            # gate reads (feed13a audit): only the stdlib
            # fixed-offset and zoneinfo clocks are evidence.
            return None
    except Exception:  # noqa: BLE001 - evil tz is absent
        return None
    if offsets[0] is None or offsets[0] != offsets[1]:
        return None
    offset = offsets[0]
    if not isinstance(offset, timedelta):
        return None
    total = offset.total_seconds()
    if total % 60 or not -12 * 3600 <= total <= 14 * 3600:
        return None
    return naive.replace(tzinfo=timezone(offset))
