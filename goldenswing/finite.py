"""Finite clamp seam.

Python's ``max(lo, min(hi, nan))`` returns ``hi`` — a corrupt
reading clamps to MAXIMUM support/score/size. Every score,
strength, conviction and sizing clamp routes through here:
non-finite (or non-numeric) input yields the caller's neutral
default, never an extreme.
"""
from __future__ import annotations

import base64
import binascii
import functools
import math
import re
import sys
from datetime import date, datetime, time
from decimal import Decimal
from fractions import Fraction

_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|"
    r"credential|api[_-]?key|private[_-]?key|session[_-]?id|"
    r"authorization|bearer|token)\s*(?:is\s*)?[:=]\s*\S+")

# Round15 dress (perf15 audit): chunked encodings, NATO /
# braille spellings and bare pass/pwd separators carried a
# secret assignment past the plain regex into journal /
# learning / risk persistence.  Compact local core: finite
# is cold-import and hot-path sensitive, so no feed import;
# heavy decodings run only on bounded encoded-shaped text.
_PASS15_RE = re.compile(
    r"(?i)(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*\S"
    r"|(?<![a-z])(?:pass|pwd)\s+(?:is\s+)?"
    r"(?!(?:rate|index|count)\b)[a-z0-9]*\d[a-z0-9]*\b")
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
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_SECRET_STEMS15 = (
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "apikey", "privatekey",
    "sessionid", "authorization", "bearer", "token",
    "cookie", "jwt")
_SECRET_KEYS15 = frozenset(_SECRET_STEMS15 + (
    "pwd", "pass", "otp", "pin"))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "genuine", "actual", "trusted",
    "definitive", "authentic",
    # Round16 synonyms (perf16): endorsed/approved/
    # accredited/attested/sanctioned/vetted/proven/
    # validated/authorised/legit/officially claim the
    # same forged authority over a stem/sibling.
    "endorsed", "approved", "accredited", "attested",
    "sanctioned", "vetted", "proven", "validated",
    "authorised", "authorized", "legit", "legitimate",
    "officially"))
_FORGED_STEMS15 = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "live", "halted", "complete", "tradeable",
    "tradable", "close", "bid", "ask", "balance",
    "equity", "leverage", "login", "stale", "offline"))
_CHUNK_SEPS15 = " \t\r\n-_./:;|,"


# Round16 dress (perf16): comma/space-seamed chunked
# b85/a85/uu/b64/hex/b32/b32hex (single + double), morse
# pipe/unicode, caesar/atbash/reversed labels and
# transformed head/tail authority twins persisted past
# the round15 core.  Seam-position dechunk for intrinsic
# comma/space alphabets (a85/uu); canonical re-encode
# only, stem-gated, so honest comma prose / telemetry /
# xn--mnchen-3ya stand.  Local compact core (cold import).
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s",
    "-": "t", "..-": "u", "...-": "v", ".--": "w",
    "-..-": "x", "-.--": "y", "--..": "z"}
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_TELEMETRY16 = frozenset((
    "passrate", "pwdindex", "tokencount", "passcount",
    "pwdcount", "tokenindex"))


def _dechunk16(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " "):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        parts = body.split(sep)
        if len(parts) >= 2 and all(parts) and not (
                sep == "," and any(
                    any(c.isspace() for c in part)
                    for part in parts)):
            joined = "".join(parts)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return tuple(out)


def _decode16(piece):
    """Canonical printable decodings of one encoded piece."""
    out = []
    if type(piece) is not str or not 3 <= len(piece) <= 512:
        return out
    cands = [piece] + list(_dechunk16(piece))
    stripped = "".join(c for c in piece.strip()
                       if c not in _CHUNK_SEPS15)
    if stripped and stripped not in cands:
        cands.append(stripped)
    for cand in cands:
        if not 3 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(raw).decode().strip() \
                == cand and word.isprintable() \
                and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 3:
                continue
            try:
                padded = form + "=" * (-len(form) % pad)
                raw = decoder(padded, validate=True) \
                    if decoder is base64.b64decode \
                    else decoder(padded)
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


@functools.lru_cache(maxsize=8192)
def _transforms16(word):
    low = word.casefold()
    out = {low[::-1], low.translate(_ATBASH16)}
    out |= {"".join(chr((ord(c) - 97 + n) % 26 + 97)
                    if "a" <= c <= "z" else c for c in low)
            for n in range(1, 26)}
    return frozenset(out)


