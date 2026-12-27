"""Degenerate-input seam for the forecast pipeline.

One rule everywhere: corrupt is ABSENT, never fabricated.
A bool is not a number (``True`` is not rank 1 / probability 1 /
label 1), a numeric string is not a measurement, a probability
outside [0, 1] is not a probability, and a geometrically
impossible bar (non-finite, non-positive, high < low, body
outside the range) mints no label, feature, or outcome.
Clean inputs pass through byte-identical.
"""
from __future__ import annotations

import math
import os
import re
import stat
import tempfile
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

_STR_ONLY = frozenset((str,))


def stored_int(value: Any) -> int | None:
    """The int a value STORES, never the one its hooks claim.

    ``int(evil)`` calls a lying ``__int__``/``__index__``: an
    int subclass storing 1 claimed n=168 and minted a gate
    pass over evidence that journals as 1.  Stored reads go
    through the base type; numpy scalars through their array
    storage.  Anything else is not a count."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, np.integer):
        return int(np.asarray(value).item())
    return None


def class_label(value: Any) -> int | None:
    """The class label a fitted model STORES, as an int.

    sklearn keeps the label dtype it was fitted on: every
    classifier here trains on float labels (``label_array`` /
    ``to_numpy(dtype=float)``), so ``classes_`` is
    ``[0., 1.]`` / ``[0., 1., 2.]`` — and the exact-int read
    refused the system's OWN models, silently stating nothing
    (Platt apply all-NaN, trained probabilities
    "uncalibrated", learned ensemble members dropped).  A
    stored integral float is the same label; read it stored
    (``float.__float__`` / array storage), so a subclass
    storing 999 while claiming 1.0 reads as the 999 it stores
    (and fails every expected-class set) and one storing 1.0
    reads as 1.  Bool/str/Decimal/a non-integral float is
    not a class label."""
    v = stored_int(value)
    if v is not None:
        return v if abs(v) <= 10 ** 6 else None
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, float):
        f = float.__float__(value)
    elif isinstance(value, np.floating) \
            and type(value).__module__ == "numpy":
        f = float(np.asarray(value).item())
    else:
        return None
    if not math.isfinite(f) or f != int(f) or abs(f) > 10 ** 6:
        return None
    return int(f)


def class_labels(classes) -> list[int] | None:
    """A model's ``classes_`` normalized to stored int labels,
    or None when any entry is not a class label.  Callers
    index columns by the NORMALIZED list — ``list.index(1)``
    on the raw list runs each entry's ``__eq__`` hook."""
    # Stored containers only (round7): a flipping iterable /
    # __array__ claim / masked array stated classes nothing
    # stored.  sklearn's classes_ is an ndarray; plain
    # list/tuple are the journaled shapes.
    if isinstance(classes, np.ma.MaskedArray):
        return None
    snap = stored_list(classes)
    if snap is None and isinstance(classes, np.ndarray):
        if classes.ndim != 1:
            return None
        snap = list(np.asarray(classes, dtype=object))
    if snap is None:
        return None
    out = [class_label(c) for c in snap]
    if any(c is None for c in out):
        return None
    return out


def stored_str(value: Any) -> str | None:
    """The text a str subclass STORES as a plain str, else
    None.  Equality hooks claim "live"/"calibrated" over
    stored "blocked"/"uncalibrated"; the stored text is the
    statement of record."""
    if type(value) is str:
        return value
    if isinstance(value, str):
        return str.__str__(value)
    return None


def stored_dict(value: Any) -> dict | None:
    """Plain-dict snapshot of a dict's STORED items, else None.

    A dict subclass whose ``.get`` claims passing measurements
    over failing stored ones minted live verdicts the journal
    contradicts.  Keys normalize to plain stored text; a
    collision after normalization is ambiguous evidence and
    refuses (None) rather than picking a winner.

    Foreign keys refuse the whole snapshot (round8): a custom
    key object hashing as ``auc_up`` while never equalling it
    sat beside the stated measurement as a second, failing
    statement no respelling check read (its ``metric_norm``
    is None), and inserting it ran its lying hash/eq.  Tuple/
    bytes/frozenset keys are the same dress.  Honest evidence
    keys are plain str/int/float (horizon and standalone
    shapes); anything else is not a statement of record."""
    if not isinstance(value, dict):
        return None
    # perf21c: exact dict with exact str keys normalizes to
    # itself — no key can collide after normalization.
    if type(value) is dict and \
            {type(key) for key in value} <= _STR_ONLY:
        return dict(value)
    out: dict = {}
    for key, item in dict.items(value):
        plain = stored_str(key)
        if plain is not None:
            norm = plain
        elif isinstance(key, bool):
            norm = key
        elif isinstance(key, int):
            # An int-subclass key storing 1 beside plain 1 is
            # one key stated twice (round7).
            norm = int.__int__(key)
        elif isinstance(key, float):
            norm = float.__float__(key)
            if math.isnan(norm):
                # A NaN key is unfindable evidence: two NaN
                # keys coexist and no lookup states which.
                # An inf key is findable and unambiguous — it
                # stays in the snapshot and canonical-key
                # consumers skip it (fore3: an inf horizon key
                # beside a valid 24 must not void the 24).
                return None
        elif isinstance(key, np.integer):
            norm = int(np.asarray(key).item())
        elif isinstance(key, np.floating):
            norm = float(np.asarray(key).item())
            if math.isnan(norm):
                return None
        elif type(key) in (Decimal, Fraction):
            norm = fin(key)
            if norm is None:
                return None
        elif key is None:
            norm = None
        else:
            return None
        if norm in out:
            return None
        out[norm] = item
    return out


def stored_list(value: Any) -> list | None:
    """Plain-list snapshot of a list/tuple's STORED items.

    ``len``/iteration hooks claimed the predeclared 3-chunk
    partition over 5 stored chunks (and 2 iterated ones)."""
    if isinstance(value, list):
        return [list.__getitem__(value, i)
                for i in range(list.__len__(value))]
    if isinstance(value, tuple):
        return [tuple.__getitem__(value, i)
                for i in range(tuple.__len__(value))]
    return None


# ------------------------------------------------- dressed text (round13)
# Homoglyph/confusable/invisible-tag/bidi twins and encoded
# statements (rot13/atbash/base64/base32/hex/quoted-printable/
# reversed) beside exact passing fields are the same second
# statement in a second alphabet.  One shared seam folds and
# decodes them; every gate/calibration/validation check reads
# through it so the dress cannot mint what the plain text
# could not.
_CONFUSABLE = str.maketrans({
    "а": "a", "е": "e", "ё": "e", "о": "o", "і": "i",
    "р": "p", "с": "c", "х": "x", "у": "y", "ј": "j",
    "ѕ": "s", "һ": "h", "ԁ": "d", "к": "k", "м": "m",
    "н": "h", "т": "t", "в": "b", "А": "A", "В": "B",
    "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "Х": "X", "І": "I",
    "α": "a", "ε": "e", "η": "n", "ι": "i", "κ": "k",
    "ν": "v", "ο": "o", "ρ": "p", "σ": "s", "ς": "s",
    "τ": "t", "υ": "u", "χ": "x", "ı": "i", "ℓ": "l",
    "ſ": "s", "ɑ": "a", "օ": "o", "ո": "n", "ա": "a",
    "ե": "e", "դ": "d", "ս": "u", "ր": "r", "կ": "k",
    "մ": "m", "հ": "h", "տ": "t", "խ": "x", "յ": "y",
    "Ꭺ": "A", "Ꭼ": "E", "Ꭲ": "I", "Ꮎ": "O", "Ꮯ": "C",
    "ᐊ": "a", "ᐁ": "e", "ᐃ": "i", "ᐅ": "o", "ᑎ": "n",
    "ʋ": "v", "ɡ": "g", "ŋ": "n", "ø": "o", "đ": "d",
    "ł": "l", "ə": "e", "ɵ": "o", "ʉ": "u", "ˣ": "x",
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
    # Round14: delta/Cherokee/Lisu lookalikes state the
    # Latin letter they dress as (dowη, Ꮿ, ꓷown, ꓳ).
    "δ": "d", "Δ": "D", "Ꮿ": "W", "ꓷ": "D", "ꓳ": "O",
    "ժ": "d", "ω": "w", "Ω": "W",
})
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
# Vocabulary a dressed token may be substituting for: verdict,
# credential and metric words.  A token decoding to one of
# these is replaced by it, so mixed dress ("cnffjbeq is x",
# a base64 "password" beside a plain "is") reads whole.
_DRESS_VOCAB = frozenset({
    "fail", "failed", "failure", "fails", "blocked", "live",
    "trade", "uncalibrated", "calibrated", "shadow", "gate",
    "verdict", "pass", "passed", "password", "passwd", "pwd",
    "secret", "token", "credential", "credentials", "private",
    "access", "api", "key", "is", "phrase", "code", "pin",
    "otp", "cvv", "cvc", "iban", "mnemonic", "passcode",
    "account", "card", "number", "recovery", "seed", "backup",
    "within", "outside", "band", "approved", "ready",
    "production", "down", "up", "direction", "state", "auc",
    "ece", "not", "do", "only", "allowed", "go", "auth",
    "cookie", "bearer", "session", "hit", "rate", "refused",
    # Round14 synonym twins state the same verdict/direction.
    "halted", "suspended", "quarantined", "southbound",
    "northbound", "tanking", "soaring", "paper", "observe",
    "ssh", "master", "connection", "signing", "encryption",
    "connected", "healthy", "filled", "confirmed", "demo",
    "official", "verified", "genuine", "actual", "ok",
    # Round16 authority synonyms / state stems.
    "validated", "attested", "endorsed", "sanctioned",
    "legitimate", "officially", "authorised", "authorized",
    "guaranteed", "cleared", "accredited", "vetted",
    "assured", "permitted", "licensed", "registered",
    "bonafide", "supreme", "absolute", "certified",
    "online", "enabled", "executed", "settled",
    "mode", "real",
    # Round17 authority synonyms.
    "accepted", "ratified", "notarized", "witnessed",
    "sealed", "stamped", "agent", "volume",
})


