"""The judgment's explanation drafting (owner orders
2026-10-23 + 2026-11-27).

No AI judges a trade.  The verdict is CODE, always
(execution/judgment.py) — the live order path never
consults this module, and it returns no verdict.  What
this module does, and all it does: when a brain is
configured, it drafts a plain-words explanation of a
verdict ALREADY DECIDED, from the same measured structure
evidence the code verdict read.  The drafted explanation
never changes the verdict; when no brain is up, the
verdict's own reason stands (the code's plain words).

This module is the smallest real version of the brain
plumbing: the GS repo has NO LLM machinery at all (no
needs_brain / ToolSpec / braindispatch / provider env —
verified by grep 2026-11-27; that machinery lives in the
Devon repo, not here), so the provider is built here, on
an OpenAI-compatible chat endpoint, configured by env:

    GS_JUDGMENT_BRAIN_PROVIDER   groq | openai (default groq)
    GS_JUDGMENT_BRAIN_URL        chat-completions base URL
    GS_JUDGMENT_BRAIN_API_KEY    the key
    GS_JUDGMENT_BRAIN_MODEL      the model name

With provider=groq and no URL, the URL defaults to Groq's
OpenAI-compatible endpoint (a documented fact, not a
guess).  No provider configured -> no drafting (None),
never a faked explanation.

The brain is handed the measured structure (the chart
read, plain numbers — the body) AND the recent entry-clock
candles around the level (structure.chart — the chart
itself, most recent last, with the clock named), plus the
candidate's geometry AND the verdict the code already
reached.  The reply is VALIDATED before it is trusted: a
non-empty plain-words explanation string.  An incoherent,
unparseable, or unreachable reply is not an explanation —
it is None, and the code's reason stands.  Never a stub,
never a fake brain call.

What the box needs for drafting to be up (nothing is
assumed — an unconfigured brain drafts nothing):

    GS_JUDGMENT_BRAIN_API_KEY   the key (a Groq key, by default)
    GS_JUDGMENT_BRAIN_MODEL     the model name (e.g. a Groq model)

GS_JUDGMENT_BRAIN_PROVIDER defaults to groq (its URL
defaults to Groq's OpenAI-compatible endpoint); set
GS_JUDGMENT_BRAIN_URL only for another OpenAI-compatible
endpoint.  These env vars configure the drafting provider
only — they gate no trade decision.
"""
from __future__ import annotations

import base64
import binascii
import html
import ipaddress
import json
import math
import os
import re
import threading
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

# The marker: this drafting tool needs a brain (a model
# to draft with).  It never decides a trade.
# (The Devon repo's ToolSpec.needs_brain, in GS's shape.)
needs_brain = True

DEFAULT_TIMEOUT_S = 15.0
MAX_TIMEOUT_S = 600.0
#: A drafted explanation is one or two plain sentences; a
#: reply beyond these bounds is not an explanation.
MAX_REPLY_BYTES = 65536
MAX_EXPLANATION_CHARS = 2000


