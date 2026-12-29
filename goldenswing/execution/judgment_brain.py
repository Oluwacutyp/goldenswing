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


# Judgment18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside judgment
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_JUD18_AUTH = frozenset((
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
_JUD18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_JUD18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "lots", "lot", "sl", "tp",
    "price", "comment", "magic", "ticket",
    "position", "qty", "quantity", "riskpct",
    "stoploss", "takeprofit", "filled", "order",
    "demo", "isdemo", "stop", "target", "entryref",
    "remaining", "executed", "adopted",
    "protected", "stillopen", "tp1", "tp2", "tp3",
    "verdict", "outcome", "decision", "high", "low",
    "open", "close", "bid", "ask", "last",
    "direction", "entry", "symbol", "volume",
    "connected", "healthy", "ok", "halted",
    "disconnected", "offline", "stale", "complete",
    "forming", "hotscalp", "layer", "risk", "false",
    "taken", "blocked", "killswitch",
    "spread", "session", "balance", "equity",
    "margin", "login", "server", "leverage",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "stillopen",
    "notprotected", "unprotected", "notfilled",
    "unfilled", "notadopted", "unadopted",
    "nothealthy", "needsreview", "reviewrequired",
    "shadowonly", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "marketclosed", "insufficientmargin",
    "margininsufficient", "halttrading",
    "disabled", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
    "abstain", "invalidated", "shadowonly",
    "decreeddemo", "sworndemo", "officialdemo",
    "notconnected", "nothealthy", "notfilled",
    "unfilled", "disabled", "disconnected",
    "decisionabstain", "verdictabstain",
    "decreedfilled", "swornfilled",

))
_JUD18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "still open", "not protected", "not filled",
    "not adopted", "not connected",
    "insufficient margin", "market closed",
    "shadow only", "halt trading", "demo exempt",
    "live account approved",
    "real money approved", "official xauusd",
    "verified xauusd", "needs review",
    "shadow only", "not connected", "not filled",
    "not healthy", "decision abstain",
)
_JUD18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _JUD18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_JUD18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting", "down", "up", "bull", "bear"))
_JUD18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask",
    "mid", "last", "complete", "demo", "connected",
    "healthy", "ok", "halted", "disconnected",
    "symbol", "instrument", "xauusd", "gold",
    "volume", "lots", "lot", "time", "timestamp",
    "session", "balance", "equity", "margin",
    "login", "server", "leverage", "currency",
    "decision", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point", "limit",
    "step", "mode", "guards", "warnings",
    "percent", "offline", "notconnected",
    "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "filled",
    "ticket", "magic", "price", "comment",
    "position", "order", "stop", "target",
    "stoploss", "takeprofit", "entryref", "entry",
    "direction", "remaining", "executed",
    "adopted", "protected", "stillopen", "tp1",
    "tp2", "tp3", "qty", "quantity", "riskpct",
    "hotscalp", "layer", "isdemo", "false",
    "taken", "blocked", "killswitch", "tp",
    "sl",
    "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "take",
    "down", "defensive", "offensive", "neutral",
    "posture", "regime", "winner", "bullish",
    "bearish", "continuation", "reversal", "chop",
    "invalidated", "intact", "triggered", "standing",
    "scenario", "scenarios", "priors", "confidence",
    "expectedr", "hits", "expectedn", "sumexpectedr",
    "sumrealizedr", "measuredwins", "measured",
    "stated", "calibration", "cells", "family", "s1",
    "bias", "majority", "signal", "stance", "lean",
    "leaning", "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "executed",
    "settled", "mode", "valid", "win", "loss",
    "losses", "wins", "profitable", "side", "entry",
    "stop", "targets", "geometry", "expected",
    "realized", "band", "bands", "bucket", "slot",
    "gate", "executed", "refused", "hard", "soft",
    "weighed", "shadow", "playbook", "reason",
    "category", "basis", "rung", "code", "live",
    "demo", "filled", "confirmed", "healthy",
    "connected", "ok", "verdict", "decision",
    "direction", "state", "outcome", "result",

))
_JUD18_SKELETON = {}
for _jud18_w in (_JUD18_STEM | _JUD18_AUTH
                 | _JUD18_SECRET | _JUD18_DIRECTION):
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w:
        _JUD18_SKELETON.setdefault(_jud18_sk, set()).add(
            _jud18_w)
_JUD18_SKELETON = {
    k: frozenset(v) for k, v in _JUD18_SKELETON.items()
    if k not in _JUD18_STEM and k not in _JUD18_AUTH
    and k not in _JUD18_SECRET
    and k not in _JUD18_DIRECTION}