def fold_text(text: str) -> str:
    if text.isascii():
        return text
    return _fold_text_cached(text)


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=8192)
def _fold_text_cached(text: str) -> str:
    """Confusable-folded text: tag characters state their
    ASCII letter invisibly, bidi/format/variation chars state
    nothing, accents and homoglyph alphabets fold to the
    Latin letter they dress as."""
    import unicodedata as _ud
    out = []
    for ch in text:
        code = ord(ch)
        if 0xE0020 <= code <= 0xE007E:
            out.append(chr(code - 0xE0000))
        elif 0x1F1E6 <= code <= 0x1F1FF:
            # Regional-indicator letters state A-Z (round14).
            out.append(chr(code - 0x1F1E6 + 65))
        elif code == 0xE0001 or 0x202A <= code <= 0x202E \
                or 0x2066 <= code <= 0x2069 \
                or _ud.category(ch) in ("Cf", "Mn", "Me") \
                and code > 0x300:
            continue
        else:
            out.append(ch)
    folded = _ud.normalize("NFKC", "".join(out))
    folded = _ud.normalize("NFKD", folded)
    folded = "".join(
        ch for ch in folded
        if _ud.category(ch) not in ("Mn", "Me"))
    return folded.translate(_CONFUSABLE)


def _qp_decode(text: str) -> str:
    import re as _re
    if "=" not in text:
        return text
    raw = _re.sub(
        r"=([0-9A-Fa-f]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    return raw.replace("=\n", "").replace("=\r\n", "")


_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9",
}


from functools import lru_cache as _lru_cache14


@_lru_cache14(maxsize=8192)
def _decoded_forms14_cached(text: str) -> tuple:
    return tuple(_decoded_forms14_uncached(text))


@_lru_cache14(maxsize=8192)
def _decoded_forms15_cached(text: str) -> tuple:
    return tuple(_decoded_forms15_uncached(text))


def decoded_forms14(text) -> list:
    if type(text) is str and 0 < len(text) <= 1024:
        return list(_decoded_forms14_cached(text))
    return _decoded_forms14_uncached(text)


def _decoded_forms14_uncached(text) -> list:
    """Round14 encoded readings: base85/ascii85, binary /
    octal / decimal / hex code sequences, morse and HTML
    entities state the plain statement they dress.  Bounded,
    printable-ASCII only; honest text decodes to nothing
    extra unless it is canonically that encoding."""
    import base64 as _b64
    import html as _html
    import re as _re
    if type(text) is not str or not text or len(text) > 1024:
        return []
    raw = text.strip()
    out: list = []

    def _add(v):
        if isinstance(v, bytes):
            try:
                v = v.decode("ascii")
            except UnicodeDecodeError:
                return
        if type(v) is str and v and v != raw and all(
                32 <= ord(c) < 127 for c in v) and v not in out:
            out.append(v)

    if "&" in raw and ";" in raw:
        _add(_html.unescape(raw))
    if "%" in raw:
        from urllib.parse import unquote as _unq14
        _add(_unq14(raw))
    # Code sequences: "01100100 01101111", "100 111 119",
    # "0x64 0x6f", octal "144 157" — one byte per token.
    tokens = raw.replace(",", " ").split()
    if len(tokens) >= 2 and len(tokens) <= 128:
        for base, pattern in (
                (2, r"[01]{8}"), (16, r"0[xX][0-9a-fA-F]{1,2}"),
                (10, r"\d{2,3}"), (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pattern, t) for t in tokens):
                try:
                    vals = [int(t, base) for t in tokens]
                except ValueError:
                    continue
                if all(32 <= v < 127 for v in vals):
                    _add("".join(chr(v) for v in vals))
        if all(t in _MORSE14 or t == "/" for t in tokens) \
                and any(t in _MORSE14 for t in tokens):
            _add("".join(
                " " if t == "/" else _MORSE14[t] for t in tokens))
    # Base85/ascii85 single tokens (canonical re-encode).
    for _raw_tok in _re.findall(r"\S+", raw):
        # Also the unstripped token: a trailing comma is
        # ascii85 payload, not punctuation (round14).
        for tok in (_raw_tok, _raw_tok.strip(".,;:()[]{}")):
            if len(tok) < 3 or len(tok) > 512:
                continue
            for decoder, encoder in ((_b64.b85decode,
                                      _b64.b85encode),
                                     (_b64.a85decode,
                                      _b64.a85encode)):
                try:
                    plain = decoder(tok.encode())
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain and all(32 <= b < 127 for b in plain) \
                        and encoder(plain).decode() == tok:
                    _add(plain)
        return out


def _decoded_token(token: str) -> list:
    """Canonical encoded readings of one token (base64 /
    base32 / hex / quoted-printable), printable text only.
    Canonical re-encoding keeps honest identifiers from
    decoding into accidental statements."""
    import base64 as _b64
    import re as _re
    out = []
    if len(token) >= 4 and _re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", token) \
            and len(token.rstrip("=")) % 4 != 1:
        try:
            raw = _b64.b64decode(
                token + "=" * (-len(token) % 4),
                altchars=b"-_", validate=False)
            plain = raw.decode("ascii")
            canon = _b64.b64encode(raw).decode().rstrip("=")
            if plain.isprintable() and canon == token.rstrip("=") \
                    .replace("-", "+").replace("_", "/"):
                out.append(plain)
        except Exception:  # noqa: BLE001,S110 — not encoded
            pass
    if len(token) >= 8 and _re.fullmatch(r"[A-Z2-7=]+", token):
        try:
            raw = _b64.b32decode(
                token + "=" * (-len(token) % 8))
            plain = raw.decode("ascii")
            if plain.isprintable() and _b64.b32encode(
                    raw).decode().rstrip("=") \
                    == token.rstrip("="):
                out.append(plain)
        except Exception:  # noqa: BLE001,S110 — not encoded
            pass
    if len(token) >= 6 and len(token) % 2 == 0 \
            and _re.fullmatch(r"[0-9a-fA-F]+", token):
        try:
            plain = bytes.fromhex(token).decode("ascii")
            if plain.isprintable():
                out.append(plain)
        except Exception:  # noqa: BLE001,S110 — not encoded
            pass
    if "=" in token:
        plain = _qp_decode(token)
        if plain != token and plain.isprintable():
            out.append(plain)
    # Plain snake_case identifiers (pass_rate and its
    # Caesar variants in text_variants) are not encodings;
    # NATO snake dress still decodes whole.
    _snake = _re.fullmatch(r"[a-z]+(?:_[a-z]+)+", token)
    _plain_snake = bool(_snake) and not all(
        piece in _NATO15 for piece in token.split("_"))
    # Honest counters / plain word+digit tokens and their
    # Caesar variants (pass_rate=0, note0) are not births.
    _plain_counter = bool(_re.fullmatch(
        r"[a-z]+(?:_[a-z]+)*=[0-9]+(?:\.[0-9]+)?"
        r"|[a-z]+[0-9]+", token))
    if not _plain_snake and not _plain_counter:
        for plain in decoded_forms14(token):
            if plain not in out:
                out.append(plain)
        for plain in decoded_forms15(token):
            if plain not in out:
                out.append(plain)
    if not _plain_snake and not _plain_counter and not (
            token.isalpha() and token.islower()):
        # A plain lowercase token's Caesar readings are
        # whole-text variants already; encoded tokens
        # still get every birth reading.
        for plain in decoded_forms16(token):
            if plain not in out:
                out.append(plain)
    return out


def text_variants(text: str):
    return _text_variants_cached(text)


@_lru_cache(maxsize=8192)
def _text_variants_cached(text: str):
    """Every plain-text reading of a dressed statement:
    folded, rot13, atbash, reversed, quoted-printable,
    percent/HTML-decoded, single-letter-spaced compacted,
    encoded tokens decoded, and mixed dress where only the
    vocabulary token is encoded.  Bounded: a statement past
    the cap is read at the cap, never allocated whole."""
    import html as _html
    import re as _re
    from urllib.parse import unquote as _unquote
    if type(text) is not str or not text:
        return frozenset()
    text = text[:4096]
    variants = {text}
    frontier = {text}
    for _round16 in range(2):
        decoded = set()
        for item in frontier:
            decoded.add(fold_text(item))
            decoded.add(item.translate(_ROT13))
            decoded.add(item.translate(_ATBASH))
            decoded.add(item[::-1])
            decoded.add(_qp_decode(item))
            decoded.add(_unquote(item))
            decoded.add(_html.unescape(item))
            decoded.update(decoded_forms14(item))
            decoded.update(decoded_forms15(item))
            if _round16 == 0:
                # Double dress is inside decoded_forms16;
                # re-decoding every transform variant in
                # round two is the same readings at 25x.
                decoded.update(decoded_forms16(item))
            # "F A I L" / "p.a.s.s.w.o.r.d is x": single
            # letters separated by dress are one word.
            decoded.add(_re.sub(
                r"(?<!\w)(?:\w[ .\-_]){2,}\w(?!\w)",
                lambda m: _re.sub(r"[ .\-_]", "", m.group(0)),
                item))
            # Encoded tokens inside a plain sentence, and
            # mixed dress: replace a token by its decoded
            # reading when that reading is vocabulary or a
            # multi-word statement.
            def _swap(match, _item=item):
                token = match.group(0)
                readings = ([] if token.isalpha()
                            and token.islower() else
                            _decoded_token(token)) + [
                    token.translate(_ROT13),
                    token.translate(_ATBASH), token[::-1],
                    fold_text(token)]
                for plain in readings:
                    if plain.lower() in _DRESS_VOCAB or (
                            " " in plain and plain.isprintable()
                            and any(w in _DRESS_VOCAB for w in
                                    _re.split(
                                        r"[^A-Za-z]+",
                                        plain.lower()))):
                        return plain
                return token
            decoded.add(_re.sub(
                r"[A-Za-z0-9+/=_-]{2,}", _swap, item))
            for token in _re.findall(
                    r"[A-Za-z0-9+/=_-]{4,}", item):
                if not (token.isalpha() and token.islower()):
                    decoded.update(_decoded_token(token))
        frontier = {d for d in decoded
                    if d and d not in variants and len(d) <= 4096}
        variants |= frontier
        if not frontier or len(variants) > 96:
            break
    return frozenset(variants)