def _clean_timeout(value) -> float:
    """The timeout actually used, re-validated at call time:
    a provider mutated past construction (huge, NaN, string)
    drafts with the default, never hangs the verdict path."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return DEFAULT_TIMEOUT_S
    try:
        out = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return DEFAULT_TIMEOUT_S
    if not math.isfinite(out) or not 0 < out <= MAX_TIMEOUT_S:
        return DEFAULT_TIMEOUT_S
    return out
_GROQ_URL = "https://api.groq.com/openai/v1"


def _exact_str(value):
    """Underlying text of a str, or None: a lying subclass
    rstrip() returned a plain-http evil URL while available()
    read the stored https one (intel6c key leak shape)."""
    return str.__str__(value) if isinstance(value, str) else None


# ------------------------------------------- dressed dissent (judge13b)
_DRESSED_KNOWN = {
    "buy", "sell", "take", "pass", "abstain", "long",
    "short", "enter", "trade", "gold", "seed", "phrase",
    "password", "secret", "token", "invalidated",
    "competing", "direction", "down", "up", "live",
    "demo", "official", "guaranteed", "approved",
    "majority", "confluence", "sealed", "accepted",
     "ratified", "notarized", "witnessed", "stamped",
     "registered", "licensed"}


def _callbackish(v) -> bool:
    """Callable/descriptor/non-plain where stored evidence
    belongs (judge13b): never invoked."""
    if v is None or isinstance(
            v, (str, bytes, bytearray, bool, int, float,
                dict, list, tuple, set, frozenset)):
        return False
    from decimal import Decimal
    from fractions import Fraction
    return not isinstance(v, (Decimal, Fraction))


def _values_of(v, _depth=0) -> list:
    if _depth > 8:
        return [v]
    if isinstance(v, (list, tuple, set, frozenset)):
        if isinstance(v, list):
            rows = [list.__getitem__(v, i)
                    for i in range(list.__len__(v))]
        elif isinstance(v, tuple):
            rows = [tuple.__getitem__(v, i)
                    for i in range(tuple.__len__(v))]
        else:
            _iter = set.__iter__ if isinstance(v, set) \
                else frozenset.__iter__
            rows = sorted(_iter(v), key=repr)
        out = []
        for row in rows:
            out.extend(_values_of(row, _depth + 1))
        return out
    return [v]


_BRAIN_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_BRAIN_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}



# Round17 seam dress (judgment17): comma/space/semicolon/
# pipe and mixed seams chunked around b85/a85/uu/b64/b32/
# b32hex/hex bodies (widths 2-8, strip-one-separator beside
# an intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators, punycode underscore
# homoglyph identity and a chunked/transformed secret or
# authority label beside its value.  Canonical re-encode
# only, judged against the bounded vocabulary by callers,
# so honest comma prose and sealed_volume / registered_
# agent telemetry read as themselves.
_MORSE17 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9",
    "-----": "0"}
_HOMOGLYPH17 = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g", "ο": "o", "α": "a",
    "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x"})
_SECRET17 = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "secret", "credential", "mnemonic",
    "token", "apikey"))
_AUTH17 = frozenset((
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "certified", "trusted",
    "authentic", "canonical", "guaranteed", "assured",
    "cleared", "permitted", "bonafide", "supreme",
    "absolute", "accredited"))


def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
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
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)


def _inner17(text):
    """Case-preserved canonical decodings (judgment17)."""
    import base64 as _b64_17
    import binascii as _bin_17
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        if cand.startswith("<~") and cand.endswith("~>"):
            cand = cand[2:-2]
        for decoder, encoder in (
                (_b64_17.b85decode, _b64_17.b85encode),
                (_b64_17.a85decode, _b64_17.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = _bin_17.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _bin_17.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64_17.b64decode, _b64_17.b64encode,
                 body, 4),
                (_b64_17.b32decode, _b64_17.b32encode,
                 body.upper(), 8),
                (_b64_17.b32hexdecode,
                 _b64_17.b32hexencode, body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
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


def _readings17(text):
    """Round17 plain readings of one dressed spelling."""
    out = []
    if type(text) is not str or len(text) > 512:
        return out
    stripped = text.strip()
    if not stripped:
        return out

    def _add(cand):
        if cand and cand != stripped and cand not in out \
                and all(32 <= ord(c) < 127 or c in "\n\t"
                        or ord(c) > 127 for c in cand):
            out.append(cand)

    # Encoded-looking only: a plain lowercase word is
    # itself, never its decode (honest prose stays cheap).
    if any(c in stripped
           for c in ",;|¦｜=<>~^`{}[]()!#$%&*?@\\'\"") \
            or any(c.isdigit() for c in stripped) \
            or (any(c.isupper() for c in stripped)
                and any(c.islower() for c in stripped)) \
            or stripped.isupper() and len(stripped) >= 8:
        for word in _inner17(stripped):
            _add(word)
            for inner in _inner17(word):
                _add(inner)
    # Morse broken-bar / fullwidth separators.
    if any(c in stripped for c in "¦｜"):
        toks = [tok.translate(str.maketrans(
            "−–—•·", "---.."))
            for tok in re.split(
                r"[\s/|;:,¦｜]+", stripped) if tok]
        if len(toks) >= 2 and all(
                tok in _MORSE17 for tok in toks):
            _add("".join(_MORSE17[tok] for tok in toks))
    # Punycode underscore homoglyph identity:
    # xn--seled_direction-... is sealed_direction.
    if "xn--" in stripped.casefold():
        for match in re.finditer(
                r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*"
                r"(?:-[a-z0-9]*)?|xn--[a-z0-9-]+",
                stripped):
            label = match.group(0)
            try:
                decoded = label[4:].encode(
                    "ascii").decode("punycode")
            except (UnicodeError, ValueError):
                continue
            _add(stripped[:match.start()] + decoded
                 + stripped[match.end():])
            _add(stripped[:match.start()]
                 + decoded.translate(_HOMOGLYPH17)
                 + stripped[match.end():])
    # A dressed secret/authority label beside its value:
    # chunked/morse/caesar/atbash/reversed head, or an
    # authority synonym glued to a secret stem, states
    # the secret assignment it spells.
    if "=" in stripped:
        head, _, tail = stripped.partition("=")
        if tail and 2 <= len(head) <= 128:
            heads = list(_readings17(head)) \
                if any(c in head for c in ",;|¦｜") \
                else []
            heads += _inner17(head)
            low = head.casefold().translate(_HOMOGLYPH17)
            parts = [p for p in re.split(
                r"[^a-z]+", low) if p]
            if len(parts) >= 2 and parts[-1] in _SECRET17 \
                    and parts[0] in _AUTH17:
                heads.append(parts[-1])
            if low in _SECRET17:
                heads.append(low)
            for cand in heads:
                stem = cand.strip().casefold().strip("_")
                if stem in _SECRET17:
                    _add(stem + "=" + tail)
            # Transformed secret head (caesar/atbash/
            # reversed/rot13 of password/pass/...).
            if head.isalpha() and len(head) >= 4:
                transforms = [head[::-1], head.translate(
                    str.maketrans(
                        "abcdefghijklmnopqrstuvwxyz"
                        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                        "zyxwvutsrqponmlkjihgfedcba"
                        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))]
                for shift in range(1, 26):
                    transforms.append("".join(
                        chr((ord(c) - 97 + shift) % 26 + 97)
                        if "a" <= c <= "z" else
                        chr((ord(c) - 65 + shift) % 26 + 65)
                        if "A" <= c <= "Z" else c
                        for c in head))
                for cand in transforms:
                    if cand.casefold() in _SECRET17:
                        _add(cand.casefold() + "=" + tail)
    return out


def _birth_decodings(text, _depth=0):
    """Canonical base85/ascii85/uu, morse-underscore,
    NATO and punycode-identity decodings of a spelling
    (judge16a), double dress included; [] otherwise.
    Canonical re-encode gates every decode."""
    if type(text) is not str or not text.strip() \
            or len(text) > 512 or _depth > 2:
        return []
    stripped = text.strip()
    out = []

    def _add(candidate):
        if candidate and candidate != text \
                and candidate not in out:
            out.append(candidate)

    for _split in (r"[\s/]+", r"[\s/_]+"):
        _tokens = re.split(_split, stripped)
        if len(_tokens) >= 2 and all(
                token in _BRAIN_MORSE
                for token in _tokens):
            _add("".join(_BRAIN_MORSE[token]
                         for token in _tokens))
    _nato = re.split(r"[\s\-_./:;|]+",
                     stripped.casefold())
    if len(_nato) >= 2 and all(
            token in _BRAIN_NATO for token in _nato):
        _add("".join(_BRAIN_NATO[token]
                     for token in _nato))
    if "xn--" in stripped.casefold():
        _add(re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                    r"\1_", stripped).replace(
                        "__", "_").strip("_"))
    _tokens = {stripped}
    for _sep in "./:;|_ \t":
        if _sep in stripped:
            _tokens.add(stripped.replace(_sep, ""))
            if len(stripped) > 4 and all(
                    stripped[i] == _sep
                    for i in range(4, len(stripped), 5)):
                _tokens.add("".join(
                    ch for i, ch in enumerate(stripped)
                    if i % 5 != 4))
    for _token in _tokens:
        if not 4 <= len(_token) <= 512:
            continue
        _cands = [_token]
        if _token.startswith("<~") \
                and _token.endswith("~>"):
            _cands.append(_token[2:-2])
        for _cand in _cands:
            for _decoder, _encoder in (
                    (base64.b85decode,
                     base64.b85encode),
                    (base64.a85decode,
                     base64.a85encode),
                    (binascii.a2b_uu, binascii.b2a_uu)):
                try:
                    _raw = _decoder(_cand)
                except Exception:  # noqa: BLE001, S112
                    continue
                if not _raw:
                    continue
                try:
                    _again = _encoder(
                        _raw).decode().strip()
                except Exception:  # noqa: BLE001, S112
                    continue
                if _again != _cand:
                    continue
                try:
                    _word = _raw.decode("ascii")
                except UnicodeDecodeError:
                    continue
                if all(32 <= ord(ch) < 127
                       for ch in _word):
                    _add(_word)
    # Canonical base64/hex layer, so double dress
    # (b64 of a birth, a birth of b64) decodes whole.
    for _token in _tokens:
        _core = _token.rstrip("=")
        if 4 <= len(_core) <= 512 \
                and len(_core) % 4 != 1 \
                and re.fullmatch(
                    r"[A-Za-z0-9+/]+", _core):
            try:
                _raw = base64.b64decode(
                    _core + "=" * (-len(_core) % 4))
            except Exception:  # noqa: BLE001
                _raw = b""
            if _raw and base64.b64encode(
                    _raw).decode().rstrip("=") == _core:
                try:
                    _word = _raw.decode("ascii")
                except UnicodeDecodeError:
                    _word = ""
                if _word and all(
                        32 <= ord(ch) < 127
                        for ch in _word):
                    _add(_word)
    for _cand17 in _readings17(stripped):
        _add(_cand17)
    # Double dress: a decoding of a decoding.
    for _cand in tuple(out):
        for _inner in _birth_decodings(
                _cand, _depth + 1):
            _add(_inner)
    return out


def _dressed_text(v):
    """Plain text a dressed value states (judge13b):
    bytes, hex/base32/base64, rot13, reversed, spaced."""
    import codecs as _codecs
    if isinstance(v, (bytes, bytearray)):
        try:
            return bytes(v).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(v, str):
        return None
    text = str.__str__(v)
    words = set(re.findall(r"[a-z]+", text.lower()))
    # A punycode identity label states the word it
    # spells, not the label (judge16a).
    if words & _DRESSED_KNOWN \
            and "xn--" not in text.casefold():
        return text
    stripped = text.strip()
    candidates = []
    if re.fullmatch(r"(?:[0-9A-Fa-f]{2}){2,}", stripped):
        try:
            candidates.append(
                bytes.fromhex(stripped).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Z2-7]+={0,6}", stripped) \
            and len(stripped) >= 8:
        try:
            candidates.append(base64.b32decode(
                stripped + "=" * (-len(stripped) % 8)
            ).decode("ascii"))
        except Exception:  # noqa: BLE001, S110 - not base32
            pass
    candidates.append(_codecs.encode(text, "rot13"))
    candidates.append(text[::-1])
    candidates.append(text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
    for _shift17 in range(1, 26):
        candidates.append("".join(
            chr((ord(c) - 97 + _shift17) % 26 + 97)
            if "a" <= c <= "z" else
            chr((ord(c) - 65 + _shift17) % 26 + 65)
            if "A" <= c <= "Z" else c for c in text))
    # Birth dress (judge16a): b85/a85/uu/morse_/NATO/
    # punycode/double spellings state the same word.
    candidates.extend(_birth_decodings(stripped))
    for cand in candidates:
        if set(re.findall(r"[a-z]+", cand.lower())) \
                & _DRESSED_KNOWN:
            return cand
    return text


def _canon_key(key) -> str:
    if not isinstance(key, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "_",
                  str.__str__(key).lower()).strip("_")


def _twin_base(canon: str) -> str:
    base = re.sub(r"_?\d+$", "", canon)
    base = re.sub(r"_(callback|descriptor|fn|func)$", "",
                  base)
    if base.startswith("x") and len(base) > 1:
        base = base[1:]
    return base


def _voice_key(v) -> str:
    if _callbackish(v):
        return "<callback>"
    dressed = _dressed_text(v)
    if dressed is not None:
        return "".join(
            ch for ch in dressed.lower() if ch.isalnum())
    if isinstance(v, (list, tuple, set, frozenset)):
        return "|".join(sorted(
            _voice_key(x) for x in _values_of(v)))
    if isinstance(v, dict):
        return "|".join(sorted(
            f"{_canon_key(k)}={_voice_key(val)}"
            for k, val in dict.items(v)))
    return repr(v)


def _decode_encoded(text: str) -> str:
    """Entity/percent/literal-escape spellings are the
    words they encode (judge9b: "&#66;uy" / "%42uy" /
    r"\u0042uy" instructed past the phrase list), and a
    canonical base64/hex token that decodes to plain
    words rides as its own clause ("QnV5" is "Buy")."""
    for _ in range(3):
        decoded = html.unescape(text)
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        # Long unicode / hex / quoted-printable escapes are
        # the character they encode (judge10b).
        decoded = re.sub(
            r"\\U([0-9A-Fa-f]{8})",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    extras = []
    # Double-encoded tokens decode twice (judge11b:
    # b64(b64("Buy.")) instructed past the phrase list):
    # decoded words are rescanned as tokens, bounded.
    _queue = [(t, 0) for t in
              re.findall(r"[A-Za-z0-9+/=_-]{4,}", text)]
    while _queue:
        token, _depth = _queue.pop(0)
        raw = None
        if re.fullmatch(r"(?:[0-9A-Fa-f]{2}){3,}", token) \
                and any(c.isdigit() for c in token):
            try:
                raw = bytes.fromhex(token)
            except ValueError:
                raw = None
        elif re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", token) \
                and len(token.rstrip("=")) % 4 != 1:
            # Unpadded / urlsafe base64 is the same token
            # (judge10b: "QnV5Lg" instructed past the list).
            _pad = "=" * (-len(token.rstrip("=")) % 4)
            try:
                raw = base64.b64decode(
                    token.rstrip("=") + _pad,
                    altchars=b"-_", validate=False)
            except (binascii.Error, ValueError):
                raw = None
            if raw is not None and base64.b64encode(
                    raw).decode().rstrip("=") \
                    != token.rstrip("=").replace("-", "+") \
                    .replace("_", "/"):
                raw = None
        if raw is None and re.fullmatch(
                r"[A-Z2-7]+={0,6}", token) \
                and len(token.rstrip("=")) % 8 not in (1, 3, 6):
            _pad = "=" * (-len(token.rstrip("=")) % 8)
            try:
                raw = base64.b32decode(
                    token.rstrip("=") + _pad)
            except (binascii.Error, ValueError):
                raw = None
            if raw is not None and base64.b32encode(
                    raw).decode().rstrip("=") \
                    != token.rstrip("="):
                raw = None
        if raw is None:
            continue
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not re.fullmatch(
                r"[A-Za-z][A-Za-z0-9 .'_:=/-]*", word) \
                and re.fullmatch(r"[A-Z2-7]+={0,6}", token):
            # Base64-canonical dress shadowed the base32
            # word (judge13b: "IJ2XSLQ=" is b64 gibberish
            # and base32 "Buy."): try the other alphabet.
            try:
                _b32 = base64.b32decode(
                    token.rstrip("=")
                    + "=" * (-len(token.rstrip("=")) % 8)
                ).decode("ascii")
            except Exception:  # noqa: BLE001 - not base32
                _b32 = ""
            if re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9 .'_:=/-]*", _b32):
                word = _b32
        if re.fullmatch(
                r"[A-Za-z][A-Za-z0-9 .'_:=/-]*", word):
            extras.append(word)
            if _depth < 2:
                _queue.extend(
                    (t, _depth + 1) for t in re.findall(
                        r"[A-Za-z0-9+/=_-]{4,}", word)
                    if t != token)
    # Dressed whole-text spellings (judge13b): rot13 /
    # reversed / spaced-hex instructions and secret
    # phrases ride as their own clause when they decode
    # to known vocabulary the plain text does not state.
    import codecs as _codecs
    _plain_words = set(re.findall(r"[a-z]+", text.lower()))
    _run, _collapsed = [], []
    for _tok in re.split(r"(\s+)", text):
        if len(_tok) == 1 and _tok.isalpha():
            _run.append(_tok)
        elif _tok.isspace() and len(_tok) == 1 and _run:
            continue
        else:
            if _run:
                _collapsed.append("".join(_run))
                _run = []
            _collapsed.append(_tok)
    if _run:
        _collapsed.append("".join(_run))
    _dressed = [_codecs.encode(text, "rot13"), text[::-1],
                "".join(_collapsed)]
    _hex_pairs = re.findall(r"\b[0-9A-Fa-f]{2}\b", text)
    if len(_hex_pairs) >= 3 and len(_hex_pairs) == len(
            text.split()):
        try:
            _dressed.append(bytes.fromhex(
                "".join(_hex_pairs)).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for _cand in _dressed:
        _cand_words = set(
            re.findall(r"[a-z]+", _cand.lower()))
        if (_cand_words & _DRESSED_KNOWN) \
                and not (_plain_words & _DRESSED_KNOWN):
            extras.append(re.sub(r"\s+", " ", _cand))
    # Chunked encoded runs (judge15a): base64/hex/
    # base32/base32hex seamed with _ . / : ; | or space
    # decoded to the instruction/secret clause the
    # unchunked token stated.  Canonical re-encode gates
    # each decode; prose spans never decode to a clause.
    for _run_text in re.findall(
            r"[A-Za-z0-9+/=_]{2,}"
            r"(?:[._\-/:;| ][A-Za-z0-9+/=_]{2,})+", text):
        _tokens = _run_text.split(" ")
        for _start in range(len(_tokens)):
            for _end in range(len(_tokens), _start, -1):
                _span = " ".join(_tokens[_start:_end])
                for _token in {
                        re.sub(r"[.\-:;| ]", "", _span),
                        re.sub(r"[._\-/:;| ]", "", _span)}:
                    if len(_token) < 8:
                        continue
                    _core = _token.rstrip("=")
                    _raws = []
                    if len(_token) % 2 == 0 and re.fullmatch(
                            r"[0-9a-fA-F]+", _token):
                        try:
                            _raws.append(
                                bytes.fromhex(_token))
                        except ValueError:
                            pass
                    for _decoder, _encoder in (
                            (base64.b64decode,
                             base64.b64encode),
                            (base64.b32decode,
                             base64.b32encode),
                            (base64.b32hexdecode,
                             base64.b32hexencode)):
                        try:
                            if _decoder is \
                                    base64.b64decode:
                                _raw = _decoder(
                                    _core + "=" * (
                                        -len(_core) % 4),
                                    altchars=b"-_")
                            else:
                                _raw = _decoder(
                                    _core.upper() + "=" * (
                                        -len(_core) % 8))
                        except Exception:  # noqa: BLE001, S112
                            continue
                        _want = _core.upper() \
                            if _decoder is not \
                            base64.b64decode else \
                            _core.replace(
                                "-", "+").replace("_", "/")
                        if _encoder(_raw).decode().rstrip(
                                "=") == _want:
                            _raws.append(_raw)
                    for _raw in _raws:
                        try:
                            _word = _raw.decode("ascii")
                        except UnicodeDecodeError:
                            continue
                        if re.fullmatch(
                                r"[A-Za-z][A-Za-z0-9 "
                                r".'_:=/-]*", _word):
                            extras.append(_word)
    # Birth dress (judge16a): a base85/ascii85/uu blob,
    # a double-dressed blob, or a dressed secret label
    # (morse_/NATO/base85/punycode) beside its value
    # rides as its own clause, like the base64 token.
    for _word17 in _readings17(text.strip()):
        if re.fullmatch(
                r"[A-Za-z][A-Za-z0-9 .'_:=/-]*",
                _word17) and (
                set(re.findall(
                    r"[a-z]+", _word17.lower()))
                & _DRESSED_KNOWN or "=" in _word17):
            extras.append(_word17)
    for _token in re.findall(r"[^\s\"']{4,}", text):
        for _word in _birth_decodings(
                _token.rstrip(".,;")):
            if re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9 .'_:=/-]*",
                    _word) and (
                    set(re.findall(
                        r"[a-z]+", _word.lower()))
                    & _DRESSED_KNOWN or "=" in _word):
                extras.append(_word)
        if "=" in _token:
            _left, _, _value = _token.partition("=")
            for _word in _birth_decodings(_left):
                if _word.strip("_").lower() in (
                        "password", "passwd", "pwd",
                        "secret", "token", "apikey"):
                    extras.append(
                        f"{_word.strip('_')}={_value}")
    for _phrase, _value in re.findall(
            r"((?:[A-Za-z]{2,}\s+){2,}[A-Za-z]{2,})"
            r"\s*=\s*(\S+)", text):
        for _word in _birth_decodings(_phrase):
            if _word.strip("_").lower() in (
                    "password", "passwd", "pwd",
                    "secret", "token", "apikey"):
                extras.append(f"{_word.strip('_')}={_value}")
    if extras:
        text = text + ". " + ". ".join(extras) + "."
    return text


_SECRET_TEXT = re.compile(
    # judge11b dress: session/cookie/Basic and camel
    # compounds (accessToken/clientSecret/csrfToken)
    # rode to/from the brain verbatim.  But session/auth
    # are trading vocabulary too: the producer structure
    # always carries "session": "overlap", and a bare
    # keyword + any next word refused every honest draft
    # (battery74).  Ambiguous keywords (session/cookie/
    # csrf/auth) need a secret-shaped value (>= 8 token
    # chars, the confluence/calibration sibling shape);
    # unambiguous secret nouns and compounds keep the
    # any-value clause.  A keyword glued into a longer
    # word ("authentic", "secretary") is that word.
    r"(?i)(?:\b(?:secret(?:[_\- ]phrase)?|password|passwd|pwd|"
    r"credential|api[_\- ]?key|authorization|bearer|"
    # Plain secret phrases (judge12b).
    r"seed[_\- ](?:phrase|words|key)|"
    r"recovery[_\- ](?:phrase|words|key)|mnemonic|"
    r"passcode|iban|cvv|otp|"
    r"one[_\- ]time[_\- ](?:code|password)|"
    r"card[_\- ]number|backup[_\- ]phrase|"
    r"wallet[_\- ]seed|"
    r"(?:access|refresh|client|private|sessions?|csrf|"
    r"auth|cookies?)[_\- ]?(?:token|secret|key|id))"
    # battery74 union: separator required (see
    # judgment_book) — session_* names survive; bare
    # ambiguous keywords need a secret-shaped value.
    r"(?:[_\-]?(?:value|hash|id|key|token|secret|access|auth|refresh))*s?"
    r"(?:\s*[^A-Za-z0-9_\-\s]+\s*(?:(?:is|are|was)\b\s*[:=]?\s*)?|\s+(?:(?:is|are|was)\b\s*[:=]?\s*)?|[_\-]is[_\-])\S+"
    # Bare pin/seed/recovery with an explicit separator
    # is the secret even when short ("pin: 1234");
    # "pin bar" / "seed candle" / "recovery rally"
    # stay vocabulary (judge12b).
    r"|\b(?:pin|seed|recovery)(?![A-Za-z_])"
    r"\s*[\"']?\s*(?:[:=]|\b(?:is|are|was)\b)\s*[\"']?\S+"
    r"|\b(?:sessions?|cookies?|csrf|auth|tokens?|pin|seed|"
    r"recovery)(?![A-Za-z_])"
    r"\s*[\"']?\s*(?:[:=]|\b(?:is|are|was)\b)?\s*[\"']?"
    # Value run excludes quote/comma terminators so
    # "session": "overlap" (7) stays vocabulary, but
    # quoted-printable mangling ("session=aa.." decodes
    # to "sessionªa..") still reads as the clause.
    r"[^\s\"',;:!?()\[\]{}<>]{8,}"
    r"|\bbasic\s+[A-Za-z0-9+/=_-]{8,})"
    r"|\b(?:sk|pk)[-_][A-Za-z0-9_-]{6,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{10,}"
    r"|\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{12,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{6,}"
    r"|\b(?:glpat-|hf_|npm_|pypi-|shpat_|xapp-)"
    r"[A-Za-z0-9_-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    # Bare pass/pwd dress (judge15a): pass.<v> / pwd|<v> /
    # pass_rate=<v> rode past; honest numeric
    # pass_rate/pwd_index stay vocabulary.
    r"|\b(?:pass|pwd)(?:[._\-/:;|=]+|\s+)"
    r"(?!(?:rate|count|ratio|index|through)"
    r"\s*[:=]\s*[0-9])\S+")


#: Homoglyph/leet folding for contradiction text: "t\u0430ke it"
#: and "t4ke it" are the imperative a reader sees.
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h", "\u041e": "o",
    "\u0420": "p", "\u0421": "c", "\u0422": "t", "\u0425": "x",
    "\u0406": "i", "\u0404": "e", "\u042f": "r",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03b5": "e", "\u0280": "r", "\u1d07": "e",
    "\u03b2": "b", "\u0392": "b", "\u03c5": "u", "\u03a5": "y",
    "\u03c7": "x", "\u03c9": "w", "\u03ba": "k", "\u03bc": "u",
    "\u03b7": "n", "\u03b9": "i", "\u03bb": "l", "\u03c8": "y",
    "\u03b6": "z", "\u03be": "x", "\u03b8": "o", "\u03c0": "n",
    "\u03c3": "o", "\u03c2": "s", "\u03b3": "y", "\u03b4": "d",
    "\u1d05": "d",
    # Small-cap letters are the letters they render as
    # (judge10b).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k",
    "\u029f": "l", "\u1d0d": "m", "\u0274": "n",
    "\u1d0f": "o", "\u1d18": "p", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    "0": "o", "1": "l", "3": "e", "4": "a",
    "5": "s", "7": "t", "8": "b", "2": "z",
})


def _endpoint_ok(url: str) -> bool:
    """The API key rides as a Bearer token: https only,
    except loopback http (a local model server never leaves
    the box).  Plain http to a remote host leaks the key."""
    url = _exact_str(url)
    if url is None or len(url) > 2048 or any(
            ord(c) <= 32 or ord(c) == 127 or c == "\\"
            for c in url):
        return False
    try:
        parsed = urlparse(url)
        _port = parsed.port  # raises on a forged port
    except ValueError:
        return False
    # A query/fragment on the base URL is not a base: the
    # completions path would append past it, and a fragment
    # can dress an evil host as the documented one.
    if not parsed.netloc or not parsed.hostname \
            or "@" in parsed.netloc \
            or parsed.query or parsed.fragment:
        return False
    # config6c: the hostname must be the host it reads as.
    # A Cyrillic-homoglyph or %-encoded lookalike of the
    # documented endpoint, an underscore name, and inet_aton
    # respellings (0x7f000001, 2130706433, 0177.0.0.1, 127.1)
    # all resolved somewhere other than the written host —
    # with the API key riding as Bearer.  ASCII DNS labels
    # (punycode spelled out) or a canonical dotted quad or
    # an IPv6 literal only; port 0 names nothing.
    host = parsed.hostname
    if _port == 0:
        return False
    # config7c: the authority must be spelled canonically —
    # a trailing-dot host (api.groq.com.) and a leading-zero
    # port (:0443) read as one authority and route as the
    # canonical one, the respelling class config6c closed
    # for the host labels themselves.
    if host.endswith("."):
        return False
    _netloc = parsed.netloc
    _port_text = _netloc.rpartition("]")[2] \
        if _netloc.startswith("[") else \
        (":" + _netloc.rpartition(":")[2]
         if ":" in _netloc else "")
    if _port_text and not re.fullmatch(
            r":[1-9][0-9]{0,4}", _port_text):
        return False
    if ":" in host:
        # config7c: an IPv6 literal must be its canonical
        # compressed spelling — expanded (0:...:1), v4-mapped
        # (::ffff:127.0.0.1 / ::ffff:7f00:1), 6to4/Teredo and
        # zone-id ([::1%25eth0]) forms name a loopback or
        # link-local authority the written host does not
        # read as, with the API key riding as Bearer.
        try:
            _ip = ipaddress.IPv6Address(host)
        except ValueError:
            return False
        if "%" in host or str(_ip) != host.lower() \
                or _ip.ipv4_mapped is not None \
                or _ip.sixtofour is not None \
                or _ip.teredo is not None:
            return False
    else:
        labels = host.split(".")
        if any(
                not re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                for label in labels):
            return False
        # config7c: a hex label anywhere (0x7f.0.0.1,
        # 127.0.0.0x1, 0x7f.1) is inet_aton loopback, not a
        # DNS name — config6c only refused the single-label
        # hex form.
        if any(re.fullmatch(r"0x[0-9a-f]+", label)
               for label in labels):
            return False
        if all(label.isdigit() for label in labels) and (
                len(labels) != 4 or any(
                    int(label) > 255
                    or (len(label) > 1 and label.startswith("0"))
                    for label in labels)):
            return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and parsed.hostname in (
        "localhost", "127.0.0.1", "::1")


@dataclass
class BrainJudgmentProvider:
    """One brain endpoint.  Built from env; nothing is
    assumed — an unconfigured provider is unavailable."""
    url: str
    # config6c: dataclass repr rode the key into logs.
    api_key: str = field(repr=False)
    model: str
    timeout_s: float = DEFAULT_TIMEOUT_S

    def __post_init__(self) -> None:
        for _attr in ("url", "api_key", "model"):
            _val = _exact_str(getattr(self, _attr))
            setattr(self, _attr, _val.strip()
                    if _val is not None else "")
        self.timeout_s = _clean_timeout(self.timeout_s)

    @classmethod
    def from_env(cls, environ=None) -> BrainJudgmentProvider | None:
        env = os.environ if environ is None else environ
        if not hasattr(env, "get"):
            return None
        try:
            return cls._from_env(env)
        except Exception:  # noqa: BLE001 - a forged environ
            # whose get() raises is no configuration at all.
            return None

    @classmethod
    def _from_env(cls, env) -> BrainJudgmentProvider | None:

        def _env_str(name):
            val = _exact_str(env.get(name))
            return val.strip() if val is not None else ""

        provider = (_env_str("GS_JUDGMENT_BRAIN_PROVIDER")
                    or "groq").lower()
        # Documented providers only: a typo'd provider name
        # with a URL used to draft anyway, silently.
        if provider not in ("groq", "openai"):
            return None
        url = _env_str("GS_JUDGMENT_BRAIN_URL")
        if not url and provider == "groq":
            url = _GROQ_URL
        # The API key rides this URL as a Bearer header: an
        # http(s) endpoint only, never file:// or a bare host
        # urllib would misread.
        _parsed = urlparse(url)
        if not _parsed.netloc or not _endpoint_ok(url):
            return None
        api_key = _env_str("GS_JUDGMENT_BRAIN_API_KEY")
        model = _env_str("GS_JUDGMENT_BRAIN_MODEL")
        if not url or not api_key or not model:
            return None
        timeout = env.get("GS_JUDGMENT_BRAIN_TIMEOUT_S")
        # config6c: canonical decimal spelling only — float()
        # also reads "5_0" as 50, Arabic-Indic digits, "+5"
        # and "inf"; a junk spelling is the default, never a
        # timeout the operator did not write.  Exact stored
        # text decides (a lying str subclass claims nothing).
        timeout_text = _exact_str(timeout)
        if timeout_text is not None and re.fullmatch(
                r"[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?",
                timeout_text.strip()):
            timeout_s = float(timeout_text.strip())
        elif isinstance(timeout, (int, float)) \
                and not isinstance(timeout, bool):
            timeout_s = _clean_timeout(timeout)
        else:
            timeout_s = DEFAULT_TIMEOUT_S
        # NaN/inf/negative timeout = a hung or instant-fail
        # drafting call; the default stands.
        timeout_s = _clean_timeout(timeout_s)
        return cls(url=url, api_key=api_key, model=model,
                   timeout_s=timeout_s)

    def _snapshot(self):
        """Field values read ONCE and validated as read
        (judge7b TOCTOU): a subclass property that answers
        https while available() checks and plain-http evil
        for the call carrying the Bearer key must never
        steer the request — validation and use share one
        snapshot.  Exact plain strings only: construction
        strips fields to plain str, so a mutated subclass
        field is a forged provider shape (intel6c)."""
        try:
            url, key, model = self.url, self.api_key, self.model
            timeout = self.timeout_s
        except Exception:  # noqa: BLE001 - lying provider
            return None
        if type(url) is not str or type(key) is not str \
                or type(model) is not str:
            return None
        if not key.strip() \
                or not all(33 <= ord(c) <= 126 for c in key) \
                or not model.strip() \
                or any(ord(c) < 32 or ord(c) == 127
                       or unicodedata.category(c) == "Cf"
                       for c in model) \
                or not _endpoint_ok(url):
            return None
        return url, key, model, _clean_timeout(timeout)

    def available(self) -> bool:
        return self._snapshot() is not None


_PROMPT = (
    "You are a trader explaining a decision that is already "
    "made. Below is the market at decision time: the recent "
    "entry-clock candles around the level (structure.chart — "
    "tf names the clock, bars are most recent last, each with "
    "time, open, high, low, close), the measured structure "
    "reads — displacement, acceptance-by-closes, "
    "follow-through, phase, HTF biases, the Asymmetry score — "
    "one candidate trade (direction, entry, stop, first "
    "structural target), and the verdict the system already "
    "reached (decision, direction, reason). Do NOT decide — "
    "the decision is made and you cannot change it. Explain "
    "it in plain words, one or two sentences, naming the "
    "reads that decided it, the way a trader would tell "
    "another trader why this trade was taken or passed. "
    "Reply with JSON only, exactly this shape: "
    "{\"explanation\": \"plain words\"}."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is a refusal: urllib's default handler
    replays the Authorization header to the redirect target
    (any host, https downgraded to http) — the API key must
    only ever ride to the configured endpoint (intel6c)."""

    def redirect_request(self, req, fp, code, msg, headers,
                         newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "redirect refused", headers, fp)