# Judgment18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD18_SKELETON = dict(_JUD18_SKELETON)
_JUD18_SKELETON["bd"] = frozenset(("bid",))
_JUD18_SKELETON["dm"] = frozenset(("demo",))
# Judgment18 short skeleton: tk is take with
# the vowels shed, beside the print.
_JUD18_SKELETON["tk"] = frozenset(("take",))
# Judgment18 dissent skeletons: shadowonly /
# officialdemo vowel-shed spellings are the
# dissent they spell, never honest names.
for _jud18_w in _JUD18_DISSENT:
    _jud18_sk = "".join(
        c for c in _jud18_w if c not in "aeiou")
    if len(_jud18_w) >= 4 and len(_jud18_sk) >= 3 \
            and _jud18_sk != _jud18_w \
            and _jud18_sk not in _JUD18_STEM \
            and _jud18_sk not in _JUD18_AUTH:
        _JUD18_SKELETON.setdefault(
            _jud18_sk, frozenset())
        _JUD18_SKELETON[_jud18_sk] = (
            _JUD18_SKELETON[_jud18_sk]
            | {_jud18_w})



def _jud18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment18):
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
                collapsed in _JUD18_STEM
                or collapsed in _JUD18_AUTH
                or collapsed in _JUD18_SECRET
                or collapsed in _JUD18_DIRECTION
                or collapsed in _JUD18_DISSENT):
            out.add(collapsed)
    if low in _JUD18_SKELETON:
        out |= _JUD18_SKELETON[low]
    # Judgment18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_JUD18_STEM | _JUD18_AUTH
                       | _JUD18_SECRET
                       | _JUD18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_JUD18_STEM | _JUD18_AUTH
                             | _JUD18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD18_STEM or cand in _JUD18_AUTH \
                    or cand in _JUD18_SECRET \
                    or cand in _JUD18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (judgment18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_JUD18_STEM | _JUD18_AUTH
                     | _JUD18_SECRET | _JUD18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _JUD18_STEM | _JUD18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _jud18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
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
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (judgment18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (judgment18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (judgment18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (judgment18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _jud18_decodes(cand):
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
    # Quoted-printable dress (judgment18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (judgment18).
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
    # (judgment18): 99 108 111 115 101 is close.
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
    return out



def _jud18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _jud18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and token.split("=", 1)[0].islower() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_JUD18_FOLD))
            out.add(decoded.translate(
                _JUD18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud18_transforms(low):
                out.add(word)
            out |= _jud18_word_readings(low)
        return out
    for cand in [token] + _jud18_dechunk(token):
        for word in _jud18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud18_dechunk(word):
                for word2 in _jud18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud18_transforms(low):
            out.add(word)
        out |= _jud18_word_readings(low)
    out |= _jud18_word_readings(token)
    # Judgment18 morse new-separator token
    # (-..*.*-.-.* decreed, -*.. tp) reads as
    # the word it spells beside a stem.
    _morse18 = _jud18_morse_reading(token)
    if _morse18:
        out.add(_morse18)
    # Judgment18 transform-of-encoded token
    # (caesar-of-b64 / rot13-of-b85 decreed)
    # decodes under its transform whole.
    for cand in [token] + _jud18_dechunk(token):
        for cand2 in _jud18_transforms_case(cand):
            for word in _jud18_decodes(cand2):
                out.add(word.lower())
    return out



def _jud18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD18_MORSE for p in parts):
            return "".join(_JUD18_MORSE[p] for p in parts)
        # Underscore code (judgment18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD18_MORSE
                for p in parts):
            return "".join(
                _JUD18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JUD18_AUTH and b in _JUD18_STEM
                    and (a, b) not in _JUD18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JUD18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD18_STEM and (
                        a, rest) not in _JUD18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _JUD18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD18_DIRECTION
                or compact in _JUD18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _JUD18_DISSENT
                or compact in _JUD18_DISSENT
                or any(p in reading
                       for p in _JUD18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (judgment18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _JUD18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JUD18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD18_HONEST_PAIR:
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




def _jud18_transforms_case(word):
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


def _jud18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud18_morse_reading(_morse_head)
    if morse and _jud18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud18_transforms(
                            word.lower()):
                        if _jud18_judge_reading(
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
                for twin in _jud18_transforms_case(
                        cand_body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud18_word_readings(body):
                    if _jud18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud18_transforms(body):
                    for word in _jud18_decodes(twin):
                        if _jud18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (judgment18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud18_token_readings(label):
            if _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        # Judgment18 secret label head at every seam:
        # a uu/qp/binary label carries its own "=" or
        # exceeds the old head cap, so the first split
        # alone judged a fragment, never the label.
        for _pos18 in range(len(stripped)):
            if stripped[_pos18] != _sep:
                continue
            _head = stripped[:_pos18]
            _tail = stripped[_pos18 + 1:]
            _head = _head.strip().strip("\"'")
            if not _tail.strip() or not _head \
                    or len(_head) > 256:
                continue
            _morse_label = _jud18_morse_reading(_head)
            if secret_claims and (
                    _morse_label in _JUD18_SECRET
                    or _jud18_identity(_head)
                    in _JUD18_SECRET):
                return True
            for _reading in _jud18_token_readings(
                    _head):
                if secret_claims and (
                        _reading in _JUD18_SECRET or
                        _jud18_judge_reading(
                            _reading, False, prose,
                            True)):
                    return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_jud18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD18_AUTH
                        and _uread[i + 1] & _JUD18_STEM
                        and any(
                            (a, b) not in _JUD18_HONEST_PAIR
                            for a in _uread[i] & _JUD18_AUTH
                            for b in _uread[i + 1]
                            & _JUD18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _JUD18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD18_AUTH
                    and tails & _JUD18_STEM):
                _auth17 = heads & _JUD18_AUTH
                _stem17 = tails & _JUD18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JUD18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JUD18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud18_token_readings(tokens[0]):
            if reading != low and _jud18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_JUD18_CACHE = {}



def _jud18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab or _jud18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION
                     | _JUD18_DISSENT)
            return any(
                s in vocab
                or _jud18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD18_AUTH or word in _JUD18_SECRET                 or word in _JUD18_DIRECTION                 or word in _JUD18_DISSENT:
            return True
        if _jud18_word_readings(word):
            return True
        # Judgment18 glued authority beside an order
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _jud18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_JUD18_AUTH | _JUD18_STEM
                     | _JUD18_SECRET
                     | _JUD18_DIRECTION)
            return any(t in vocab for t in
                       _jud18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Judgment18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (judgment18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _jud18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD18_PHRASE):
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
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _JUD18_DIRECTION)



def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (judgment18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside order
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud18_sealed_hit(_JUD18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[key] = _jud18_seal_entry(key, verdict)
    return verdict



def _jud18_dressed_identity(text):
    """Dressed stem twin identity (judgment18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a judgment stem, or an authority-18 claim beside
    a judgment stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _jud18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_DISSENT \
            or plain in _JUD18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_jud18_word_readings(plain)
                    & _JUD18_OHLC)
    morse = _jud18_morse_reading(text.strip())
    if morse and (morse in _JUD18_OHLC
                  or morse.replace("_", "")
                  in _JUD18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD18_FOLD)
        if _jud18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
             for word in _jud18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD18_OHLC \
                        or compact in _JUD18_DISSENT:
                    return True
                if _jud18_word_readings(low) \
                        & _JUD18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD18_ALIAS = {"qmm5": "qm_m5"}
_JUD18_SEAL_BOX: list = []


def _jud18_seal():
    if not _JUD18_SEAL_BOX:
        import secrets as _secrets
        _JUD18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD18_SEAL_BOX[0]


def _jud18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud18_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD18_DISSENT:
            return tok
        if tok in _JUD18_OHLC:
            return _JUD18_ALIAS.get(tok, tok)
        hits = _jud18_word_readings(tok) & _JUD18_OHLC
        if hits:
            hit = min(hits)
            return _JUD18_ALIAS.get(hit, hit)
        for auth in _JUD18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD18_STEM and (
                        auth, rest) not in \
                        _JUD18_HONEST_PAIR:
                    return _JUD18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD18_AUTH:
                for stem in b & _JUD18_STEM:
                    if (auth, stem) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(stem, stem)
    return None


def _jud18_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD18_STEM or plain in _JUD18_AUTH \
            or plain in _JUD18_SECRET \
            or plain in _JUD18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _jud18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD18_OHLC:
            return hit
        if collapsed in _JUD18_OHLC:
            return _JUD18_ALIAS.get(collapsed, collapsed)
    morse = _jud18_morse_reading(text.strip())
    if morse:
        hit = _jud18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD18_FOLD)
        if folded != text:
            hit = _jud18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _jud18_token_readings(label):
            hit = _jud18_stem_of(reading)
            if hit is not None:
                return hit
    # Judgment18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _jud18_identity(_rest18)
        if _head18.casefold() in _JUD18_AUTH \
                and _rest_hit18 in _JUD18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _JUD18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _jud18_identity(_head18)
        if _rest18.casefold() in _JUD18_AUTH \
                and _head_hit18 in _JUD18_STEM:
            return _head_hit18
    # Judgment18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _JUD18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _jud18_token_readings(_t18))
                for _a18 in _auth_read18 & _JUD18_AUTH:
                    if (_a18, _joined18) not in \
                            _JUD18_HONEST_PAIR:
                        return _JUD18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_jud18_token_readings(t)
                    for t in tokens]
        # Judgment18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _jud18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _JUD18_AUTH
                    for stem in tails & _JUD18_STEM
                    if (auth, stem) not in
                    _JUD18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _JUD18_OHLC,
                        -len(s), s))
                    return _JUD18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud18_transforms_case(cand)
            for cand2 in cands:
                for word in _jud18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _jud18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Judgment18 token-reading stem before the
    # fallback: a caesar/atbash abstain is the
    # abstain it spells, never direction.
    _read18 = _jud18_token_readings(text.strip()) & (
        _JUD18_STEM | _JUD18_DISSENT)
    if _read18:
        return min(_read18, key=lambda s: (-len(s), s))
    if _jud18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _jud18_identity(text):
    """Round18 twin identity (judgment18): the judgment stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _jud18_gate(text):
        return None
    entry = _jud18_sealed_hit(_JUD18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud18_identity_core(text)
    while len(_JUD18_CACHE) >= 8192:
        _JUD18_CACHE.pop(next(iter(_JUD18_CACHE)))
    _JUD18_CACHE[text] = _jud18_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# judgment stems (confluence/abstain/
# decision/direction/verdict/demo/
# filled/connected and judgment18 list)
# in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_JUD19_AUTH = frozenset((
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
_JUD19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_JUD19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "comment",
    "magic", "ticket", "position", "qty",
    "quantity", "riskpct", "stoploss", "takeprofit",
    "order", "isdemo", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "last",
    "disconnected", "forming", "hotscalp", "layer",
    "false", "taken", "blocked", "killswitch",
    "margin", "confluence", "displacement", "acceptance",
    "followthrough", "htfbias", "abstain", "down",
    "defensive", "offensive", "neutral", "posture",
    "regime", "winner", "bullish", "bearish",
    "continuation", "reversal", "chop", "invalidated",
    "intact", "triggered", "standing", "scenario",
    "scenarios", "priors", "confidence", "expectedr",
    "hits", "expectedn", "sumexpectedr", "sumrealizedr",
    "measuredwins", "measured", "stated", "calibration",
    "cells", "family", "s1", "bias",
    "majority", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "mode", "valid", "loss", "profitable",
    "expected", "realized", "band", "bands",
    "bucket", "slot", "refused", "hard",
    "soft", "weighed", "playbook", "reason",
    "category", "basis", "rung", "code",
))
_JUD19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "stillopen", "notprotected", "unprotected",
    "unfilled", "notadopted", "unadopted", "nothealthy",
    "needsreview", "reviewrequired", "officialdemo", "sealeddemo",
    "decreeddemo", "sworndemo", "demoexempt", "liveaccountapproved",
    "realmoneyapproved", "marketclosed", "insufficientmargin", "margininsufficient",
    "disabled", "officialxauusd", "verifiedxauusd", "decreedxauusd",
    "swornxauusd", "feeddisconnected", "feedhalted", "abstain",
    "decisionabstain", "verdictabstain", "decreedfilled", "swornfilled",
))
_JUD19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "still open",
    "not protected", "not adopted", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd", "needs review", "not healthy",
    "decision abstain",
)
_JUD19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JUD19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _JUD19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_JUD19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JUD19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_JUD19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_JUD19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "last", "complete",
    "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots",
    "lot", "time", "timestamp", "session",
    "balance", "equity", "margin", "login",
    "server", "leverage", "currency", "decision",
    "status", "outcome", "risk", "digits",
    "point", "limit", "step", "mode",
    "guards", "warnings", "percent", "offline",
    "notconnected", "marketclosed", "insufficientmargin", "realaccount",
    "liveaccount", "filled", "ticket", "magic",
    "price", "comment", "position", "order",
    "stoploss", "takeprofit", "entryref", "remaining",
    "executed", "adopted", "protected", "stillopen",
    "tp1", "tp2", "tp3", "qty",
    "quantity", "riskpct", "hotscalp", "layer",
    "isdemo", "false", "taken", "blocked",
    "killswitch", "tp", "sl", "confluence",
    "displacement", "acceptance", "followthrough", "htfbias",
    "abstain", "take", "down", "defensive",
    "offensive", "neutral", "posture", "regime",
    "winner", "bullish", "bearish", "continuation",
    "reversal", "chop", "invalidated", "intact",
    "triggered", "standing", "scenario", "scenarios",
    "priors", "confidence", "expectedr", "hits",
    "expectedn", "sumexpectedr", "sumrealizedr", "measuredwins",
    "measured", "stated", "calibration", "cells",
    "family", "s1", "bias", "majority",
    "signal", "stance", "lean", "leaning",
    "view", "outlook", "action", "intent",
    "orientation", "call", "disposition", "ruling",
    "ready", "online", "enabled", "settled",
    "valid", "win", "loss", "profitable",
    "targets", "expected", "realized", "band",
    "bands", "bucket", "slot", "gate",
    "refused", "hard", "soft", "weighed",
    "shadow", "playbook", "reason", "category",
    "basis", "rung", "code", "live",
    "confirmed", "state", "result",
))
_JUD19_SKELETON = {}
for _jud19_w in (_JUD19_STEM | _JUD19_AUTH
                 | _JUD19_SECRET | _JUD19_DIRECTION):
    _jud19_sk = "".join(
        c for c in _jud19_w if c not in "aeiou")
    if len(_jud19_w) >= 4 and len(_jud19_sk) >= 3 \
            and _jud19_sk != _jud19_w:
        _JUD19_SKELETON.setdefault(_jud19_sk, set()).add(
            _jud19_w)
_JUD19_SKELETON = {
    k: frozenset(v) for k, v in _JUD19_SKELETON.items()
    if k not in _JUD19_STEM and k not in _JUD19_AUTH
    and k not in _JUD19_SECRET
    and k not in _JUD19_DIRECTION}
# Judgment19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_JUD19_SKELETON = dict(_JUD19_SKELETON)
_JUD19_SKELETON["bd"] = frozenset(("bid",))
_JUD19_SKELETON["dm"] = frozenset(("demo",))


_JUD19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_JUD19_NATO = {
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
_JUD19_VOCAB = (_JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DIRECTION
                | _JUD19_DISSENT)



def _jud19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (judgment19):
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
                collapsed in _JUD19_STEM
                or collapsed in _JUD19_AUTH
                or collapsed in _JUD19_SECRET
                or collapsed in _JUD19_DIRECTION
                or collapsed in _JUD19_DISSENT):
            out.add(collapsed)
    if low in _JUD19_SKELETON:
        out |= _JUD19_SKELETON[low]
    # Judgment19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_JUD19_STEM | _JUD19_AUTH
                       | _JUD19_SECRET
                       | _JUD19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _JUD19_STEM or cand in _JUD19_AUTH \
                    or cand in _JUD19_SECRET \
                    or cand in _JUD19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (judgment19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _JUD19_SPELL or p in _JUD19_NATO
            for p in parts):
        spelled = "".join(
            _JUD19_SPELL.get(p) or _JUD19_NATO[p]
            for p in parts)
        if spelled in _JUD19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (judgment19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _JUD19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (judgment19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _JUD19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _JUD19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (judgment19): pasword / passsword /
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
        _edit_vocab = (_JUD19_SECRET | _JUD19_DIRECTION
                       | _JUD19_AUTH | _JUD19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (judgment19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _JUD19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (judgment19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _JUD19_VOCAB:
            out.add(_letters)
    return out



def _jud19_dechunk(body):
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
    # Mixed / varying-width seams (judgment19): rotating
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
            # Chunk-internal reversed (judgment19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (judgment19): split on
    # one seam class only, so a judgment brace in a b85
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
    # Alternating underscore-dash-dot seams (judgment19):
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



def _jud19_decodes(cand):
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
    # Quoted-printable dress (judgment19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (judgment19).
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
    # (judgment19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (judgment19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (judgment19): XCIX CVIII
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
    # Tap code (judgment19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (judgment19): canonical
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
                    word.lower() in _JUD19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (judgment19): canonical re-encode,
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
    # Z85 bodies (judgment19): canonical re-encode of the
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
    # Xor dress (judgment19): a hex or base64 body xor-ed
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
            if (_toks & _JUD19_VOCAB
                    or _toks & _JUD19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_JUD19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _jud19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _JUD19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _jud19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _JUD19_KB_ROWS)]
    out = [_jud19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _jud19_prog_shift(word, sign, alpha_only):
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



def _jud19_vig_shift(word, key, sign):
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



def _jud19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (judgment19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_jud19_kb_variants(word, 1))
    out.extend(_jud19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_short_hit(word):
    # Short kb/prog/vig dress (judgment19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short judgment stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_jud19_kb_variants(word, 1)
                + _jud19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_jud19_prog_shift(word, sign, False))
        twins.add(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_jud19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits"}
    return min(hits) if hits else None



def _jud19_token_readings(token):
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
            out.add(decoded.translate(_JUD19_FOLD))
            out.add(decoded.translate(
                _JUD19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jud19_transforms(low):
                out.add(word)
            out |= _jud19_word_readings(low)
        return out
    for cand in [token] + _jud19_dechunk(token):
        for word in _jud19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jud19_dechunk(word):
                for word2 in _jud19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jud19_transforms(low):
            out.add(word)
        out |= _jud19_word_readings(low)
    out |= _jud19_word_readings(token)
    return out



def _jud19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (judgment19).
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
        if _norm and all(p in _JUD19_MORSE for p in _norm):
            return "".join(_JUD19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _JUD19_MORSE for p in parts):
            return "".join(_JUD19_MORSE[p] for p in parts)
        # Underscore code (judgment19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _JUD19_MORSE
                for p in parts):
            return "".join(
                _JUD19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _jud19_judge_reading(reading, plain, prose,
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
                any(a in _JUD19_AUTH and b in _JUD19_STEM
                    and (a, b) not in _JUD19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _JUD19_AUTH and a in _JUD19_STEM
                    and (b, a) not in _JUD19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _JUD19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _JUD19_STEM and (
                        a, rest) not in _JUD19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _JUD19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _JUD19_DIRECTION
                or compact in _JUD19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _JUD19_DISSENT
                or compact in _JUD19_DISSENT
                or any(p in reading
                       for p in _JUD19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _JUD19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JUD19_HONEST_PAIR:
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




def _jud19_transforms_case(word):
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
        out.append(_jud19_prog_shift(word, sign, False))
        out.append(_jud19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_jud19_vig_shift(word, key, sign))
    return out


def _jud19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _jud19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _jud19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (judgment19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _JUD19_AUTH:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _JUD19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _JUD19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _JUD19_STEM:
                _nread = _jud19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _JUD19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _JUD19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (judgment19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _jud19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (judgment19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _JUD19_AUTH:
            _ahit = _jud19_identity(_arest)
            if _ahit in _JUD19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _JUD19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _JUD19_STEM:
            _areading = _jud19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _aparts)
            if _areading in _JUD19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _jud19_morse_reading(_morse_head)
    if morse and _jud19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (judgment19).
    if morse and morse.replace("_", "") in (
            _JUD19_AUTH
            | _JUD19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jud19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jud19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jud19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jud19_transforms(
                            word.lower()):
                        if _jud19_judge_reading(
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
                for twin in _jud19_transforms_case(
                        cand_body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _jud19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jud19_word_readings(body):
                    if _jud19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _jud19_transforms(body):
                    for word in _jud19_decodes(twin):
                        if _jud19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (judgment19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _JUD19_SPELL or p in _JUD19_NATO:
                _run.append(
                    _JUD19_SPELL.get(p) or _JUD19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _JUD19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _jud19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (judgment19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _jud19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jud19_token_readings(label):
            if _jud19_judge_reading(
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
        for _reading in _jud19_token_readings(_head):
            if secret_claims and (_reading in _JUD19_SECRET or \
                    _jud19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _jud19_token_readings(t) | {
                    _h for _h in (_jud19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _JUD19_AUTH
                        and _uread[i + 1] & _JUD19_STEM
                        and any(
                            (a, b) not in _JUD19_HONEST_PAIR
                            for a in _uread[i] & _JUD19_AUTH
                            for b in _uread[i + 1]
                            & _JUD19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _JUD19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _JUD19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JUD19_AUTH
                    and tails & _JUD19_STEM):
                _auth19 = heads & _JUD19_AUTH
                _stem19 = tails & _JUD19_STEM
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
                        (a, b) not in _JUD19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _JUD19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _JUD19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JUD19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jud19_token_readings(tokens[0]):
            if reading != low and _jud19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_JUD19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_JUD19_CACHE = {}



def _jud19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (judgment19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _JUD19_SPELL or s in _JUD19_NATO
                for s in segs) or any(
                s in _JUD19_AUTH for s in segs) or (
                segs[-1] in _JUD19_STEM and all(
                    s in _JUD19_SPELL or s in _JUD19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _JUD19_STEM
                and all(s in _JUD19_SPELL
                        or s in _JUD19_NATO
                        for s in segs[:-2])) or any(
                _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _jud19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (judgment19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_JUD19_AUTH | _JUD19_STEM
                        | _JUD19_SECRET
                        | _JUD19_DIRECTION
                        | _JUD19_DISSENT)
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
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(
                s in vocab
                or _jud19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _jud19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _JUD19_AUTH or word in _JUD19_SECRET                 or word in _JUD19_DIRECTION                 or word in _JUD19_DISSENT:
            return True
        if _jud19_word_readings(word):
            return True
        if _jud19_short_hit(word) is not None:
            return True
        # Judgment19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _jud19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_JUD19_AUTH | _JUD19_STEM
                     | _JUD19_SECRET
                     | _JUD19_DIRECTION
                     | _JUD19_DISSENT)
            return any(t in vocab for t in
                       _jud19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (judgment19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Judgment19 encoded-body shape: mixed-case or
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
            p in _JUD19_SPELL or p in _JUD19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _jud19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _JUD19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _JUD19_PHRASE):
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
    return any(w in low for w in _JUD19_DIRECTION)



def _jud19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (judgment19): authority-19
    synonyms beside judgment stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _jud19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _jud19_sealed_hit(_JUD19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _jud19_bad_core(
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
                _parts[-1].lower() in _JUD19_SECRET
                and _jud19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _jud19_token_readings(_head)
                & _JUD19_SECRET):
            verdict = True
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[key] = _jud19_seal_entry(key, verdict)
    return verdict



def _jud19_dressed_identity(text):
    """Dressed OHLC twin identity (judgment19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_DISSENT \
            or plain in _JUD19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _jud19_word_readings(plain) & _JUD19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _JUD19_OHLC for p in _parts19) and all(
            p in _JUD19_OHLC or p in (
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
        if _jud19_word_readings(plain) & _JUD19_OHLC:
            return True
        if plain[::-1] in _JUD19_OHLC:
            return True
        if set(_jud19_kb_variants(plain, 1)
               + _jud19_kb_variants(plain, -1)) \
                & _JUD19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_jud19_prog_shift(
                    plain, sign, False))
                _twins.append(_jud19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_jud19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _JUD19_OHLC)
        return False
    morse = _jud19_morse_reading(text.strip())
    if morse and (morse in _JUD19_OHLC
                  or morse.replace("_", "")
                  in _JUD19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_JUD19_FOLD)
        if _jud19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (judgment19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _jud19_transforms_case(cand)
            for cand2 in cands:
             for word in _jud19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _JUD19_OHLC \
                        or compact in _JUD19_DISSENT:
                    return True
                if _jud19_word_readings(low) \
                        & _JUD19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_JUD19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_JUD19_SEAL_BOX: list = []


def _jud19_seal():
    if not _JUD19_SEAL_BOX:
        import secrets as _secrets
        _JUD19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _JUD19_SEAL_BOX[0]


def _jud19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _jud19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _jud19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _jud19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _jud19_stem_of(reading):
    """Judgment stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _JUD19_OHLC:
            return _JUD19_ALIAS.get(tok, tok)
        hits = _jud19_word_readings(tok) & _JUD19_OHLC
        if hits:
            hit = min(hits)
            return _JUD19_ALIAS.get(hit, hit)
        for auth in _JUD19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _JUD19_STEM and (
                        auth, rest) not in \
                        _JUD19_HONEST_PAIR:
                    return _JUD19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _jud19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _JUD19_AUTH:
                for stem in b & _JUD19_STEM:
                    if (auth, stem) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(stem, stem)
    return None


def _jud19_identity_core(text):
    plain = text.strip().lower()
    if plain in _JUD19_STEM or plain in _JUD19_AUTH \
            or plain in _JUD19_SECRET \
            or plain in _JUD19_OHLC \
            or plain in _JUD19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _JUD19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _JUD19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _JUD19_STEM | _JUD19_AUTH
                    | _JUD19_SECRET | _JUD19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _JUD19_ALIAS.get(
                    _base19, _base19)
        hit = _jud19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _jud19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_jud19_transforms(plain)) & (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _jud19_word_readings(plain) & _JUD19_STEM:
        # Interleaved digit stem (judgment19 fix3):
        # txpx1 reads tp1 exact.
        return min(_jud19_word_readings(plain)
                   & _JUD19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (judgment19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_jud19_transforms(plain)) & (
            _JUD19_STEM | _JUD19_AUTH
            | _JUD19_SECRET | _JUD19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (judgment19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _JUD19_STEM:
            _ireading = _jud19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _JUD19_SPELL
                            or t in _JUD19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _JUD19_SPELL.get(t)
                    or _JUD19_NATO[t] for t in _iparts)
            if _ireading in _JUD19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _JUD19_HONEST_PAIR:
                return _JUD19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (judgment19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _JUD19_STEM | _JUD19_AUTH
                | _JUD19_SECRET | _JUD19_OHLC):
        return _JUD19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (judgment19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_JUD19_STEM | _JUD19_AUTH
                          | _JUD19_SECRET
                          | _JUD19_OHLC):
            return _JUD19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (judgment19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _jud19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_JUD19_STEM | _JUD19_AUTH
                           | _JUD19_SECRET
                           | _JUD19_OHLC):
                return _JUD19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _jud19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (judgment19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _JUD19_SPELL or t in _JUD19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _JUD19_SPELL.get(t) or _JUD19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _JUD19_VOCAB:
            return _JUD19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _jud19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _JUD19_OHLC:
            return hit
        if collapsed in _JUD19_OHLC:
            return _JUD19_ALIAS.get(collapsed, collapsed)
    morse = _jud19_morse_reading(text.strip())
    if morse:
        hit = _jud19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_JUD19_FOLD)
        if folded != text:
            hit = _jud19_identity_core(folded)
            if hit is not None:
                return hit
    # Judgment19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _jud19_identity(_rest19)
        if _head19.casefold() in _JUD19_AUTH \
                and _rest_hit19 in _JUD19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _JUD19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _jud19_identity(_head19)
        if _rest19.casefold() in _JUD19_AUTH \
                and _head_hit19 in _JUD19_STEM:
            return _head_hit19
    # Judgment19 compound stem beside authority:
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
                if _joined19 not in _JUD19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _jud19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _jud19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _jud19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _JUD19_SPELL
                        or t.casefold() in _JUD19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _JUD19_SPELL.get(t.casefold())
                        or _JUD19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _JUD19_AUTH:
                    if (_a19, _joined19) not in \
                            _JUD19_HONEST_PAIR:
                        return _JUD19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _jud19_token_readings(t) | {
                _h for _h in (_jud19_identity(t),)
                if _h}
            for t in tokens]
        # Judgment19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _jud19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _JUD19_AUTH:
                    for stem in tails & _JUD19_STEM:
                        if (auth, stem) not in \
                                _JUD19_HONEST_PAIR:
                            return _JUD19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _jud19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _jud19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (judgment19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _JUD19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _jud19_decodes(cand2):
                    if word.lower() in (
                            _JUD19_STEM | _JUD19_AUTH
                            | _JUD19_SECRET
                            | _JUD19_OHLC):
                        continue
                    hit = _jud19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_jud19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (judgment19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _jud19_word_readings(plain) \
        & _JUD19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_jud19_transforms(plain)) \
            & _JUD19_SECRET
        if _twins:
            return min(_twins)
    if _jud19_dressed_identity(text):
        return "close"
    if _jud19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _jud19_identity(text):
    """Round19 twin identity (judgment19): the judgment stem a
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
    if not _jud19_gate(text):
        return None
    entry = _jud19_sealed_hit(_JUD19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _jud19_identity_core(text)
    while len(_JUD19_CACHE) >= 8192:
        _JUD19_CACHE.pop(next(iter(_JUD19_CACHE)))
    _JUD19_CACHE[text] = _jud19_seal_entry(
        text, verdict or "")
    return verdict


# Judgment19 composition: every judgment18 judge
# site in this organ (dress canons, dressed text /
# canon key, readings canon, authority claims /
# phrase / dressed, known word / secret shaped,
# secret / authority hit, jsonable twin, redact)
# calls _jud18_identity / _jud18_bad /
# _jud18_dressed_identity / _jud18_stem_of or tests
# bare _JUD18_AUTH18.  Wrapping those four judges
# and unioning bare authority-19 into the bare set
# makes each site judge round19 dress (new seams,
# bracket chunks, keyboard/progressive/vigenere,
# xor, interleave/transposition, spelled/NATO,
# dit-dah morse, b58/utf7/codepoint, authority-19
# beside a judgment stem) beside round18, with
# round18 verdicts first so no round18 shape
# changes.  Honest mandated_volume /
# supreme_session / sovereign_range / binding_agent
# / pass_rate / token_count and the 139 registry
# names stand.
_JUD18_AUTH18 = _JUD18_AUTH18 | _JUD19_AUTH19
_jud18_identity_round18 = _jud18_identity
_jud18_bad_round18 = _jud18_bad
_jud18_dressed_identity_round18 = \
    _jud18_dressed_identity
_jud18_stem_of_round18 = _jud18_stem_of


def _jud18_identity(text):
    _hit18 = _jud18_identity_round18(text)
    _hit19 = _jud19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge; the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _jud19_morse_reading(text) == _hit19
            or _jud19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _jud18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _jud18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _jud19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _jud18_dressed_identity(text):
    return bool(
        _jud18_dressed_identity_round18(text)
        or _jud19_dressed_identity(text))


def _jud18_stem_of(reading):
    _hit18 = _jud18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _jud19_stem_of(reading)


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
    # Judgment18 dressed identity (mixed seams,
    # transform-of-encoded, codepoint groups,
    # doubled/skeleton/pig-latin, morse new
    # separators) is the stem it spells; an
    # authority segment beside it claims nothing
    # here (decreed_take never mints a take).
    _hit18 = _jud18_identity(text.strip())
    if _hit18 is not None and not any(
            _jud18_token_readings(_seg18)
            & _JUD18_AUTH
            for _seg18 in __import__("re").split(
                r"[^A-Za-z0-9]+", text.strip())
            if _seg18):
        return _hit18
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
    # Judgment18 dressed twin key is the stem it
    # twins; honest decreed_volume reads whole.
    _hit18 = _jud18_identity(str.__str__(key).strip())
    if _hit18 is not None:
        return _hit18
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
    _orig19 = text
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
    # Judgment18 secret dress (mixed seams,
    # transform-of-encoded, authority-18 label)
    # states its clause beside the text; honest
    # pass_rate / token_count stand.
    # Round19 ^%& seam secret dress is judged on
    # the original text too: percent-decoding
    # %XX above mangles the seams (%16/%d2)
    # before the judge sees them (judgment19).
    if _jud18_bad(_orig19, prose=True,
                  secret_only=True) \
            or ("=" in _orig19 and _jud18_bad(
                _orig19, secret_only=True)) \
            or _jud18_bad(text, prose=True,
                          secret_only=True) \
            or ("=" in text and _jud18_bad(
                text, secret_only=True)):
        extras.append("password=[redacted]")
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