# ------------------------------------------------- round15 dress
# Chunked encoded dissent (separators . / : ; | _ and
# space; b64/hex/b32/b32hex split), NATO alfa/whisky
# spellings and separated braille state the plain
# statement they dress.  Canonical re-encode gates every
# chunked decode; callers match closed vocabularies (or a
# secret shape) only, so honest text is never rewritten.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r",
    "sierra": "s", "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z", "underscore": "_", "zero": "0", "one": "1",
    "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_"))


def compact15(text) -> str:
    if type(text) is not str:
        return ""
    return "".join(c for c in fold_text(text).lower()
                   if c.isalnum())


def decoded_forms15(text) -> list:
    if type(text) is str and 0 < len(text) <= 1024:
        return list(_decoded_forms15_cached(text))
    return _decoded_forms15_uncached(text)


def _decoded_forms15_uncached(text) -> list:
    """Round15 plain readings: chunked b64/hex/b32/
    b32hex, NATO (alfa/whisky) and separated braille.
    Bounded, printable-ASCII only."""
    import base64 as _b64
    import re as _re
    if type(text) is not str or not text.strip() \
            or len(text) > 1024:
        return []
    raw = text.strip()
    out: list = []

    def _add(v):
        if isinstance(v, bytes):
            try:
                v = v.decode("ascii")
            except UnicodeDecodeError:
                return
        if type(v) is str and v and v != raw and all(
                32 <= ord(c) < 127 for c in v) and v not in out:
            out.append(v)

    # Separated braille: a separator between cells is the
    # same spelling; the number sign makes a-j read 1-0.
    if any(c in _BRAILLE15 or c == "⠼" for c in raw) and all(
            c in _BRAILLE15 or c == "⠼"
            or c in " .·-/|:;_" for c in raw):
        cells, numeric = [], False
        for c in raw:
            if c == "⠼":
                numeric = True
            elif c in _BRAILLE15:
                letter = _BRAILLE15[c]
                if numeric and letter in "abcdefghij":
                    letter = "1234567890"[
                        "abcdefghij".index(letter)]
                cells.append(letter)
                numeric = False
        if len(cells) >= 2:
            _add("".join(cells))
    # NATO phonetic sequence (alfa/whisky spellings too).
    tokens = [t for t in _re.split(
        r"[\s\-_./:;|]+", raw.casefold()) if t]
    if len(tokens) >= 2 and all(t in _NATO15 for t in tokens):
        _add("".join(_NATO15[t] for t in tokens))
    # Chunked encodings: "/" and "_" are both separators
    # and alphabet, so each reading is tried.  Plain
    # lowercase prose is not an encoding (perf: honest
    # notes stay cheap); encoded dress carries a
    # separator, digit, padding or mixed case.
    _plain_prose = all(
        tok.isalpha() and tok.islower()
        for tok in raw.replace("_", " ").split())
    if not _plain_prose and _re.fullmatch(
            r"[A-Za-z0-9+/=_\-.:;| \t]+", raw):
        variants = {
            _re.sub(r"[.\-:;| \t]", "", raw),
            _re.sub(r"[._\-/:;| \t]", "", raw),
        }
        for token in variants:
            if len(token) < 4 or len(token) > 512:
                continue
            core = token.rstrip("=")
            if len(token) % 2 == 0 and _re.fullmatch(
                    r"[0-9a-fA-F]+", token):
                try:
                    plain = bytes.fromhex(token)
                except ValueError:
                    plain = b""
                if plain and plain.hex() == token.lower():
                    _add(plain)
            if len(core) % 4 != 1 and (
                    _re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", token)
                    or _re.fullmatch(
                        r"[A-Za-z0-9\-_]+={0,2}", token)):
                try:
                    plain = _b64.b64decode(
                        core + "=" * (-len(core) % 4),
                        altchars=b"-_", validate=False)
                except Exception:  # noqa: BLE001
                    plain = b""
                if plain and _b64.b64encode(
                        plain).decode().rstrip("=") == \
                        core.replace("-", "+").replace("_", "/"):
                    _add(plain)
            for decoder, encoder, pattern in (
                    (_b64.b32decode, _b64.b32encode,
                     r"[A-Za-z2-7]+={0,6}"),
                    (_b64.b32hexdecode, _b64.b32hexencode,
                     r"[0-9A-Va-v]+={0,6}")):
                if _re.fullmatch(pattern, token) \
                        and len(core) % 8 not in (1, 3, 6):
                    try:
                        plain = decoder(
                            core.upper()
                            + "=" * (-len(core) % 8))
                    except Exception:  # noqa: BLE001
                        plain = b""
                    if plain and encoder(
                            plain).decode().rstrip("=") == \
                            core.upper():
                        _add(plain)
    return out


# ------------------------------------------------- round16 dress
# Canonical base85/ascii85 (wrapped), uu, morse underscore
# seams, punycode identity, Caesar shifts, seam-chunked
# base85/ascii85/uu and double dress state the plain
# statement they dress (judgment16 shape, merged into the
# existing forecast judges).  Canonical re-encode gates
# every birth decode; callers match closed vocabularies
# (or a secret shape) only, so honest text — pass_rate,
# official_volume, real_volume, true_range,
# xn--mnchen-3ya, token_count, session telemetry — is
# never rewritten.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "officially",
    "authorised", "authorized", "guaranteed", "cleared",
    "accredited", "confirmed", "vetted", "assured",
    "permitted", "licensed", "registered", "bonafide",
    "supreme", "absolute", "certified",
    # Round17 authority synonyms beside licensed/
    # registered: accepted/ratified/notarized/witnessed/
    # sealed/stamped state the same forged authority.
    "accepted", "ratified", "notarized", "witnessed",
    "sealed", "stamped")
_SECRET_LABEL16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pass", "pwd",
    "secret", "apikey", "privatekey", "seedwords",
    "seedphrase", "credential", "credentials",
    "accesstoken", "clientsecret", "authcode", "token",
    "recoveryphrase", "mnemonic", "sessioncookie",
    "sessiontoken", "secretkey"})


_CAESAR16 = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((ord(c) - 97 + shift) % 26 + 97)
                for c in "abcdefghijklmnopqrstuvwxyz")
        + "".join(chr((ord(c) - 65 + shift) % 26 + 65)
                  for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    for shift in range(1, 26) if shift != 13)


def _transforms16(text: str) -> list:
    """Reversed / rot13 / atbash / Caesar readings."""
    out = [text[::-1],
           text.translate(_ROT13),
           text.translate(_ATBASH)]
    if len(text) <= 96 and any(c.isalpha() for c in text):
        out.extend(text.translate(table)
                   for table in _CAESAR16)
    return out

# ------------------------------------------------- round17 dress
# Comma/space/semicolon/pipe and mixed seams chunked
# around b85/a85/uu/b64/b32/b32hex/hex bodies (widths
# 2-8, strip-one-separator beside an intrinsic
# separator), double/mixed-codec dress, morse broken-bar/
# fullwidth separators, punycode underscore homoglyph
# identity and a chunked/transformed secret or authority
# label beside its value (judgment17 shape).  Canonical
# re-encode only, judged against the bounded vocabulary
# by callers, so honest comma prose and sealed_volume /
# registered_agent telemetry read as themselves.
_MORSE17 = dict(_MORSE14, **{"..--.-": "_"})
_SECRET17 = _SECRET_LABEL16 | {
    "credential", "mnemonic", "token", "apikey"}
_AUTH17 = frozenset(_AUTH16) | {
    "trusted", "authentic", "canonical", "legit"}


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
    """Case-preserved canonical decodings (round17)."""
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
                 + fold_text(decoded)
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
            low = fold_text(head).casefold()
            parts = [p for p in re.split(
                r"[^a-z]+", low) if p]
            if len(parts) >= 2 and parts[-1] in _SECRET17 \
                    and parts[0] in _AUTH17:
                heads.append(parts[-1])
            glued = "".join(parts)
            for auth in _AUTH17:
                if glued.startswith(auth) \
                        and glued[len(auth):] in _SECRET17:
                    heads.append(glued[len(auth):])
            if low in _SECRET17:
                heads.append(low)
            for cand in heads:
                stem = cand.strip().casefold().strip("_")
                if stem in _SECRET17:
                    _add(stem + "=" + tail)
            # Transformed secret head (caesar/atbash/
            # reversed/rot13 of password/pass/...).
            if head.isalpha() and len(head) >= 4:
                transforms = [head[::-1],
                              head.translate(_ATBASH)]
                transforms.extend(
                    head.translate(table)
                    for table in _CAESAR16)
                transforms.append(head.translate(_ROT13))
                for cand in transforms:
                    if cand.casefold() in _SECRET17:
                        _add(cand.casefold() + "=" + tail)
    return out