def _morse_word16(text):
    norm = text.translate(str.maketrans("−–—·•", "---.."))
    match = re.match(
        r"\s*([.\-]+(?:[\s/|]+[.\-]+)+)\s*(?:[:=]|\bis\b)?",
        norm)
    if not match:
        return ""
    tokens = [t for t in re.split(r"[\s/|]+", match.group(1))
              if t]
    if len(tokens) >= 3 and all(t in _MORSE16 for t in tokens):
        return "".join(_MORSE16[t] for t in tokens)
    return ""


@functools.lru_cache(maxsize=8192)
def _label_readings16(segment):
    """Plain readings of one key segment in round16 dress."""
    seg = segment.strip()
    out = {seg.casefold()}
    wrapped = re.fullmatch(r"(?i)uu\(([^)]+)\)", seg)
    if wrapped:
        out.add(wrapped.group(1).casefold())
    # Encoded dress carries digit/upper/punct; a plain
    # lowercase label pays transforms only (perf16 gate).
    if any(not c.islower() for c in seg):
        for word in _decode16(seg):
            out.add(re.sub(r"[^a-z]", "", word.casefold()))
            for inner in _decode16(word):
                out.add(re.sub(r"[^a-z]", "", inner.casefold()))
    if seg.isalpha() and len(seg) >= 4:
        out |= _transforms16(seg)
    morse = _morse_word16(seg)
    if morse:
        out.add(morse)
    return frozenset(out)


def _decoded_secret15(text: str) -> bool:
    stripped = text.strip()
    if not 8 <= len(stripped) <= 512:
        return False
    # Encoded-shaped only (perf16): honest prose carries
    # lowercase word tokens and no digit/upper/punct
    # dress; chunked encodings are digit/upper/punct
    # chunks.  A lowercase hex blob carries digits.
    if not any(c.isdigit() or c.isupper() for c in stripped):
        return False
    if re.search(r"[a-z]{5,}(?:\s+[a-z]{3,}){2,}", stripped):
        return False
    for word in _decode16(stripped):
        if _SECRET_ASSIGN_RE.search(word) \
                or _PASS15_RE.search(word):
            return True
        # Double dress: the inner blob is itself encoded.
        for inner in _decode16(word):
            if _SECRET_ASSIGN_RE.search(inner) \
                    or _PASS15_RE.search(inner):
                return True
    return False


def secret_dress15(text) -> bool:
    """Secret assignment in plain or round15 dress.
    Honest pass_rate=0.87 / pwd_index=3 telemetry stands:
    the pass/pwd shapes require a separator or a
    digit-bearing value, never a bare metric name."""
    if type(text) is not str:
        return False
    if _SECRET_ASSIGN_RE.search(text) \
            or _PASS15_RE.search(text):
        return True
    if any(c in _BRAILLE15 for c in text):
        letters = "".join(
            _BRAILLE15.get(c, c if c.isascii() and c.isalpha()
                           else " ")
            for c in text).replace(" ", "")
        if any(stem in letters.casefold()
               for stem in _SECRET_STEMS15):
            return True
    tokens = [t.casefold() for t in
              re.split(r"[^A-Za-z]+", text) if t]
    nato = [t for t in tokens if t in _NATO15]
    if len(nato) >= 3:
        joined = "".join(_NATO15[t] for t in nato)
        if "word" in tokens:
            joined += "word"
        if any(stem in joined for stem in _SECRET_STEMS15):
            return True
    morse = _morse_word16(text)
    if morse in _SECRET_STEMS15 or morse in ("pass", "pwd"):
        return True
    label = re.match(r"\s*([A-Za-z]{4,})\s*(?:[:=]|\bis\b)",
                     text)
    if label and _transforms16(label.group(1)) & (
            set(_SECRET_STEMS15) | {"pass", "pwd"}):
        return True
    return _decoded_secret15(text)