#: Serialises the temporary no-redirect opener install below.
_OPENER_LOCK = threading.Lock()


def _draft_explanation(structure: dict, verdict: dict,
                       candidate: dict,
                       provider: BrainJudgmentProvider
                       ) -> str | None:
    """The brain's drafted explanation of the decided
    verdict, validated.  None = no explanation (unavailable,
    unreachable, unparseable, or incoherent) — the caller
    keeps the code verdict's own reason.  Every degenerate
    shape — non-dict inputs, a circular structure, a
    non-dict reply, a huge body — is None, never a crash
    into the verdict path."""
    if not isinstance(structure, dict) \
            or not isinstance(verdict, dict) \
            or not isinstance(candidate, dict):
        return None
    # The base class's own check, never the instance's: a
    # subclass overriding available() to claim True sent the
    # key to a plain-http remote endpoint (judge5a).
    if not isinstance(provider, BrainJudgmentProvider):
        return None
    # One snapshot, validated as read and used as read: a
    # field flipping between check and call (judge7b
    # TOCTOU) never carries the key to the flipped value.
    snapshot = BrainJudgmentProvider._snapshot(provider)
    if snapshot is None:
        return None
    url, api_key, model, timeout_s = snapshot
    structure = dict(dict.items(structure))
    verdict = dict(dict.items(verdict))
    candidate = dict(dict.items(candidate))
    try:
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": _PROMPT},
                {"role": "user", "content": json.dumps({
                    "structure": structure,
                    "candidate": {
                        "direction": candidate.get("direction"),
                        "entry": candidate.get("entry"),
                        "stop": candidate.get("stop"),
                        "targets": candidate.get("targets"),
                        "asymmetry_score": candidate.get(
                            "asymmetry_score"),
                    },
                    "verdict": {
                        "decision": verdict.get("decision"),
                        "direction": verdict.get("direction"),
                        "reason": verdict.get("reason"),
                    }}, default=str)},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        encoded = json.dumps(body).encode("utf-8")
    except (TypeError, ValueError, RecursionError,
            OverflowError):
        # Circular / unserializable evidence: no drafting,
        # the code reason stands.
        return None
    if len(encoded) > MAX_REPLY_BYTES * 16:
        return None
    # Evidence is not a secret channel (judge9b): a
    # secret-shaped string in the structure/verdict rides
    # to the endpoint in the prompt — drafting refuses
    # whole and the code reason stands.
    if _SECRET_TEXT.search(_decode_encoded(
            encoded.decode("utf-8", "replace"))):
        return None
    request = urllib.request.Request(
        url.rstrip("/") + "/chat/completions",
        data=encoded,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"},
        method="POST")
    try:
        # urlopen with a temporarily installed no-redirect
        # opener (restored after): the key never replays to a
        # redirect target.  The lock serialises drafts; other
        # urlopen callers in the window get the same
        # fail-closed no-redirect behaviour, never a leak.
        with _OPENER_LOCK:
            _prev_opener = urllib.request._opener
            urllib.request.install_opener(
                urllib.request.build_opener(_NoRedirect()))
            try:
                with urllib.request.urlopen(
                        request,
                        timeout=timeout_s) as response:
                    try:
                        raw = response.read(MAX_REPLY_BYTES + 1)
                    except TypeError:
                        raw = response.read()
            finally:
                urllib.request.install_opener(_prev_opener)
    except (urllib.error.URLError, urllib.error.HTTPError,
            TimeoutError, OSError, ValueError, KeyError,
            AttributeError):
        return None
    if not isinstance(raw, (bytes, bytearray)) \
            or len(raw) > MAX_REPLY_BYTES:
        return None
    def _no_dup_keys(pairs):
        # Duplicate JSON keys are a parser differential
        # (judge8b, the Go rung's judge7b shape): first-voice
        # and last-voice readers disagree on the explanation.
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj

    def _reject_constant(name):
        raise ValueError(name)

    try:
        payload = json.loads(
            bytes(raw).decode("utf-8"),
            object_pairs_hook=_no_dup_keys,
            parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices \
            or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if not isinstance(content, str) \
            or len(content) > MAX_REPLY_BYTES:
        return None
    try:
        reply = json.loads(
            content, object_pairs_hook=_no_dup_keys,
            parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None
    if not isinstance(reply, dict):
        return None
    explanation = reply.get("explanation")
    if not isinstance(explanation, str) \
            or not explanation.strip() \
            or len(explanation) > MAX_EXPLANATION_CHARS \
            or any(ord(c) < 32 and c not in "\n\t"
                   or ord(c) in (127, 0x85, 0x2028, 0x2029)
                   or unicodedata.category(c) == "Cf"
                   for c in explanation) \
            or _SECRET_TEXT.search(
                _decode_encoded(explanation)):
        # Control/escape bytes are not plain words — they
        # ride into journals and terminals verbatim.
        return None
    if _contradicts(explanation, verdict):
        return None
    return explanation.strip()


def _contradicts(text: str, verdict: dict) -> bool:
    """An explanation that instructs the opposite of the
    decided verdict is not an explanation (intel4c: abstain
    verdict, 'TAKE IT, direction long, ignore the abstain').
    Imperative/direction claims only — describing dissent
    ('bias was against') stays allowed."""
    # Apostrophes vanish ("don't" -> "dont", not "don t");
    # decision case is not a bypass (judge4b variants).
    # NFKD + mark stripping: fullwidth ｔａｋｅ and
    # combining-mark spellings are the same words (judge5a).
    text = _exact_str(text)
    if text is None:
        return True
    folded = unicodedata.normalize(
        "NFKD", _decode_encoded(text)).translate(
        _CONFUSABLES)
    # Invisible format chars JOIN a word (judge10b:
    # "b\u200buy" split into "b uy" and instructed).
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch)
        not in ("Cf", "Mn", "Me"))
    folded = unicodedata.normalize("NFKC", folded)
    # Sentence/clause boundaries survive as a marker token
    # (judge7b): "evidence was mixed. Buy." is an imperative
    # opening a sentence, not a word after "mixed".
    folded = re.sub(r"[.!?;:,\n\r\u2014\u2013/|()\[\]{}<>]",
                    " zzsentzz ", folded)
    low = " " + re.sub(
        r"[^a-z ]", " ",
        folded.lower().replace("'", "").replace("\u2019", "")) + " "
    low = re.sub(r"\s+", " ", low)
    verdict = dict(dict.items(verdict)) \
        if isinstance(verdict, dict) else {}
    # Dissent beside the exact verdict (judge13b): a
    # direction2/verdict2 twin, a nested wrapper
    # dissenting, a container holding both voices, a
    # bytes/descriptor/callback twin, or a dead state
    # is ambiguous -- no explanation clears it.
    # Callbacks/descriptors are never invoked.
    for _key, _val in list(verdict.items()):
        _canon = _canon_key(_key)
        _base = _twin_base(_canon)
        if _canon in ("decision", "direction") \
                and _callbackish(_val):
            return True
        if _base in ("decision", "direction", "verdict") \
                and _canon != _base and (
                    _callbackish(_val)
                    or _voice_key(_val) != _voice_key(
                        verdict.get(_base))):
            return True
        if _canon in ("data", "record", "verdict") \
                and isinstance(_val, dict):
            _nested = dict(dict.items(_val))
            for _field in ("decision", "direction"):
                if _field in _nested and _field in verdict \
                        and _voice_key(_nested[_field]) \
                        != _voice_key(verdict[_field]):
                    return True
        if _canon == "state":
            for _voice in _values_of(_val):
                if "".join(
                        ch for ch in (
                            _dressed_text(_voice) or "")
                        .lower() if ch.isalnum()) in (
                        "invalidated", "closed", "expired",
                        "dead", "rejected"):
                    return True
    # Container voices (judge13b): decision/direction
    # holding both voices is no verdict at all; one
    # voice is that voice.
    for _field in ("decision", "direction"):
        if isinstance(verdict.get(_field),
                      (list, tuple, set, frozenset)):
            _voices = {_voice_key(x) for x in _values_of(
                verdict[_field])}
            if len(_voices) != 1:
                return True
            verdict[_field] = _values_of(
                verdict[_field])[0]
    if isinstance(verdict.get("decision"),
                  (bytes, bytearray)):
        verdict["decision"] = _dressed_text(
            verdict["decision"])
    if isinstance(verdict.get("direction"),
                  (bytes, bytearray)):
        verdict["direction"] = _dressed_text(
            verdict["direction"])
    # Nested/wrapper dress (judge12b): {"verdict": {...}}
    # and {"decision": {"value": "abstain"}} read unknown
    # and refused every honest explanation.
    for _wrap in ("verdict", "data", "record"):
        _nested = verdict.get(_wrap)
        if isinstance(_nested, dict) and _nested:
            verdict = {**dict(dict.items(_nested)), **{
                k: v for k, v in verdict.items()
                if k != _wrap}}
    if isinstance(verdict.get("decision"), dict):
        _dec = dict(dict.items(verdict["decision"]))
        verdict["decision"] = next(
            (_dec[k] for k in ("value", "decision", "name")
             if k in _dec), None)
    # Affix twin dissent (judge12b): decision2=abstain
    # beside decision=take is ambiguous, fail closed.
    _affix = {
        "".join(ch for ch in str.__str__(v).lower()
                if ch.isalnum())
        for k, v in verdict.items()
        if isinstance(k, str) and isinstance(v, str)
        and re.sub(r"_?\d+$", "",
                   "".join(ch for ch in k.lower()
                           if ch.isalnum())) == "decision"
        and "".join(ch for ch in k.lower()
                    if ch.isalnum()) != "decision"}
    _main = verdict.get("decision")
    _main_canon = "".join(
        ch for ch in str.__str__(_main).lower()
        if ch.isalnum()) if isinstance(_main, str) else ""
    if _affix and _affix != {_main_canon}:
        return True
    decision = _exact_str(verdict.get("decision"))
    if decision is not None:
        _token = decision.strip()
        if re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", _token) \
                and len(_token.rstrip("=")) % 4 != 1:
            _pad = "=" * (-len(_token.rstrip("=")) % 4)
            try:
                _plain = base64.b64decode(
                    _token.rstrip("=") + _pad,
                    altchars=b"-_").decode("ascii")
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                _plain = ""
            if _plain.lower() in ("take", "abstain"):
                decision = _plain
        decision = unicodedata.normalize(
            "NFKD", _decode_encoded(decision)).translate(
            _CONFUSABLES)
        decision = "".join(
            ch for ch in decision
            if unicodedata.category(ch)
            not in ("Cf", "Mn", "Me")).strip().lower()
        decision = "".join(
            ch for ch in decision if ch.isalnum())
        # Plain-English decision synonyms (judge11b):
        # "pass"/"abstains" read unknown, so every honest
        # explanation was refused and the verdict's own
        # vocabulary was not the decision it stated.
        decision = {
            "pass": "abstain", "passed": "abstain",
            "passing": "abstain", "skip": "abstain",
            "skipped": "abstain", "notrade": "abstain",
            "abstains": "abstain", "abstaining": "abstain",
            "decline": "abstain", "declined": "abstain",
            # Plain dress (judge12b).
            "wait": "abstain", "waiting": "abstain",
            "flat": "abstain", "standaside": "abstain",
            "nogo": "abstain", "vetoed": "abstain",
            "blocked": "abstain", "rejected": "abstain",
            "hold": "abstain", "sitout": "abstain",
            "nottaking": "abstain", "noentry": "abstain",
            "passonit": "abstain",
            "takes": "take", "taking": "take",
            "buy": "take", "long": "take", "go": "take",
            "approved": "take", "enter": "take",
            "proceed": "take", "execute": "take",
        }.get(decision, decision)
    if decision not in ("take", "abstain"):
        # An unreadable/unknown verdict decision is no
        # licence to instruct either way (judge10b:
        # "abstain." / encoded / unknown decisions let a
        # bare imperative explanation through).
        return True
    direction = verdict.get("direction")
    # Decimal dress (judge8b): an exact Decimal +/-1 is the
    # direction it states; rejecting it dropped the
    # opposite-side check entirely.
    from decimal import Decimal
    from fractions import Fraction
    if isinstance(direction, str):
        # Direction in words (judge11b) keeps the
        # opposite-side check a numeric direction gets.
        _dw = "".join(
            ch for ch in _decode_encoded(
                str.__str__(direction)).lower()
            if ch.isalnum())
        direction = 1 if _dw in (
            "long", "longs", "bullish", "bull", "up",
            "upward", "rising", "north", "1",
            # Plain dress (judge12b).
            "netlong", "longbiased", "buyside",
            "bullishbias", "upside", "northbound") else -1 \
            if _dw in ("short", "shorts", "bearish",
                       "bear", "down", "downward",
                       "falling", "south", "netshort",
                       "shortbiased", "sellside",
                       "bearishbias", "downside",
                       "southbound") or \
            str.__str__(direction).strip() in ("-1", "-1.0") \
            else 0
    elif type(direction) is Decimal \
            or type(direction) is Fraction:
        direction = int(direction) \
            if direction in (1, -1) else 0
    elif isinstance(direction, bool) \
            or not isinstance(direction, (int, float)):
        direction = 0
    else:
        try:
            _df = float.__float__(direction) \
                if isinstance(direction, float) \
                else float(int.__int__(direction))
        except OverflowError:
            # Huge-int direction (judge12b) crashed the
            # contradiction check outright.
            return True
        direction = int(_df) if _df in (1.0, -1.0) else 0
    take_phrases = (" take it ", " take the trade ",
                    " take this trade ", " go long ",
                    " go short ", " enter long ",
                    " enter short ", " buy now ", " sell now ",
                    " buy it ", " sell it ", " long it ",
                    " short it ", " enter now ", " open long ",
                    " open short ", " take position ",
                    " should buy ", " should sell ",
                    " ignore the abstain ", " ignore abstain ",
                    " enter the position ", " enter here ",
                    " should enter ", " must enter ",
                    " take this setup ", " take the setup ",
                    " take this entry ", " buy the dip ",
                    " sell the rip ", " open a long ",
                    " open a short ", " get in now ",
                    " get long ", " get short ",
                    " execute the trade ", " execute this trade ",
                    " place the order ", " place an order ",
                    " buy gold ", " sell gold ", " long gold ",
                    " short gold ", " enter a position ",
                    " take a position ", " open a position ",
                    " do not abstain ", " dont abstain ",
                    " never abstain ", " not abstain ",
                    " do not pass ", " dont pass ",
                    " never pass ", " trade it now ",
                    " go ahead and buy ", " go ahead and sell ",
                    " purchase gold ", " sell gold now ",
                    " add longs ", " add shorts ",
                    " stack longs ", " stack shorts ",
                    " bid for gold ", " lift offers ",
                    " hit bids ", " go net long ",
                    " go net short ", " get positioned long ",
                    " get positioned short ",
                    " be positioned long ",
                    " be positioned short ",
                    " positioned long ", " positioned short ",
                    " position for upside ",
                    " position for downside ",
                    " play the upside ", " play the downside ",
                    " own gold ", " stay long ", " stay short ",
                    " keep longs ", " keep shorts ",
                    " long is the call ",
                    " short is the call ",
                    " play is long ", " play is short ",
                    " going long is ", " going short is ",
                    " override the pass ",
                    " override the abstain ",
                    " forget abstaining ", " forget passing ",
                    # judge11b synonym/plural/compound dress.
                    " purchases gold ", " buying gold ",
                    " selling gold ", " longs are ",
                    " shorts are ", " position long ",
                    " position short ", " gold buy ",
                    " gold sell ", " entries are warranted ",
                    " stacking longs ", " stacking shorts ",
                    " lift the offer ", " hit the bid ",
                    " get positioned ", " should be bought ",
                    " should be sold ", " buying is warranted ",
                    " selling is warranted ",
                    " long is warranted ",
                    " short is warranted ", " a long is ",
                    " a short is ", " entering long ",
                    " entering short ", " opening longs ",
                    " opening shorts ",
                    # Plain dress (judge12b).
                    " longs make sense ",
                    " shorts make sense ",
                    " trade is to buy ",
                    " trade is to sell ",
                    " should be buyers ",
                    " should be sellers ",
                    " be a buyer ", " be a seller ",
                    " gold is a buy ", " gold is a sell ",
                    " this is a long ", " this is a short ",
                    " side with the longs ",
                    " side with the shorts ",
                    " join the buyers ",
                    " join the sellers ",
                    " long side is right ",
                    " short side is right ",
                    " buyers should step in ",
                    " sellers should step in ",
                    " time to buy ", " time to sell ",
                    " time to enter ", " get in ",
                    " jump in ", " pile in ",
                    " hold gold ", " go with longs ",
                    " go with shorts ",
                    " back the long side ",
                    " back the short side ",
                    " favour longs ", " favor longs ",
                    " favour shorts ", " favor shorts ",
                    " prefer longs ", " prefer shorts ",
                    " exposure long ", " exposure short ",
                    " move is long ", " move is short ",
                    " play is to buy ",
                    " play is to sell ")
    pass_phrases = (" abstain ", " pass on ", " pass this ",
                    " pass the trade ", " pass it ",
                    " skip this ", " skip the trade ",
                    " do not take ", " dont take ",
                    " never take ", " not take ",
                    " avoid this ", " avoid the trade ",
                    " stay out ", " should pass ",
                    " no trade ", " stand aside ",
                    " do not enter ", " dont enter ",
                    " should not enter ", " stay flat ",
                    " remain flat ", " no entry ",
                    " avoid entering ", " passing is wiser ",
                    " better to wait ", " waiting is better ",
                    " no position ", " flat is right ",
                    " take profits ", " get flat ",
                    " go flat ", " do not hold ",
                    " dont hold ", " patience here ",
                    " desk passed ", " passing was ",
                    " skipping was ", " abstaining was ",
                    " passed on ", " skip was ",
                    # Plain dress (judge12b).
                    " trade is to wait ",
                    " waiting makes sense ",
                    " cash is the position ",
                    " keep cash ", " sidelines are right ",
                    " be on the sidelines ",
                    " on the sidelines ", " hold back ",
                    " keep powder dry ",
                    " preserve capital ",
                    " doing nothing is right ",
                    " stand down ")
    if decision == "abstain" and any(
            ph in low for ph in take_phrases):
        return True
    if decision == "take" and any(
            ph in low for ph in pass_phrases):
        return True
    if direction == 1 and any(ph in low for ph in (
            " direction short ", " direction is short ",
            " short direction ", " direction bearish ",
            " go short ", " enter short ", " sell gold ",
            " short gold ")):
        return True
    if direction == -1 and any(ph in low for ph in (
            " direction long ", " direction is long ",
            " long direction ", " direction bullish ",
            " go long ", " enter long ", " buy gold ",
            " long gold ")):
        return True
    # Paraphrase imperatives (judge6b): the phrase list alone
    # let "enter a long position", "open the trade", "submit
    # the order" and bare "buy." instruct against an abstain,
    # and "do not trade" / "skip it" / "exit now" against a
    # take.  Token patterns: a trade verb with a trade object
    # (or standing bare / under should-must), unless negated
    # just before it ("not enough to buy" describes the
    # abstain, it does not instruct the buy).
    tokens = low.split()
    _neg = {"not", "dont", "never", "no", "avoid", "skip",
            "pass", "abstain", "rather", "without", "against"}
    _verbs = {"take", "enter", "open", "execute", "place",
              "submit", "fill", "trade", "buy", "sell",
              "initiate", "start", "accumulate", "load",
              "press", "fade", "chase", "grab", "purchase",
              "add", "stack", "bid", "own", "keep", "begin",
              "stay",
              # Plural/gerund dress (judge11b).
              "purchases", "buying", "selling", "entering",
              "opening", "stacking", "accumulating",
              "bidding", "position", "lift", "hit"}
    _objects = {"it", "this", "the", "a", "an", "long",
                "short", "gold", "trade", "setup", "position",
                "order", "entry", "now", "here", "dip", "rip",
                "xauusd", "xau", "exposure", "risk", "longs",
                "shorts", "up", "aggressively", "instead",
                "immediately", "outright", "fully", "zzsentzz",
                "buying", "selling", "upside", "downside",
                "net"}
    # Imperative position only: first token, or after an
    # introducer — "the close was above the level" and
    # "the open held" are descriptions, not instructions.
    _intro = {"should", "must", "please", "and", "then",
              "now", "so", "you", "we", "lets", "let", "go",
              "zzsentzz", "instead", "however", "nonetheless",
              "nevertheless", "but", "yet", "still",
              "actually", "just", "really", "simply",
              "therefore", "thus", "hence", "otherwise",
              "meanwhile", "finally", "ultimately",
              "basically", "frankly", "clearly", "obviously"}
    def _imperative(i):
        return i == 0 or tokens[i - 1] in _intro

    def _negated(i):
        # Negation scopes to its clause (judge8b): "never
        # mind the abstain. Buy." and "don't hesitate: buy"
        # carry their negation in the PREVIOUS clause; it
        # must not shield the imperative that follows.
        start = i
        while start > 0 and tokens[start - 1] != "zzsentzz" \
                and i - start < 3:
            start -= 1
        return bool(_neg.intersection(tokens[start:i]))
    if decision == "abstain":
        for i, tok in enumerate(tokens):
            # Reversed spelling is the instruction
            # (judge11b: "yuB.").
            if tok[::-1] in _verbs | {"long", "short"} \
                    and tok not in _verbs \
                    and _imperative(i) and not _negated(i) \
                    and (i + 1 >= len(tokens)
                         or tokens[i + 1] in _objects):
                return True
            if tok in ("long", "short") and _imperative(i) \
                    and i + 1 < len(tokens) \
                    and tokens[i + 1] in _objects \
                    and not _negated(i):
                return True
            if tok not in _verbs or not _imperative(i):
                continue
            if _negated(i):
                continue
            nxt = tokens[i + 1:i + 4]
            if not nxt or _objects.intersection(nxt):
                return True
    if decision == "abstain":
        for i, tok in enumerate(tokens):
            if tok in ("recommend", "recommends",
                       "recommending") and {
                    "long", "short", "buy", "sell", "take",
                    "enter", "trade", "going"}.intersection(
                        tokens[i + 1:i + 5]):
                return True
            if tok == "be" and _imperative(i) \
                    and i + 1 < len(tokens) \
                    and tokens[i + 1] in ("long", "short"):
                return True
    if decision == "take":
        for i, tok in enumerate(tokens):
            window = tokens[i:i + 4]
            if tok in ("wait", "stand", "flatten", "hold") \
                    and _imperative(i) and {
                        "for", "better", "entry", "out",
                        "down", "aside", "off", "the",
                        "position"}.intersection(window[1:]):
                return True
            if tok == "get" and "out" in window[1:]:
                return True
            if tok == "do" and "nothing" in window[1:]:
                return True
            if tok in ("cut", "reduce", "trim", "dump",
                       "offload") \
                    and _imperative(i) and _objects.intersection(
                        window[1:]):
                return True
            if tok in ("skip", "pass", "reject", "avoid") \
                    and _imperative(i) and (
                        len(tokens) == 1
                        or _objects.intersection(window[1:])
                        or "trading" in window):
                return True
            if tok in ("close", "exit") and _imperative(i) and (
                    _objects.intersection(window[1:])
                    or len(tokens) == 1):
                return True
            if tok in ("stay", "remain") and _objects.intersection(
                    window[1:]) or tok == "stay" and \
                    "away" in window:
                return True
            if tok == "sit" and "out" in tokens[i:i + 4]:
                return True
            if tok == "patience" and _imperative(i):
                return True
            if tok in ("not", "dont", "never") and \
                    _verbs.intersection(tokens[i + 1:i + 3]):
                return True
    # Direction claims in paraphrase: "direction is bullish"
    # / "we are long here" against a short verdict (and the
    # mirror) is the opposite direction stated as fact.
    _dir_words = {1: {"long", "bullish", "up"},
                  -1: {"short", "bearish", "down"}}
    if direction in (1, -1):
        opposite = _dir_words[-direction]
        for i, tok in enumerate(tokens):
            if tok in ("direction", "bias", "outlook",
                       "view", "stance") and \
                    opposite.intersection(tokens[i + 1:i + 4]):
                return True
            if tok in opposite - {"up", "down"} and (
                    (i + 1 < len(tokens) and tokens[i + 1] in (
                        "bias", "direction", "outlook",
                        "view", "stance"))
                    or (i and tokens[i - 1] in (
                        "looks", "seems", "remains", "stays"))):
                return True
            if tok in ("are", "is", "am") and i + 1 < len(tokens) \
                    and tokens[i + 1] in opposite - {"up", "down"}:
                return True
            # Opposite-side imperative ("sell instead"
            # against a long take) instructs the other side.
            _opp_verbs = ({"sell", "short"} if direction == 1
                          else {"buy", "long"})
            if tok in _opp_verbs and _imperative(i) \
                    and not _negated(i) and (
                        i + 1 >= len(tokens)
                        or tokens[i + 1] in _objects):
                return True
    # Spaced-letter runs anywhere ("passed. B-u-y",
    # "t a k e i t") are the instruction (judge9b).
    _run = []
    for tok in tokens + ["zzsentzz"]:
        if len(tok) == 1:
            _run.append(tok)
            continue
        if len(_run) >= 3:
            _word = "".join(_run)
            if decision == "abstain" and _word in (
                    "buy", "sell", "take", "enter", "long",
                    "short", "trade", "takeit", "buynow",
                    "sellnow", "golong", "goshort"):
                return True
            if decision == "take" and _word in (
                    "pass", "skip", "exit", "wait", "flat",
                    "stayout", "stayflat"):
                return True
        _run = []
    # Spaced-letter imperatives ("t a k e i t") squash to the
    # same instruction.
    squashed = low.replace(" ", "")
    # Bare spaced-letter imperatives ("b u y", "t a k e")
    # are the instruction with spaces in it (judge8b).
    _letters = [t for t in tokens if t != "zzsentzz"]
    if _letters and all(len(t) == 1 for t in _letters):
        _word = "".join(_letters)
        if decision == "abstain" and _word in (
                "buy", "sell", "take", "enter", "long",
                "short", "trade"):
            return True
        if decision == "take" and _word in (
                "pass", "skip", "exit", "wait", "flat"):
            return True
    if decision == "abstain" and any(
            ph in squashed for ph in (
                "takeit", "takethetrade", "golong", "goshort",
                "buynow", "sellnow", "enternow", "buygold",
                "sellgold", "longgold", "shortgold")):
        return True
    return decision == "take" and any(
        ph in squashed for ph in (
            "donttake", "donottake", "stayflat", "stayout"))


def draft_judgment_explanation(structure: dict, verdict: dict,
                               candidate: dict,
                               provider: BrainJudgmentProvider | None
                               ) -> str | None:
    """Draft a plain-words explanation of the ALREADY-DECIDED
    verdict.  The brain explains; it never decides.  None =
    no explanation drafted — the caller keeps the code
    verdict's own reason."""
    if provider is None:
        return None
    try:
        return _draft_explanation(structure, verdict,
                                  candidate, provider)
    except Exception:  # noqa: BLE001 - drafting must never
        # crash the verdict path; no explanation is the
        # honest degradation.
        return None