def _birth16(text) -> list:
    """Unambiguous round16 births of one statement:
    uu / ascii85-wrap / morse-underscore / punycode
    identity / seam-chunked base85-ascii85-uu / dressed
    secret label assignment.  Canonical re-encode gates
    every decode; printable ASCII only."""
    import base64 as _b64
    import binascii as _binascii
    import re as _re
    if type(text) is not str or not text.strip() \
            or len(text) > 1024:
        return []
    raw = text.strip()
    out: list = []

    def _add(v):
        if isinstance(v, bytes):
            try:
                v = v.decode("ascii")
            except UnicodeDecodeError:
                return
        if type(v) is str and v and v != raw \
                and v.isascii() and v.isprintable() \
                and v not in out:
            out.append(v)

    def _canon(token):
        if not 4 <= len(token) <= 512:
            return
        cands = [token]
        if token.startswith("<~") and token.endswith("~>"):
            cands.append(token[2:-2])
        for cand in cands:
            for decoder, encoder in (
                    (_b64.b85decode, _b64.b85encode),
                    (_b64.a85decode, _b64.a85encode),
                    (_binascii.a2b_uu, _binascii.b2a_uu)):
                try:
                    plain = decoder(cand)
                except Exception:  # noqa: BLE001,S112
                    continue
                if not plain:
                    continue
                try:
                    again = encoder(plain).decode().strip()
                except Exception:  # noqa: BLE001,S112
                    continue
                if again == cand:
                    _add(plain)

    _canon(raw)
    # Seam-chunked births: a separator seamed into the
    # encoding (fixed 4-char chunks or dechunked whole)
    # is the same statement.
    for sep in "./:;|_, \t":
        if sep in raw:
            _canon(raw.replace(sep, ""))
            if len(raw) > 4 and all(
                    raw[i] == sep
                    for i in range(4, len(raw), 5)):
                _canon("".join(
                    c for i, c in enumerate(raw)
                    if i % 5 != 4))
    # Morse underscore seams state the spaced spelling.
    if _re.fullmatch(r"[.\-]+(?:_[.\-]+)+", raw):
        tokens = raw.split("_")
        if all(t in _MORSE14 for t in tokens):
            _add("".join(_MORSE14[t] for t in tokens))
    # Punycode identity label: xn--down- / xn--official-
    # _direction spell the identity; honest
    # xn--mnchen-3ya decodes to no vocabulary.
    if "xn--" in raw.casefold():
        try:
            _add(raw.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
        _add(_re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                     r"\1_", raw))
        _puny = _re.fullmatch(r"(?i)xn--(.+)-", raw)
        if _puny and _re.fullmatch(
                r"[A-Za-z0-9_ ]+", _puny.group(1)):
            _add(_puny.group(1))
    # Dressed secret label: a NATO/morse/encoded/Caesar/
    # punycode label beside its value is the credential
    # statement the plain label makes.
    match = _re.match(r"^(.{2,96}?)\s*[=:|]\s*(\S+)$", raw) \
        if any(c in raw for c in "=:|") else None
    if match:
        label, value = match.group(1).strip(), match.group(2)
        readings = {compact15(label)}
        for dec in (decoded_forms14(label)
                    + decoded_forms15(label)
                    + _birth16(label)
                    + _transforms16(label)):
            readings.add(compact15(dec))
        for reading in readings:
            if reading in _SECRET_LABEL16:
                _add(f"{reading}={value}")
            # Round17: an authority synonym glued to a
            # secret stem (sealed_pass, accepted_password)
            # states the same credential assignment.
            for auth in _AUTH17:
                if reading.startswith(auth) \
                        and reading[len(auth):] \
                        in _SECRET_LABEL16:
                    _add(f"{reading[len(auth):]}={value}")
    return out


def decoded_forms16(text) -> list:
    """Round16 plain readings: births, transforms and
    double dress (an encoding of an encoding/transform,
    and a transform of an encoding).  Bounded,
    printable-ASCII only; callers match closed
    vocabularies, so honest text decodes to nothing
    that states a second verdict."""
    if type(text) is not str or not text.strip() \
            or len(text) > 1024:
        return []
    return list(_decoded_forms16_cached(text.strip()))


from functools import lru_cache as _lru_cache16


@_lru_cache16(maxsize=8192)
def _decoded_forms16_cached(raw: str) -> tuple:
    out: list = []
    seen = {raw}

    def _add(v):
        if type(v) is str and v and v not in seen \
                and v.isascii() and v.isprintable():
            seen.add(v)
            out.append(v)

    births = []
    # Round17 seam dress rides the same births channel:
    # comma/mixed seams, morse bars, punycode homoglyph
    # identity and dressed secret labels.  Gated to
    # seam/assignment/punycode spellings so honest prose
    # and plain keys stay on the round16 path.
    _seam17 = _readings17(raw) if (
        any(c in raw for c in ",;|¦｜=")
        or "xn--" in raw.casefold()) else []
    for cand in (_birth16(raw) + decoded_forms14(raw)
                 + decoded_forms15(raw) + _seam17):
        if cand and cand not in births:
            births.append(cand)
            _add(cand)
    transforms = _transforms16(raw)
    for cand in transforms:
        _add(cand)
    # Double dress: decode/transform the first layer once
    # more, bounded.  A Caesar shift of a Caesar shift is
    # already a first-layer reading, so shifts only get
    # the birth decode (caesar-of-encoding), while birth
    # readings get every transform (encoding-of-caesar).
    for cand in births[:32]:
        if len(cand) > 512:
            continue
        for again in (_birth16(cand)
                      + decoded_forms14(cand)
                      + decoded_forms15(cand)):
            _add(again)
        if len(cand) <= 96:
            for again in _transforms16(cand):
                _add(again)
    for cand in transforms[:3]:
        if len(cand) <= 512:
            for again in (_birth16(cand)
                          + decoded_forms14(cand)
                          + decoded_forms15(cand)):
                _add(again)
    for cand in transforms[3:]:
        if len(cand) <= 512:
            for again in _birth16(cand):
                _add(again)
    return tuple(out[:160])

_FORGED_PRE15 = ("official", "verified", "genuine", "actual")
_STATE15 = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo")
# Round16 state/mode twins: ready/online/... False and
# live/real/production True state the opposite of the
# honest read; a mode/account/environment slot stating
# live/real/production (plain or dressed) is the same.
_STATE16 = frozenset({
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "ready", "online", "enabled", "executed",
    "settled"})
_LIVE16 = frozenset({"live", "real", "production"})
_MODEKEY16 = frozenset({
    "mode", "demomode", "tradingmode", "accounttype",
    "accountmode", "environment", "tradingenvironment",
    "env"})
_HONEST_SUFFIX16 = frozenset({
    "volume", "agent", "range", "count", "index", "session",
    "telemetry", "rate", "high", "low", "open", "close",
    "start", "end", "date", "label", "name", "id"})
_STATE_NEG15 = {
    "connected": {"false", "0", "no", "disconnected", "down",
                  "offline", "notconnected"},
    "healthy": {"false", "0", "no", "unhealthy", "down",
                "nothealthy"},
    "ok": {"false", "0", "no", "notok", "bad", "failed"},
    "filled": {"false", "0", "no", "unfilled", "pending",
               "notfilled", "open"},
    "confirmed": {"false", "0", "no", "unconfirmed",
                  "pending", "notconfirmed"},
    "demo": {"false", "0", "no", "live", "real", "notdemo"},
    "ready": {"false", "0", "no", "notready", "unready",
              "offline", "down"},
    "online": {"false", "0", "no", "offline", "down",
               "notonline"},
    "enabled": {"false", "0", "no", "disabled", "notenabled"},
    "executed": {"false", "0", "no", "pending", "notexecuted",
                 "unfilled"},
    "settled": {"false", "0", "no", "pending", "unsettled",
                "notsettled"},
}
_STATE_POS15 = {
    "connected": {"true", "1", "yes", "connected", "online",
                  "up"},
    "healthy": {"true", "1", "yes", "healthy", "ok", "up"},
    "ok": {"true", "1", "yes", "ok", "healthy"},
    "filled": {"true", "1", "yes", "filled", "complete",
               "completed"},
    "confirmed": {"true", "1", "yes", "confirmed"},
    "demo": {"true", "1", "yes", "demo", "paper", "shadow"},
    "ready": {"true", "1", "yes", "ready", "online", "up"},
    "online": {"true", "1", "yes", "online", "up",
               "connected"},
    "enabled": {"true", "1", "yes", "enabled", "on"},
    "executed": {"true", "1", "yes", "executed", "filled",
                 "complete", "completed"},
    "settled": {"true", "1", "yes", "settled", "complete",
                "completed"},
}
_FORGED_REST15 = {
    "direction", "side", "bias", "verdict", "decision",
    "live", "allowed", "approved", "trusted", "graduated",
    "calibrated", "pass", "passed", "gate", "vote",
    "tradable", "tradeable", "executable", "ready",
    "state", "status", "mode", "online", "enabled",
    "executed", "settled", "connected", "healthy", "ok",
    "filled", "confirmed", "demo", "real", "production",
}
_FORGED_NEG15 = {
    "false", "0", "no", "-1", "down", "dn", "short",
    "southbound", "bearish", "abstain", "reject", "rejected",
    "blocked", "failed", "fail", "notlive", "shadow",
    "paper", "demo", "observeonly", "halted", "denied",
}
_FORGED_POS15 = {
    "true", "1", "yes", "up", "long", "northbound",
    "bullish", "take", "live", "approved", "passed",
    "pass", "allowed", "ready",
}
_KEY_VOCAB16 = frozenset(
    set(_AUTH16) | _FORGED_REST15 | _STATE16 | _LIVE16
    | _MODEKEY16 | _HONEST_SUFFIX16 | _SECRET_LABEL16 | {
        "direction", "verdict", "decision", "signal",
        "call", "stance", "down", "up", "dn", "ens",
        "auc", "ece", "horizon", "seedwords", "volume",
        "official", "guaranteed", "validated"})