def _forged_twin15(key: str, siblings) -> bool:
    """official_/verified_ twin of a sibling field or a
    claim stem: agreeing mints nothing, dissenting is a
    second voice — either way the twin drops, exact field
    stands.  official_volume with no volume sibling is an
    honest extra.  Round16: the authority head or the
    stem tail may itself be encoded/transformed dress
    (uu(official)_connected, official_<chunked demo>,
    caesar/atbash/reversed head)."""
    parts = [p for p in re.split(r"[_ -]+", key.casefold())
             if p]
    if len(parts) >= 2:
        if parts[0] in _AUTHORITY15:
            rest = "_".join(parts[1:])
        elif parts[-1] in _AUTHORITY15:
            rest = "_".join(parts[:-1])
        else:
            rest = None
        if rest is not None and (
                rest in siblings
                or rest in _FORGED_STEMS15
                or rest in _SECRET_KEYS15):
            return True
    # Transformed head/tail: split on the last/first seam
    # only, so an encoded segment keeps its dress intact.
    if "_" in key:
        head, _, tail = key.partition("_")
        if _label_readings16(head) & _AUTHORITY15:
            rest = tail.casefold()
            plain = re.sub(r"[^a-z]", "", rest)
            if rest in siblings or plain in _FORGED_STEMS15 \
                    or plain in _SECRET_KEYS15 \
                    or _label_readings16(tail) & (
                        _FORGED_STEMS15 | _SECRET_KEYS15
                        | set(siblings)):
                return True
        head, _, tail = key.rpartition("_")
        if _label_readings16(tail) & _AUTHORITY15:
            rest = head.casefold()
            if rest in siblings or rest in _FORGED_STEMS15:
                return True
        if head.casefold() in _AUTHORITY15 and (
                _label_readings16(tail) & (
                    _FORGED_STEMS15 | _SECRET_KEYS15
                    | set(siblings))):
            return True
    return False


def _secret_key16(key: str, value) -> bool:
    """Dressed secret key (perf16): authenticated_pass and
    transformed/encoded secret labels redact their value;
    telemetry keys redact only a secret-shaped string
    value (pass_rate=<secret>), numeric telemetry stands."""
    norm = re.sub(r"[^a-z]", "", key.casefold())
    if norm in _TELEMETRY16:
        return type(value) is str and len(value) >= 6 \
            and value.isalnum() \
            and any(c.isdigit() for c in value) \
            and any(c.isalpha() for c in value)
    if norm in _SECRET_KEYS15:
        return True
    parts = [p for p in re.split(r"[^a-z]+", key.casefold())
             if p]
    if parts and parts[-1] in ("pass", "pwd") \
            and len(parts) >= 2:
        return True
    if key.isalpha() and len(key) >= 4 and (
            _transforms16(key)
            & (set(_SECRET_STEMS15) | {"pass", "pwd"})):
        return True
    return bool(_label_readings16(key)
                & (set(_SECRET_STEMS15) | {"pass", "pwd"})) \
        and norm not in _TELEMETRY16


def _is_numpy_scalar(x) -> bool:
    """Exact numpy scalar, never a forged __module__ claim
    (perf24c: class Claim: __module__='numpy' clamped to cap)."""
    np = sys.modules.get("numpy")
    return np is not None and isinstance(x, np.generic)