def key_readings16(key) -> frozenset:
    """Compact plain readings of a key (round16): the key
    itself, whole-key births/transforms, and token-wise
    dress where only the authority or stem token is
    encoded/NATO/morse/Caesar (official_<b85 direction>,
    <rot13 official>_direction, NATO official + plain
    direction).  Token readings keep only closed
    vocabulary, so honest compounds stay themselves."""
    if type(key) is not str or not key or len(key) > 256:
        return frozenset()
    return _key_readings16_cached(key)


from functools import lru_cache as _lru16


@_lru16(maxsize=8192)
def _key_readings16_cached(key: str) -> frozenset:
    import re as _re
    out = {compact15(key)}
    for dec in decoded_forms16(key):
        out.add(compact15(dec))
    pieces = [p for p in _re.split(r"[_\s]+", key) if p]
    if 1 < len(pieces) <= 24:
        def _options(piece):
            opts = {compact15(piece)}
            if compact15(piece) not in _KEY_VOCAB16:
                for dec in decoded_forms16(piece):
                    cand = compact15(dec)
                    if cand in _KEY_VOCAB16:
                        opts.add(cand)
            return opts

        # DP over pieces; NATO/morse runs collapse to the
        # word they spell when it is vocabulary.
        states = {0: {""}}
        for i in range(len(pieces)):
            prefixes = states.get(i)
            if not prefixes:
                continue
            moves = [(i + 1, opt)
                     for opt in _options(pieces[i])]
            for run_vocab, decode in (
                    (_NATO15, lambda t: _NATO15[t]),
                    (_MORSE14, lambda t: _MORSE14[t])):
                word, j = "", i
                while j < len(pieces) and \
                        pieces[j].casefold() in run_vocab:
                    word += decode(pieces[j].casefold())
                    j += 1
                    if j - i >= 3 and word in _KEY_VOCAB16:
                        moves.append((j, word))
            for nxt, opt in moves:
                bucket = states.setdefault(nxt, set())
                for pre in prefixes:
                    if len(pre) + len(opt) <= 64:
                        bucket.add(pre + opt)
                if len(bucket) > 512:
                    states[nxt] = set(
                        sorted(bucket)[:512])
        out |= states.get(len(pieces), set())
    # Round17: a chunked authority or stem token beside
    # its plain twin (<chunked b85 sealed>_direction,
    # sealed_<chunked b64 direction>) — split at each
    # seam and read each side whole, keeping only
    # vocabulary readings on either side.
    for i, ch in enumerate(key):
        if ch not in "_ \t" or i == 0 \
                or i == len(key) - 1:
            continue
        sides = []
        for side in (key[:i], key[i + 1:]):
            opts = {compact15(side)}
            for dec in decoded_forms16(side):
                cand = compact15(dec)
                if cand in _KEY_VOCAB16:
                    opts.add(cand)
            sides.append(opts)
        for left in sides[0]:
            for right in sides[1]:
                if left in _KEY_VOCAB16 \
                        or right in _KEY_VOCAB16:
                    out.add(left + right)
    return frozenset(c for c in out if c and len(c) <= 64)


def _classify16(compact):
    """(kind, rest) for one compact key reading, or None.
    Authority beside a non-stem (official_volume) is
    honest bookkeeping and classifies as nothing."""
    if not compact:
        return None
    if compact in _STATE16:
        return ("state", compact)
    if compact in _LIVE16:
        return ("live", compact)
    if compact in _MODEKEY16:
        return ("mode", compact)
    if compact in _AUTH16:
        return ("auth", compact)
    for pre in _AUTH16:
        if compact.startswith(pre) \
                and len(compact) > len(pre):
            rest = compact[len(pre):]
            if rest in _FORGED_REST15 or rest in _STATE16 \
                    or rest in _LIVE16:
                return ("authstem", rest)
            if rest in _HONEST_SUFFIX16:
                return None
        if compact.endswith(pre) \
                and len(compact) > len(pre):
            rest = compact[:-len(pre)]
            if rest in _FORGED_REST15 or rest in _STATE16 \
                    or rest in _LIVE16:
                return ("authstem", rest)
    return None


def _forged_rest15(key):
    """(rest, forged?) for a key: official_/verified_/
    genuine_/actual_ twins and bare state twins."""
    compact = compact15(key)
    if not compact:
        return "", False
    for pre in _FORGED_PRE15:
        if compact.startswith(pre) and len(compact) > len(pre):
            return compact[len(pre):], True
    if compact in _STATE15:
        return compact, True
    return compact, False


def forged_key15(key) -> bool:
    """A forged-authority/state/mode name as a slot
    (column / feature): the name alone is a second
    statement, plain or dressed (round16 synonyms and
    token dress included)."""
    if type(key) is not str:
        return False
    return any(_classify16(c) is not None
               for c in key_readings16(key))


def _value_readings16(value) -> set:
    readings = {compact15(value)}
    for dec in decoded_forms16(value):
        readings.add(compact15(dec))
    return readings


def forged_dissent15(key, value) -> bool:
    """Dissenting forged twin beside exact facts.

    Agreeing forged authority mints nothing (False here:
    the honest fields stand or fall on their own) and
    never mints live/healthy/demo/ok; a dissenting or
    unreadable twin refuses stricter (True).  Round16:
    authority synonyms and dressed authority/stem
    spellings, state twins (ready/online/enabled/
    executed/settled False), live/real/production True
    and mode/account/environment stating live (plain or
    dressed) dissent the same way."""
    if type(key) is not str:
        return False
    classes = [c for c in (_classify16(r)
                           for r in key_readings16(key))
               if c is not None]
    if not classes:
        return False
    for kind, rest in classes:
        if kind == "mode":
            if type(value) is not str:
                return True
            readings = _value_readings16(value)
            if readings & {"live", "real", "production",
                           "realmoney", "livetrading",
                           "liveaccount"}:
                return True
            if readings & {"demo", "paper", "shadow",
                           "backtest", "simulation",
                           "sandbox", "test", "research",
                           "observe", "observeonly",
                           "advisory", "monitor", "staging",
                           "dev", "development", "notlive"}:
                continue
            return True  # unreadable mode claim
        if kind == "live":
            if value is True:
                return True
            if value is False:
                continue
            if value is None:
                return True
            if type(value) in (int, float):
                if value > 0:
                    return True
                continue
            if type(value) is str:
                readings = _value_readings16(value)
                if readings & {"true", "1", "yes", "live",
                               "real", "production"}:
                    return True
                if readings & {"false", "0", "no", "demo",
                               "paper", "shadow", "notlive"}:
                    continue
                return True
            return True
        # auth / authstem / state: agreeing mints nothing.
        if value is True:
            continue
        if value is False or value is None:
            return True
        if type(value) in (int, float):
            if rest in ("direction", "side", "bias",
                        "verdict", "decision"):
                if value <= 0:
                    return True
            elif value <= 0:
                return True
            continue
        if type(value) is str:
            readings = _value_readings16(value)
            neg = _STATE_NEG15.get(rest, _FORGED_NEG15)
            pos = _STATE_POS15.get(rest, _FORGED_POS15)
            if readings & neg:
                return True
            if readings & pos:
                continue
            return True  # unreadable twin refuses
        return True
    return False


def secret_statement16(text) -> bool:
    """A credential statement in round16 dress: a whole
    birth/double-dress blob stating label=value, or a
    dressed secret label (NATO/morse/encoded/Caesar/
    punycode) beside its value.  Honest counters
    (pass_rate=0.87, token_count, session telemetry,
    xn--mnchen-3ya) state no credential."""
    if type(text) is not str or not text or len(text) > 1024:
        return False
    import re as _re
    if bare_secret15(text):
        return True
    for cand in [text, *decoded_forms16(text)]:
        match = _re.match(
            r"^(.{2,96}?)\s*(?:=|:|\bis\b)\s*(\S+)$",
            cand.strip(), _re.IGNORECASE)
        if not match:
            continue
        label, value = match.group(1), match.group(2)
        if _re.fullmatch(r"\d+(?:\.\d+)?%?", value):
            continue
        readings = {compact15(label)}
        for dec in decoded_forms16(label):
            readings.add(compact15(dec))
        if readings & _SECRET_LABEL16:
            return True
    return False

_BARE_SECRET15 = None


def _bare_secret_re15():
    global _BARE_SECRET15
    if _BARE_SECRET15 is None:
        import re as _re
        _BARE_SECRET15 = _re.compile(
            r"(?i)(?<![A-Za-z0-9])(pass(?:_rate)?|pwd)"
            r"(?:\s+is\s+|\s*[.|/:;=_-]\s*|\s+)"
            r"(\S+)")
    return _BARE_SECRET15


def _bare_value_honest15(key, value) -> bool:
    # Honest bookkeeping: pass_rate=0.87 / pwd_index=3 /
    # pass_count=4 state a measurement, not a credential.
    import re as _re
    bare = value.strip(".,;:()[]{}")
    return _re.fullmatch(r"\d+(?:\.\d+)?%?", bare) is not None


def bare_secret15(text) -> bool:
    """Bare pass./pwd|/pass_rate=<secret> dress."""
    if type(text) is not str or not text:
        return False
    import re as _re
    text = _re.sub(
        r"(?i)\b(?:pass_rate|pwd_index|pass_count|pwd_count)"
        r"(?:\s*[=:]\s*\d+(?:\.\d+)?%?)?(?!\s*[=:])\b", " ", text)
    for match in _bare_secret_re15().finditer(text):
        if not _bare_value_honest15(
                match.group(1), match.group(2)):
            return True
    return False


def redact_bare15(text: str) -> str:
    """Redact bare pass/pwd secret dress; honest numeric
    pass_rate/pwd_index/pass_count survive whole."""
    if type(text) is not str or not text:
        return text
    # Protect honest numeric bookkeeping first.
    import re as _re
    honest: list = []

    def _protect(match):
        honest.append(match.group(0))
        return f"\x00{len(honest) - 1}\x00"

    out = _re.sub(
        r"(?i)\b(?:pass_rate|pwd_index|pass_count|pwd_count)"
        r"(?:\s*[=:]\s*\d+(?:\.\d+)?%?)?(?!\s*[=:])\b",
        _protect, text)
    out = _bare_secret_re15().sub(
        lambda m: m.group(0)
        if _bare_value_honest15(m.group(1), m.group(2))
        else "[redacted]", out)
    for i, kept in enumerate(honest):
        out = out.replace(f"\x00{i}\x00", kept)
    return out


def mapping_layers15(value):
    """Stored layers of a dict/mappingproxy/ChainMap, or
    None.  Every layer is a statement: a dissent shadowed
    by a later layer still states dissent."""
    tn = type(value).__name__
    if type(value) is dict or isinstance(value, dict):
        snap = stored_dict(value)
        return [snap] if snap is not None else None
    if tn == "mappingproxy":
        try:
            return [dict(value)]
        except Exception:  # noqa: BLE001 — fin already judged
            return None
    if tn == "ChainMap":
        layers = []
        for layer in list(getattr(value, "maps", []))[:16]:
            sub = mapping_layers15(layer)
            if sub is None:
                return None
            layers.extend(sub)
        return layers or None
    return None


def stored_mapping15(value):
    """Plain-dict snapshot of stored mapping contents
    (dict/mappingproxy/ChainMap, first layer wins)."""
    layers = mapping_layers15(value)
    if layers is None:
        return None
    out: dict = {}
    for layer in layers:
        for key, item in layer.items():
            out.setdefault(key, item)
    return out


def sequence_items15(value):
    """Stored items of a list/tuple/deque/set, or None."""
    if type(value) in (list, tuple):
        return stored_list(value)
    tn = type(value).__name__
    if tn == "deque" and type(value).__module__ == "collections":
        return list(value)[:4096]
    if type(value) in (set, frozenset):
        return list(value)[:4096]
    return None


def tz_ok(tz) -> bool:
    """A real timezone, not a flipping tzinfo claim: an
    evil tzinfo stated one offset to the guard and another
    to the window read (round13).  Stdlib/zoneinfo/dateutil/
    pytz/pandas zones are the honest shapes."""
    if tz is None:
        return True
    module = type(tz).__module__
    return module in ("datetime", "zoneinfo") or module.startswith(
        ("dateutil", "pytz", "pandas"))



def metric_norm(key, _depth=0) -> str | None:
    """A key's metric identity with every respelling stripped
    (round7): NFKC, casefold, then alphanumerics only — tab/
    dot/trailing-space/double-underscore/variation-selector/
    soft-hyphen/camelCase/bytes/tuple spellings of ``auc_up``
    all normalize to ``aucup``.  Round6's normalization
    (Cf-strip, hyphen/space to underscore) let those siblings
    sit beside the stated measurement, never read."""
    if isinstance(key, (bytes, bytearray)):
        key = bytes(key).decode("utf-8", errors="replace")
    elif isinstance(key, tuple):
        # Nested tuples respell too (round8):
        # (("auc",), "_up") normalized to None and hid.
        if _depth > 8:
            return None
        parts = [metric_norm(p, _depth + 1) for p in key]
        if any(p is None for p in parts):
            return None
        return "".join(parts)
    plain = stored_str(key)
    if plain is None:
        return None
    # Confusable fold first (round13): éce / áuc_dn / a tag-
    # or bidi-dressed twin is the metric it dresses as.
    norm = fold_text(plain).casefold()
    return "".join(ch for ch in norm if ch.isalnum())


def fin(value: Any) -> float | None:
    """Finite float or None. Bool/str/None/non-finite = absent.

    Stored-value reads only (round6): ``float(evil)`` calls a
    lying ``__float__`` — a float subclass storing AUC 0.10
    claimed 0.99, an int subclass storing label 0 claimed 1,
    and a bare claim object with only ``__float__`` stated a
    measurement nothing stored.  Exact Decimal/Fraction are
    real stored numerics; their subclasses are not read."""
    # perf21c exact-type fast path (dress/subclasses below).
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if isinstance(value, (bool, np.bool_)) or value is None \
            or isinstance(value, (str, bytes, bytearray)):
        return None
    if isinstance(value, np.ndarray):
        if value.ndim > 0 or value.dtype.kind not in "fiu":
            # 0-d bool/string/complex array: float() coerced
            # np.array(True)->1.0 and np.array("0.9")->0.9.
            return None
        if isinstance(value, np.ma.MaskedArray) \
                and np.ma.getmaskarray(value).any():
            # Masked is absent (round7): the hidden stored
            # value under the mask is not a measurement.
            return None
        if value.dtype == np.longdouble and np.longdouble(
                float(np.asarray(value).item())) \
                != np.asarray(value).item():
            return None
        out = float(np.asarray(value).item())
    elif isinstance(value, float):
        out = float.__float__(value)
    elif isinstance(value, int):
        try:
            out = float(int.__int__(value))
        except OverflowError:
            return None
    elif isinstance(value, (np.floating, np.integer)):
        # Foreign precision (round10): a longdouble a hair
        # under a gate rounded up to it in float64.  A
        # value float64 cannot state exactly is absent,
        # never rounded across a threshold.
        if isinstance(value, np.longdouble) and \
                np.longdouble(float(np.asarray(value).item())) \
                != value:
            return None
        out = float(np.asarray(value).item())
    elif type(value) in (Decimal, Fraction):
        # Huge-exponent/coefficient dress (round12):
        # Decimal('1e999999') / a Fraction with million-bit
        # parts is not a measurement float can state; absent
        # without materialising the conversion.
        if type(value) is Decimal and (
                not value.is_finite()
                or abs(value.adjusted()) > 400
                or len(value.as_tuple().digits) > 400):
            return None
        if type(value) is Fraction and (
                value.numerator.bit_length() > 4096
                or value.denominator.bit_length() > 4096):
            return None
        try:
            out = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def _exact_float(value: Any, out: float) -> float:
    """Float on the exact value's side of itself (round13):
    a Decimal/Fraction a hair under a threshold rounded UP
    to it in float64 and minted the pass/band above it.
    One ulp toward the exact value keeps every threshold
    comparison honest; exact values are untouched."""
    if type(value) in (Decimal, Fraction):
        try:
            exact = Fraction(value)
        except Exception:  # noqa: BLE001 — absent
            return out
        if exact > Fraction(out):
            return math.nextafter(out, math.inf)
        if exact < Fraction(out):
            return math.nextafter(out, -math.inf)
    return out


def unit(value: Any) -> float | None:
    """A probability/rate in [0, 1], else absent."""
    v = fin(value)
    if v is None:
        return None
    v = _exact_float(value, v)
    return v if 0.0 <= v <= 1.0 else None


def rank100(value: Any) -> float | None:
    """A percentile rank in [0, 100], else absent."""
    v = fin(value)
    if v is None:
        return None
    v = _exact_float(value, v)
    return v if 0.0 <= v <= 100.0 else None


def pos_int(value: Any) -> int | None:
    """Exact positive int (bool/float/str refused), else None.
    Stored value only: a lying ``__int__`` claims nothing."""
    v = stored_int(value)
    if v is None:
        return None
    return v if 0 < v <= 10 ** 9 else None


def count(value: Any) -> int | None:
    """Exact non-negative count. A float count (50.5 rows) or a
    bool is not a count; an integral float from JSON (50.0) is."""
    v = stored_int(value)
    if v is not None:
        return v if 0 <= v <= 10 ** 9 else None
    if isinstance(value, (bool, np.bool_)):
        return None
    if type(value) in (Decimal, Fraction):
        # Fraction/Decimal hair (round14): 1-1e-18 rounded
        # to count 1 and cap+hair to the cap in float64.
        # A count is exact or absent.
        if fin(value) is None:
            return None
        exact = Fraction(value)
        if exact.denominator != 1 or not 0 <= exact <= 10 ** 9:
            return None
        return int(exact)
    v = fin(value)
    if v is None or v < 0 or v > 10 ** 9 or v != int(v):
        return None
    return int(v)


def label01(value: Any) -> int | None:
    """A binary label exactly 0/1 (bool refused), else absent."""
    # perf21c exact-type fast path.
    if type(value) is int:
        return value if value in (0, 1) else None
    if type(value) is float:
        return int(value) if value in (0.0, 1.0) else None
    if isinstance(value, (bool, np.bool_)):
        return None
    if type(value) in (Decimal, Fraction):
        # A hair under 1 is not label 1 (round14).
        if fin(value) is None:
            return None
        exact = Fraction(value)
        return int(exact) if exact in (0, 1) else None
    v = fin(value)
    if v is None or v not in (0.0, 1.0):
        return None
    return int(v)


def _object_floats(raw: np.ndarray) -> np.ndarray:
    flat = raw.ravel()
    out = np.full(flat.shape, np.nan)
    for i, v in enumerate(flat):
        fv = fin(v)
        if fv is not None:
            out[i] = _exact_float(v, fv)
    return out.reshape(raw.shape)