def _safe_float(x) -> float | None:
    """float(x) if x is an honest finite number, else None.

    Total: a huge int (10**400) raises OverflowError in float()
    and crashed NewsCalendar(cache_ttl_sec=10**400) and
    preprint_action through here (feed3 lane).  A bool is never
    a measurement (the cache-ts doctrine) and bytes never parse;
    a numeric string from config/JSON still does.

    Subclasses read at their STORED value (size6a): float()/str()
    dispatched to lying overrides, so a fraction stored 0.001
    claiming 100 clamped to the sizing cap.  Arbitrary objects
    with a __float__ are absent evidence, never a measurement."""
    if isinstance(x, (bool, bytes)) \
            or type(x).__name__ == "bool_":
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, str):
            v = float(str.__str__(x))
        elif isinstance(x, Decimal):
            v = float(Decimal.__str__(x))
        elif type(x) is Fraction:
            v = x.numerator / x.denominator
        elif _is_numpy_scalar(x):
            item = x.item()
            if type(item) not in (int, float):
                return None
            v = float(item)
        else:
            return None
    except (TypeError, ValueError, OverflowError,
            ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def clamp_finite(x, lo: float, hi: float, default: float) -> float:
    v = _safe_float(x)
    if v is None:
        d = _safe_float(default)
        return d if d is not None else 0.0
    lo_v, hi_v = _safe_float(lo), _safe_float(hi)
    if lo_v is not None and hi_v is not None and lo_v > hi_v:
        # Inverted bounds clamp nothing honestly (size6a):
        # max(lo, min(hi, v)) returned lo — past the cap hi.
        d = _safe_float(default)
        return d if d is not None else 0.0
    if lo_v is None or hi_v is None:
        # A degenerate bound clamps nothing honestly; the value
        # itself is finite, so it stands unclamped rather than
        # raising OverflowError on float(10**400).
        return v
    return max(lo_v, min(hi_v, v))


def finite_or(x, default: float) -> float:
    v = _safe_float(x)
    if v is not None:
        return v
    d = _safe_float(default)
    return d if d is not None else 0.0


def _clean_str(text: str) -> str:
    """A str with no lone surrogates: valid surrogate PAIRS
    combine into their code point, lone surrogates become
    U+FFFD.  A surrogate-carrying journal value otherwise
    round-trips through ensure_ascii JSON and crashes the
    first strict utf-8 encode downstream (console, Telegram,
    report file) — the record must degrade at the seam."""
    # perf17c: surrogates are non-ASCII by definition, so an
    # ASCII string (the journal/chart overwhelming case) is
    # already clean — one C scan instead of a per-char Python
    # genexpr on every key and string value, three times per
    # journal append.  Unbound str.isascii reads the stored
    # characters, never a subclass override.
    if str.isascii(text):
        return text
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return text
    combined = text.encode(
        "utf-16", "surrogatepass").decode("utf-16", "replace")
    return "".join(
        "\ufffd" if 0xD800 <= ord(c) <= 0xDFFF else c
        for c in combined)


def sanitize_finite(obj, _depth: int = 0, _seen: frozenset = frozenset()):
    """Deep-copy ``obj`` into strict-JSON-safe data. Total: never raises.

    Non-finite floats (and numpy scalars, via their ``item()``)
    become ``None`` — absent data, honestly absent, never a bare
    ``NaN``/``Infinity`` token that strict JSON parsers reject
    and lenient ones read back as poison.  Tuples/sets become
    lists; dict keys become str; dates become ISO strings.
    Anything with no honest JSON form (arbitrary objects, bytes,
    cycles, absurd nesting) becomes ``None`` — passing it through
    only moved the crash into ``json.dumps`` at the surface,
    where one exotic value blanked the whole page/response.
    """
    # perf17c exact-type fast paths first (the journal/chart
    # payload shape); subclasses fall through to the original
    # isinstance chain with identical verdicts.
    kind = type(obj)
    if kind is str:
        # Secret assignment dress never persists (perf24c,
        # round15 chunked/NATO/braille/pass-pwd shapes).
        if secret_dress15(obj):
            return "[redacted]"
        return _clean_str(obj)
    if kind is float:
        return obj if math.isfinite(obj) else None
    if kind is int or obj is None or kind is bool:
        return obj
    if isinstance(obj, bool):
        return bool(obj)
    if isinstance(obj, str):
        plain = str.__str__(obj)
        if secret_dress15(plain):
            return "[redacted]"
        return _clean_str(plain)
    if isinstance(obj, int):
        return int.__int__(obj)
    if isinstance(obj, float):
        v = float.__float__(obj)
        return v if math.isfinite(v) else None
    if _depth > 32:
        return None
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying items (perf24c): a dict subclass whose
        # items() hides stored secret/dissent was believed.
        items = list(dict.items(obj))
        siblings = {k.casefold() for k, _v in items
                    if type(k) is str}
        out = {}
        for k, v in items:
            key = _clean_str(
                k if type(k) is str else str.__str__(k)
                if isinstance(k, str) else repr(type(k)))
            if secret_dress15(key):
                key = "[redacted]"
            elif _forged_twin15(key, siblings):
                continue
            out[key] = "[redacted]" if _secret_key16(key, v) \
                else sanitize_finite(v, _depth + 1, seen)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying iteration (perf24c lying __iter__).
        if isinstance(obj, list):
            items = list(list.__iter__(obj))
        elif isinstance(obj, tuple):
            items = list(tuple.__iter__(obj))
        elif isinstance(obj, frozenset):
            items = sorted(frozenset.__iter__(obj), key=repr)
        else:
            items = sorted(set.__iter__(obj), key=repr)
        return [sanitize_finite(v, _depth + 1, seen) for v in items]
    if type(obj) in (datetime, date, time):
        text = obj.isoformat()
        return text if type(text) is str and not \
            _SECRET_ASSIGN_RE.search(text) else None
    if _is_numpy_scalar(obj):
        try:
            return sanitize_finite(obj.item(), _depth + 1, _seen)
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
    # Decimal and friends: a finite float form or absent.
    try:
        value = float(obj)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None