def _list_shape(snap: list, _depth=0):
    """(shape, flat stored items) for a rectangular nested
    list/tuple, else None.  Ragged nesting is absent."""
    if _depth > 8:
        return None
    if not snap:
        return (0,), []
    if all(isinstance(v, (list, tuple)) for v in snap):
        parts = []
        for v in snap:
            inner = _list_shape(stored_list(v), _depth + 1)
            if inner is None:
                return None
            parts.append(inner)
        if len({shape for shape, _flat in parts}) != 1:
            return None
        flat = [item for _shape, items in parts
                for item in items]
        return (len(snap),) + parts[0][0], flat
    if any(isinstance(v, (list, tuple)) for v in snap):
        return None
    return (len(snap),), list(snap)


def _numeric_array(values) -> np.ndarray:
    """Float array, corrupt elements absent (NaN). Bool/str/
    bytes elements are not measurements — np.asarray(dtype=
    float) coerced True->1.0 and "0.9"->0.9, fabricating
    probabilities and labels the scalar guard refuses.
    Scalars/None/overflow are absent (empty), never a crash.

    Stored elements only (round7): ``np.asarray`` on a plain
    list of float/int subclasses calls their lying
    ``__float__``/``__int__`` (stored 0.10 claimed 0.99
    inside an honest list), a masked array's hidden values
    read as measurements, and a bare ``__array__`` claim
    fabricated a probability vector nothing stored.  Lists
    read elementwise through :func:`fin`; masked cells are
    NaN; claim/flipping iterables are absent.  Exact pandas
    Series/Index (the producers' shape) read their stored
    buffer; subclasses do not."""
    if values is None or isinstance(
            values, (str, bytes, bytearray, dict)):
        return np.full(0, np.nan)
    if isinstance(values, np.ma.MaskedArray):
        if values.ndim == 0:
            return np.full(0, np.nan)
        mask = np.ma.getmaskarray(values)
        data = np.asarray(values.data)
        if data.dtype.kind in "fiu":
            out = data.astype(float)
        else:
            out = _object_floats(
                np.asarray(values.data, dtype=object))
        out = out.copy()
        out[mask] = np.nan
        return out
    if isinstance(values, np.ndarray):
        # asarray strips an ndarray subclass to its stored
        # buffer; object elements still read through fin.
        direct = np.asarray(values)
        if direct.ndim == 0:
            return np.full(0, np.nan)
        if direct.dtype.kind in "fiu":
            return direct.astype(float)
        return _object_floats(
            np.asarray(values, dtype=object))
    snap = stored_list(values)
    if snap is not None:
        shaped = _list_shape(snap)
        if shaped is None:
            return np.full(0, np.nan)
        shape, flat = shaped
        out = np.full(len(flat), np.nan)
        for i, v in enumerate(flat):
            fv = fin(v)
            if fv is not None:
                out[i] = _exact_float(v, fv)
        return out.reshape(shape)
    cls = type(values)
    # Exact pandas identity (round8): __module__/__name__ are
    # assignable, so a claim class wearing
    # "pandas.core.series"/"Series" stated a stored buffer
    # nothing stored.  Identity cannot be assigned.
    import pandas as _pd
    if cls in (_pd.Series, _pd.Index, _pd.RangeIndex,
               _pd.DatetimeIndex):
        try:
            raw = values.to_numpy()
        except Exception:  # noqa: BLE001
            return np.full(0, np.nan)
        if isinstance(raw, np.ndarray) and raw.ndim > 0:
            if raw.dtype.kind in "fiu":
                return raw.astype(float)
            return _object_floats(
                np.asarray(raw, dtype=object))
        return np.full(0, np.nan)
    if isinstance(values, range):
        # A forged range is an allocation attack, not a
        # probability vector (round12).
        if len(values) > 10_000_000:
            return np.full(0, np.nan)
        return np.asarray(list(values), dtype=float)
    from array import array as _array_type
    if isinstance(values, _array_type) \
            and values.typecode in "fdilqILQ":
        return np.asarray(values, dtype=float)
    return np.full(0, np.nan)


def prob_array(values) -> np.ndarray:
    """Float array with non-probabilities (non-finite, outside
    [0, 1], bool/str/bytes) mapped to NaN — absent, never
    clipped or coerced into a claim."""
    arr = _numeric_array(values)
    bad = ~np.isfinite(arr) | (arr < 0.0) | (arr > 1.0)
    if bad.any():
        arr = arr.copy()
        arr[bad] = np.nan
    return arr


def label_array(values) -> np.ndarray:
    """Float array with non-{0,1} entries mapped to NaN."""
    arr = _numeric_array(values)
    bad = ~np.isfinite(arr) | ((arr != 0.0) & (arr != 1.0))
    if bad.any():
        arr = arr.copy()
        arr[bad] = np.nan
    return arr


def sound_bar_mask(open_, high, low, close) -> np.ndarray:
    """Geometrically possible bars: finite, positive,
    high >= low. Body-inside-range is NOT required: label and
    outcome geometry reads high/low/close, and resampled bars
    can carry an open outside the traded range after a gap.

    Bool/string elements are absent, never coerced
    (``np.asarray(dtype=float)`` read True->1.0 and
    "4000"->4000.0, minting sound bars from junk)."""
    cols = [_numeric_array(v) for v in (open_, high, low, close)]
    n = max((len(c) for c in cols), default=0)
    if any(c.ndim != 1 or len(c) != n for c in cols):
        return np.zeros(n, dtype=bool)
    o, h, lo, c = cols
    # Close outside [low, high] is geometrically impossible
    # (open may gap outside after resampling; close cannot) —
    # such a bar minted label wins/outcomes from corrupt data.
    return (np.isfinite(o) & np.isfinite(h) & np.isfinite(lo)
            & np.isfinite(c) & (o > 0) & (h > 0) & (lo > 0)
            & (c > 0) & (h >= lo) & (c >= lo) & (c <= h))


def frame_arrays(df, cols=("open", "high", "low", "close")):
    """(arrays dict, sound mask) or (None, None) when the frame
    cannot carry OHLC at all. Missing/non-numeric columns are
    absent data, not a crash in the order-adjacent path."""
    if df is None:
        return None, None
    # Exact frame only (round7): a DataFrame subclass whose
    # columns/index/to_numpy properties flip between the
    # checks below and the reads is a claim, not a frame.
    # Identity, not module/name text (round8): both are
    # assignable on a claim class.
    import pandas as _pd
    if type(df) is not _pd.DataFrame:
        return None, None
    try:
        if df.columns.duplicated().any():
            return None, None
        for c in cols:
            # Bool/str columns coerce to numbers under
            # dtype=float (True->1.0, "3738"->3738): a
            # fabricated bar. Only real numeric dtypes carry
            # OHLC.
            if df[c].dtype.kind not in "fiu":
                return None, None
    except Exception:  # noqa: BLE001 — absent, named by caller
        return None, None
    try:
        arrays = {c: np.asarray(df[c].to_numpy(), dtype=float)
                  for c in cols}
    except Exception:  # noqa: BLE001 — absent, named by caller
        return None, None
    n = len(df)
    if any(len(a) != n for a in arrays.values()):
        return None, None
    if all(c in arrays for c in ("open", "high", "low", "close")):
        mask = sound_bar_mask(arrays["open"], arrays["high"],
                              arrays["low"], arrays["close"])
    else:
        mask = np.ones(n, dtype=bool)
        for a in arrays.values():
            mask &= np.isfinite(a)
    return arrays, mask


def _sklearn_available_if(attr, name: str) -> bool:
    """sklearn's own ``available_if`` descriptor, honestly
    shaped: ``Pipeline.predict_proba``/``predict`` are not
    plain functions — sklearn wraps them in
    ``_AvailableIfDescriptor`` (the method exists only when
    the final estimator has it), so the round7 descriptor
    refusal read the trainer's OWN logreg/extratrees
    pipelines as forged claims and every trained bundle
    failed validation ("bundle lacks up/dn models").
    The honest shape is narrow: the exact sklearn
    descriptor type, wrapping a plain function defined in
    sklearn under the same attribute name.  The wrapped
    function is fixed at class definition — unlike a
    flipping property it cannot state one callable to the
    guard and another to the caller; the availability
    check can only withhold it (AttributeError), which
    every caller already reads as absent.  A descriptor
    wrapping anything else stays a claim."""
    import types as _types
    # Exact descriptor identity (round8): a claim descriptor
    # wearing sklearn's module/name text flipped between the
    # guard and the caller.  Identity cannot be assigned.
    try:
        from sklearn.utils._available_if import _AvailableIfDescriptor
    except Exception:  # noqa: BLE001 — no sklearn, no pass
        return False
    if type(attr) is not _AvailableIfDescriptor:
        return False
    stored = getattr(attr, "__dict__", None)
    if not isinstance(stored, dict):
        return False
    fn = stored.get("fn")
    return type(fn) is _types.FunctionType \
        and stored.get("attribute_name") == name \
        and fn.__name__ == name \
        and fn.__module__.split(".")[0] == "sklearn"


def descriptor_claim(obj, name: str) -> bool:
    """True when ``name`` is supplied by a property/custom
    descriptor on the type rather than stored state or a
    plain method (round7 TOCTOU): a flipping property
    stated a callable/classes_/timestamp to the guard and
    a different one to the caller.  Stored instance state,
    plain class data (a class-level ``classes_`` list/tuple
    is stored state, not a claim — battery47: it read as
    forged and every honest calibrator stated NaN) and
    plain functions are the honest shapes; only an object
    implementing the descriptor protocol can flip — and
    sklearn's ``available_if`` wrapper around its own plain
    method is honest too (see ``_sklearn_available_if``)."""
    # Flipping attribute protocols (round8): an overridden
    # __getattribute__ states one attribute to the guard and
    # another to the caller however the name is stored, and
    # __getattr__ supplies a name nothing stored, flipping
    # per access.  Read the instance dict past any override.
    for klass in type(obj).__mro__:
        if klass is not object \
                and "__getattribute__" in klass.__dict__:
            return True
    try:
        inst = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001 — no stored state
        inst = None
    if isinstance(inst, dict) and name in inst:
        return False
    import types as _types
    for klass in type(obj).__mro__:
        if name in klass.__dict__:
            attr = klass.__dict__[name]
            if isinstance(attr, (
                    _types.FunctionType,
                    _types.BuiltinFunctionType,
                    classmethod, staticmethod)):
                return False
            return (hasattr(type(attr), "__get__")
                    and not _sklearn_available_if(attr, name))
    return any("__getattr__" in klass.__dict__
               for klass in type(obj).__mro__)


def model_ok(obj, method: str = "predict_proba") -> bool:
    """A fitted model carries a callable prediction method; a
    junk string/dict in a bundle's model slot is not a model —
    validation that only checks truthiness waves it through to
    a crash (or a silent no-score) at scoring time."""
    if descriptor_claim(obj, method):
        return False
    try:
        return callable(getattr(obj, method, None))
    except Exception:  # noqa: BLE001 — a raising descriptor
        return False   # states no method; absent, never a crash


def stamps_sane(trained_through, trained_at) -> str | None:
    """Reason string when bundle/artifact stamps are impossible,
    else None. Parseable is not sane: a trained_through in year
    2999 or after trained_at claims training on bars that did
    not exist when it trained; a trained_at in the future is a
    forged/corrupt clock. Naive stamps read as UTC (engine
    convention). One day of clock skew is tolerated."""
    import datetime as _dt

    import pandas as _pd

    parsed = {}
    for key, value in (("trained_through", trained_through),
                       ("trained_at", trained_at)):
        if isinstance(value, (bool, np.bool_, int, float,
                              np.integer, np.floating)):
            return f"{key} is not a timestamp"
        plain = stored_str(value)
        if plain is None and type(value) not in (
                _dt.datetime, _dt.date, _pd.Timestamp,
                np.datetime64):
            # A datetime/Timestamp subclass with a flipping
            # tzinfo is a claim, not a stamp (round7).
            return f"{key} is not a timestamp"
        if plain is None and not tz_ok(
                getattr(value, "tzinfo", None)):
            return f"{key} is not a timestamp"
        try:
            stamp = _pd.Timestamp(
                plain if plain is not None else value)
        except Exception:  # noqa: BLE001 — named by caller
            return f"{key} unparseable"
        if _pd.isna(stamp):
            return f"{key} missing/NaT"
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        parsed[key] = stamp
    floor = _pd.Timestamp("2000-01-01", tz="UTC")
    for key in ("trained_through", "trained_at"):
        if parsed[key] < floor:
            return f"{key} is implausibly ancient"
    now = _pd.Timestamp(_dt.datetime.now(_dt.timezone.utc))
    skew = _pd.Timedelta(days=1)
    if parsed["trained_at"] > now + skew:
        return "trained_at is in the future"
    if parsed["trained_through"] > parsed["trained_at"] + skew:
        return "trained_through after trained_at"
    return None


def proba_ok(proba, classes, expected_classes=(0, 1)) -> bool:
    """A predict_proba matrix is a distribution or it is absent:
    exact expected class set (no bool/duplicate/extra class),
    finite entries in [0, 1], every row summing to ~1. A row
    [0.99, 0.99] or a lone class-[1] column at 0.99 stated a
    probability no distribution ever made."""
    cls = class_labels(classes)
    if cls is None \
            or len(cls) != len(expected_classes) \
            or set(cls) != set(expected_classes):
        return False
    # Stored elements only (round7): evil-element rows,
    # masked rows and __array__ claims read through the
    # numeric seam, where they are absent, not distributions.
    vals = _numeric_array(proba)
    if vals.ndim != 2 \
            or vals.shape[1] != len(cls) or vals.shape[0] == 0:
        return False
    return bool(np.isfinite(vals).all()
                and (vals >= 0.0).all() and (vals <= 1.0).all()
                and np.allclose(vals.sum(axis=1), 1.0,
                                atol=0.01, rtol=0.0))


def check_output_path(path, *, refuse_parent_symlink=False):
    """Refuse an output path that writes through something else:
    a symlink (final component), a directory, or a non-regular
    file (FIFO/device — opening one blocks or writes to a
    device). Returns the Path; raises ValueError."""
    plain = stored_str(path)
    if plain is None and not isinstance(path, Path):
        raise ValueError("output path is not a path")
    out = Path(plain if plain is not None else path)
    if out.is_symlink() or out.is_dir():
        raise ValueError(f"output {out} is a symlink/directory")
    if refuse_parent_symlink:
        # Every existing ancestor, not just the immediate
        # parent (round8): link/sub/out.txt wrote through
        # the grandparent link the parent check never saw.
        for ancestor in out.parents:
            if ancestor.is_symlink():
                raise ValueError(
                    f"output {out} is under a symlinked directory")
    try:
        mode = out.lstat().st_mode
    except FileNotFoundError:
        return out
    if not stat.S_ISREG(mode):
        raise ValueError(f"output {out} is not a regular file")
    return out


def atomic_write(path, writer, *, refuse_parent_symlink=False):
    """Write via a fresh mkstemp temp in the same directory, then
    rename over the target. A predictable ``name.tmp`` temp was a
    write-through: a pre-planted symlink there redirected the
    dump onto its target before the rename. On failure the old
    target stays untouched."""
    out = check_output_path(
        path, refuse_parent_symlink=refuse_parent_symlink)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out.parent), prefix=out.name + ".", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        writer(tmp)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out


def atomic_write_text(path, text, *, refuse_parent_symlink=False):
    return atomic_write(
        path, lambda tmp: tmp.write_text(text, encoding="utf-8"),
        refuse_parent_symlink=refuse_parent_symlink)


def snapshot_modules(names):
    """Shallow snapshot of module globals + mutable vocab
    containers (round12): an external callback (fit_predict /
    predict_proba / model.fit) that clears or rebinds a module
    vocabulary mid-call must not change the verdict stated
    after it.  Containers copy one level; tuples of dicts copy
    their dicts; objects with a stored __dict__ (the GateSet)
    copy it.  Round13: function __defaults__/__kwdefaults__
    and class dictionaries defined in the module copy too —
    a callback rebinding evaluate_gates.__kwdefaults__ to
    passing measurements, GateSet.__post_init__ to a no-op,
    or CalibrationBook.add to a constant minted live / loose
    gates / folded counts after it returned.  Restore puts
    the exact pre-call state back."""
    import sys as _sys
    import types as _types

    def _copy(value, _seen=None):
        # Cycle-safe: a pin stack holding a snapshot of the
        # module globals (itself included) is a cyclic
        # container; copy it as the same cycle, never
        # recurse forever (round16).
        if type(value) in (dict, list):
            if _seen is None:
                _seen = {}
            if id(value) in _seen:
                return _seen[id(value)]
            out = {} if type(value) is dict else []
            _seen[id(value)] = out
            if type(value) is dict:
                out.update({k: _copy(v, _seen)
                            for k, v in value.items()})
            else:
                out.extend(_copy(v, _seen) for v in value)
            return out
        if type(value) in (set, frozenset):
            return type(value)(value)
        if type(value) is tuple:
            return tuple(_copy(v, _seen) for v in value)
        return value

    snap = {}
    for name in names:
        mod = _sys.modules.get(name)
        if mod is None:
            continue
        state = {}
        for key, value in vars(mod).items():
            state[key] = _copy(value)
            # Function/class identity first (round13): a
            # function's __dict__ is a plain dict, so the
            # object branch swallowed its defaults snapshot.
            if isinstance(value, _types.FunctionType) \
                    and value.__module__ == name:
                state[key] = (
                    "fn", value, _copy(value.__defaults__),
                    _copy(value.__kwdefaults__))
            elif isinstance(value, type) \
                    and value.__module__ == name:
                state[key] = (
                    "cls", value,
                    {k: _copy(v) for k, v in
                     vars(value).items()})
            else:
                stored = getattr(value, "__dict__", None)
                if type(stored) is dict and not isinstance(
                        value, type):
                    state[key] = ("obj", value, dict(stored))
        snap[name] = state
    return snap


def restore_modules(snap) -> None:
    import sys as _sys
    for name, state in snap.items():
        mod = _sys.modules.get(name)
        if mod is None:
            continue
        restored = {}
        deferred = []
        for key, value in state.items():
            if type(value) is tuple and value and value[0] in (
                    "obj", "fn", "cls"):
                restored[key] = value[1]
                deferred.append(value)
            else:
                restored[key] = value
        vars(mod).clear()
        vars(mod).update(restored)
        for entry in deferred:
            try:
                if entry[0] == "obj":
                    _tag, obj, stored = entry
                    live = object.__getattribute__(
                        obj, "__dict__")
                    live.clear()
                    live.update(stored)
                elif entry[0] == "fn":
                    _tag, fn, defaults, kwdefaults = entry
                    fn.__defaults__ = defaults
                    fn.__kwdefaults__ = kwdefaults
                else:
                    _tag, cls, stored = entry
                    live = vars(cls)
                    for attr in list(live):
                        if attr not in stored and attr not in (
                                "__dict__", "__weakref__"):
                            try:
                                delattr(cls, attr)
                            except Exception:  # noqa: BLE001,S110
                                pass
                    for attr, val in stored.items():
                        if attr in ("__dict__", "__weakref__"):
                            continue
                        if live.get(attr) is not val:
                            try:
                                setattr(cls, attr, val)
                            except Exception:  # noqa: BLE001,S110
                                pass
            except Exception:  # noqa: BLE001,S110 — best effort
                pass
