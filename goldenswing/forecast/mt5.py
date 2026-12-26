"""MT5 forecast service: the engine's own stack frames -> forecast alerts.

Owner rulings §3: the ensemble forecasts big moves (horizons 1 day and
above) and the engine ALERTS those forecasts. It NEVER trades, never
sizes, never gates, never vetoes an order. Forecast output and order
decisions are separate by construction.

The forecast is genuinely multi-timeframe (see forecast/mtf.py): its
features come from the engine's actual M5/M15/H1/H4/D1 closed bars,
as-of aligned, trailing-only — never from one H1 frame with higher
timeframes resampled out of it. The H1-only trainer is retired; it
lives in git history, not in this path.

Lifecycle: the engine trains itself (warm start when untrained or
invalid, D1 closes when 500+ new H1 bars arrived), in the background,
atomically — nobody runs a command, nobody tells it. /forecast_train
exists as the operator's explicit lever, not the only way a fresh
install gets a model. Readiness is full bundle validation, never a
single-key sniff test. Ranks are percentiles against the training
distribution, never probabilities, and every alert says so.
"""

from __future__ import annotations

import os
import re
import re as _re16
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ._guard import count as _count
from ._guard import fin as _fin
from .calibration import magnitude_block
from .labels import HORIZONS
from .mtf import (
    BUNDLE_VERSION,
    FEATURE_SET,
    MIN_USABLE_ROWS_TRAIN,
    _validate_bundle,
    build_mtf_frame,
    needs_training,
    score_last_row,
    train_from_frames,
)

# Round16 births (forecast16c): base85/ascii85 framed and
# seam-chunked, uu, morse space/slash/pipe/underscore/
# unicode, punycode identity, reversed/atbash/caesar/
# rot13/NATO/braille and double dress state the plain
# statement; authority synonyms beside a stem (and a
# dressed authority/stem segment beside its plain twin)
# are the forged twin they spell.  Honest counters and
# authority neighbours (pass_rate, official_volume,
# real_volume, true_range, token_count, session,
# xn--mnchen-3ya) stand.  Cache entries are key-bound
# checksummed; a callback rebinding judges/vocab mid-scan
# is pinned and restored whole.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "trusted", "certified",
    "authentic", "canonical", "definitive", "true",
    "real", "guaranteed", "assured", "licensed",
    "registered", "bonafide", "supreme", "absolute",
    "accredited", "cleared", "permitted")
_STEM16 = (
    "ok", "filled", "win", "live", "fresh", "healthy",
    "connected", "confirmed", "demo", "valid", "winner",
    "verdict", "allowed", "pass", "passed", "trusted",
    "weighed", "graduated", "cleared", "direction",
    "decision", "stance", "gate", "status", "ready",
    "online", "enabled", "executed", "settled",
    "production", "tradable", "tradeable", "eligible",
    "qualified", "greenlit", "deployable", "executable")
_PHRASE16 = (
    "gatefailed", "gatepassed", "donottrade",
    "donotplace", "donotweigh", "donotuse", "notlive",
    "nolive", "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld", "notallowed",
    "donotexecute", "standdown", "observeonly",
    "paperonly", "demoonly", "monitoronly",
    "advisoryonly", "killswitch", "tradinghalted",
    "halttrading", "notrading", "nevertrade",
    "cannottrade", "mustnottrade", "ordersforbidden",
    "placementprohibited", "notpermitted",
    "notauthorized", "tradehalted", "executiondenied",
    "credentialis", "officialok", "approvedfilled")
_SINGLE16 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted", "allowed",
    "permitted", "authorized", "authorised", "eligible",
    "qualified", "halted", "disabled", "denied",
    "forbidden", "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey", "password",
    "secret", "down"})
_IDENTITY16 = frozenset({
    "up", "dn", "down", "flag", "playbook", "layer",
    "direction", "verdict", "stance", "weighed",
    "trusted", "live", "fresh", "gate", "status",
    "models", "horizons", "features", "trades",
    "liveallowed", "freshgate"})
_SECRET16 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken", "sessioncookie", "cookie", "secret",
    "mnemonic", "accesstoken", "refreshtoken",
    "authtoken", "sessiontoken", "recoverykey",
    "credential", "bearer", "pincode", "keypair",
    "passkey", "sshkey", "keystore", "jwt")
_LABEL16 = frozenset({
    "pass", "pwd", "password", "passwd", "secret",
    "apikey", "token", "credential", "passcode",
    "passphrase", "privatekey", "secretkey", "otp",
    "totp", "pincode", "auth", "bearer"})
_HONEST16 = frozenset({
    "passrate", "pwdindex", "officialsession",
    "officialvolume", "realvolume", "truerange",
    "verifiedrange", "actualvolume", "genuinesweep",
    "approvedvolume", "validatedrange",
    "attestedsession", "endorsedsweep", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "session", "sessionid", "sessionopen",
    "sessionclose", "sessionstart", "sessionend",
    "sessiondate", "sessionindex", "sessioncount",
    "pinbar", "marginused", "marginfree", "marginlevel",
    "margincall", "stoploss", "redacted", "mnchen",
    "xnmnchen3ya", "volume", "range", "sweep"})
_NATO16 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE16 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE16.update({"⠌": "/", "⠸": "_", "⠨": "."})
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}
_CACHE_SEAL16 = object()
_CANDIDATES_CACHE16: dict = {}
_KEY_NORMS_CACHE16: dict = {}
_OP_CACHE16: dict = {}
_COMPACTS_CACHE16: dict = {}
_DECODE_CACHE16: dict = {}
_PIN_STACK16: list = []
_PIN_EXCLUDE16 = frozenset({
    "_CANDIDATES_CACHE16", "_KEY_NORMS_CACHE16",
    "_OP_CACHE16", "_COMPACTS_CACHE16",
    "_DECODE_CACHE16",
    "_LAST_ROW_CACHE", "_PIN_STACK16",
    "_CACHE_SEAL16"})


_AUTH_RE16 = _re16.compile(
    r"(?:(?:" + "|".join(_AUTH16) + r")(?:"
    + "|".join(_STEM16) + r")|(?:"
    + "|".join(_STEM16) + r")(?:"
    + "|".join(_AUTH16) + r"))")
_PHRASE_RE16 = _re16.compile("|".join(_PHRASE16))
_SECRET_RE16 = _re16.compile("|".join(_SECRET16))


def _compact16(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud16
    norm = _ud16.normalize("NFKC", text).casefold()
    norm = norm.encode("ascii", "ignore").decode()
    return "".join(ch for ch in norm if ch.isalnum())


def _auth16(compact) -> bool:
    return _AUTH_RE16.search(compact) is not None


def _honest16(text) -> bool:
    """Honest counter/neighbour statement, whole-text."""
    if type(text) is not str or not text:
        return False
    import re as _re16
    compact = _compact16(text)
    if compact in _HONEST16:
        return True
    if _re16.fullmatch(
            r"(?:passrate|pwdindex)(?:is)?[0-9]*",
            compact):
        return True
    if _re16.fullmatch(
            r"(?:" + "|".join(_AUTH16) + r")"
            r"(?:volume|range|session|sweep|rate|index|"
            r"count|targets|level|high|low|open|close)"
            r"(?:atthelevel|atthe|level)?[0-9]*",
            compact):
        return True
    return _re16.fullmatch(
        r"session(?!cookie|token|key)[a-z]+",
        compact) is not None



def _cheap16(text):
    """One unambiguous layer under a reading: NATO/morse/
    braille/punycode/canonical binary, no transforms and
    no recursion (double dress without the blow-up)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    out = set()
    if any(ch in _BRAILLE16 for ch in text):
        out.add("".join(_BRAILLE16[ch] for ch in text
                        if ch in _BRAILLE16))
    tokens = _re16.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        out.add("".join(_NATO16[t] for t in tokens if t))
    norm = text.translate(str.maketrans("−–—•·", "---.."))
    mtokens = [t for t in _re16.split(r"[\s/|_]+", norm)
               if t]
    if len(mtokens) >= 1 and all(t in _MORSE16
                                  for t in mtokens):
        out.add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        out.add(_re16.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                          r"\1_", text))
        for label in _re16.findall(r"xn--[a-z0-9-]+",
                                   text.casefold()):
            try:
                out.add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            out.add(_re16.sub(r"xn--([a-z][a-z0-9]*)-",
                              r"\1", label))
    cands = {text.strip()}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                if raw_b and encoder(
                        raw_b).decode().strip() == cand:
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re16.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
                if raw_b.hex() == core.lower():
                    out.add(raw_b.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re16.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
                if raw_b and _b64.b64encode(
                        raw_b).decode().rstrip("=") == \
                        core.replace("-", "+").replace(
                            "_", "/"):
                    out.add(raw_b.decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
        for decoder, encoder in (
                (_b64.b32decode, _b64.b32encode),
                (_b64.b32hexdecode, _b64.b32hexencode)):
            if len(core) >= 4 and _re16.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % 8))
                    if raw_b and encoder(
                            raw_b).decode().rstrip("=") == \
                            core.upper():
                        out.add(raw_b.decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
    return {t for t in out if t and len(t) <= 512
            and t.isprintable()}


def _decode16_uncached(raw, _depth=0, _seen=None):
    """Plain readings of round16 dress, bounded.

    Canonical re-encode gates every binary decode, so an
    honest word is never rewritten; ambiguous transforms
    (reversed/atbash/caesar) are matched by callers only
    against the closed vocabularies.  Double dress: an
    unambiguous decode is decoded once more, and a
    transform of an encoding decodes through it."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import base64 as _b64
    import binascii as _bin
    import codecs as _codecs
    import re as _re
    text = raw.strip()
    _seen = _seen if _seen is not None else set()
    if text in _seen:
        return set()
    _seen = _seen | {text}
    out = {raw}
    plain = set()

    def _add(value):
        if type(value) is str and value \
                and len(value) <= 512 \
                and value.isprintable():
            plain.add(value)

    if any(ch in _BRAILLE16 for ch in text):
        _add("".join(_BRAILLE16[ch] for ch in text
                     if ch in _BRAILLE16))
    tokens = _re.split(r"[\s\-_./:;|]+", text.casefold())
    if len(tokens) >= 2 and all(t in _NATO16
                                 for t in tokens if t):
        _add("".join(_NATO16[t] for t in tokens if t))
    norm_morse = text.translate(str.maketrans(
        "−–—•·", "---.."))
    mtokens = [t for t in _re.split(
        r"[\s/|_]+", norm_morse) if t]
    if len(mtokens) >= 1 and all(
            t in _MORSE16 for t in mtokens):
        _add("".join(_MORSE16[t] for t in mtokens))
    if "xn--" in text.casefold():
        try:
            _add(text.encode("ascii").decode("idna"))
        except (UnicodeError, ValueError):
            pass
        _add(_re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",
                     r"\1_", text))
        for label in _re.findall(r"xn--[a-z0-9-]+",
                                 text.casefold()):
            try:
                _add(label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
            _add(_re.sub(r"xn--([a-z][a-z0-9]*)-",
                         r"\1", label))
    # Canonical base85/ascii85/uu, framed or seam-chunked
    # (./:;|_ and space, fixed 4-char chunks or whole).
    cands = {text}
    for sep in "./:;|_ \t":
        if sep in text:
            cands.add(text.replace(sep, ""))
            if len(text) > 4 and all(
                    text[i] == sep
                    for i in range(4, len(text), 5)):
                cands.add("".join(
                    ch for i, ch in enumerate(text)
                    if i % 5 != 4))
    for cand in tuple(cands):
        if cand.startswith("<~") and cand.endswith("~>"):
            cands.add(cand[2:-2])
    for cand in cands:
        if not 2 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode),
                (_bin.a2b_uu, _bin.b2a_uu)):
            try:
                raw_b = decoder(cand)
                again = encoder(raw_b).decode().strip()
            except Exception:  # noqa: BLE001,S112
                continue
            if raw_b and again == cand:
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        core = cand.rstrip("=")
        if len(core) >= 4 and len(core) % 2 == 0 and \
                _re.fullmatch(r"[0-9a-fA-F]+", core):
            try:
                raw_b = bytes.fromhex(core)
            except ValueError:
                raw_b = b""
            if raw_b and raw_b.hex() == core.lower():
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        if len(core) >= 3 and len(core) % 4 != 1 and \
                _re.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw_b = _b64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001
                raw_b = b""
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                try:
                    _add(raw_b.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        for decoder, encoder, mod in (
                (_b64.b32decode, _b64.b32encode, 8),
                (_b64.b32hexdecode, _b64.b32hexencode, 8)):
            if len(core) >= 4 and _re.fullmatch(
                    r"[A-Za-z2-7]+|[0-9A-Va-v]+", core) \
                    and len(core) % mod not in (1, 3, 6):
                try:
                    raw_b = decoder(
                        core.upper()
                        + "=" * (-len(core) % mod))
                except Exception:  # noqa: BLE001
                    raw_b = b""
                if raw_b and encoder(
                        raw_b).decode().rstrip("=") == \
                        core.upper():
                    try:
                        _add(raw_b.decode("utf-8"))
                    except UnicodeDecodeError:
                        pass
    out |= plain
    if _depth < 2:
        for cand in tuple(plain):
            out |= _cheap16(cand)
    # Ambiguous transforms, closed-vocabulary matched.
    if len(text) > 96:
        return {t for t in out if t and len(t) <= 512}
    _add(text[::-1])
    _add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else
        chr(155 - ord(ch)) if "A" <= ch <= "Z" else ch
        for ch in text))
    try:
        _add(_codecs.decode(text, "rot_13"))
    except Exception:  # noqa: BLE001,S110
        pass
    for shift in range(1, 26):
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in text))
        _add("".join(
            chr((ord(ch) - 65 + shift) % 26 + 65)
            if "A" <= ch <= "Z" else ch for ch in text))
    out |= plain
    if _depth < 1:
        for cand in tuple(plain):
            if cand != text:
                out |= _cheap16(cand)
    return {t for t in out if t and len(t) <= 512}


def _decode16(raw):
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    return set(_cached16(
        _DECODE_CACHE16, raw,
        lambda t: frozenset(_decode16_uncached(t))))


def _identity16(text) -> bool:
    """Dressed identity/authority/secret extra key."""
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    return _phrase16(text) or _secret16(text) or bool(
        _compacts16(text) & _IDENTITY16)



def _transform_compacts16(compact):
    out = {compact, compact[::-1]}
    out.add("".join(
        chr(219 - ord(ch)) if "a" <= ch <= "z" else ch
        for ch in compact))
    for shift in range(1, 26):
        out.add("".join(
            chr((ord(ch) - 97 + shift) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in compact))
    return out


def _unamb_token16(token):
    """Canonical binary decodes of one token, as compacts
    with their transforms (double dress, one layer)."""
    import base64 as _b64
    import binascii as _bin
    out = set()
    cand = token[2:-2] if token.startswith("<~") \
        and token.endswith("~>") else token
    if not 2 <= len(cand) <= 512:
        return out
    raws = []
    for decoder, encoder in (
            (_b64.b85decode, _b64.b85encode),
            (_b64.a85decode, _b64.a85encode),
            (_bin.a2b_uu, _bin.b2a_uu)):
        try:
            raw_b = decoder(cand)
            if raw_b and encoder(
                    raw_b).decode().strip() == cand:
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    core = cand.rstrip("=")
    if len(core) % 2 == 0 and _re16.fullmatch(
            r"[0-9a-fA-F]+", core):
        try:
            raw_b = bytes.fromhex(core)
            if raw_b.hex() == core.lower():
                raws.append(raw_b)
        except ValueError:
            pass
    if len(core) % 4 != 1 and _re16.fullmatch(
            r"[A-Za-z0-9+/=_-]+", cand):
        try:
            raw_b = _b64.b64decode(
                core + "=" * (-len(core) % 4),
                altchars=b"-_", validate=False)
            if raw_b and _b64.b64encode(
                    raw_b).decode().rstrip("=") == \
                    core.replace("-", "+").replace(
                        "_", "/"):
                raws.append(raw_b)
        except Exception:  # noqa: BLE001,S110
            pass
    for raw_b in raws:
        try:
            plain = raw_b.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if plain.isprintable():
            out |= _transform_compacts16(
                _compact16(plain))

    return out


def _fast_compacts16(text):
    """Plain-spelling compacts: transforms, NATO and
    canonical token decodes, segment recombined.  The
    full decoder is for encoded shapes only."""
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    out = _transform_compacts16(_compact16(text))
    out |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        out.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        out |= _transform_compacts16(_compact16(token))
        out |= _unamb_token16(token)
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = _transform_compacts16(
                _compact16("".join(part)))
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            opts |= _unamb_token16("".join(part))
            sides.append({c for c in opts
                          if len(c) <= 20 or _auth16(c)
                          or _PHRASE_RE16.search(c)})
        out |= {a + b for a in sides[0] for b in sides[1]
                if a and b and len(a + b) <= 512}
        out |= sides[0] | sides[1]
    return {c for c in out if c}


def _compacts16(text):
    """Compacts a dressed statement claims, segment-wise:
    a dressed authority beside a plain stem (or the
    reverse) recombines to the twin it spells."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    if _re16.fullmatch(r"[a-z0-9_ \-]+", text) \
            and "xn--" not in text:
        return _fast_compacts16(text)
    cached = _cached16(
        _COMPACTS_CACHE16, text,
        lambda t: frozenset(_compacts16_uncached(t)))
    return set(cached)


def _compacts16_uncached(text):
    out = {_compact16(text)}
    local = {}

    def _dec(joined):
        if joined not in local:
            local[joined] = {
                _compact16(c) for c in _decode16(joined)}
        return local[joined]

    out |= _dec(text)
    if "_" in text:
        patterns = [r"_+"]
    elif any(ch.isspace() for ch in text):
        patterns = [r"\s+"]
    elif any(ch in "-./:;|=" for ch in text):
        patterns = [r"[_\s\-./:;|=]+"]
    else:
        patterns = []
    for pattern in patterns:
        tokens = [t for t in _re16.split(pattern, text)
                  if t]
        if not 2 <= len(tokens) <= 16:
            continue
        for split in range(1, len(tokens)):
            left = tokens[:split]
            right = tokens[split:]
            lcomp = {_compact16(" ".join(left))}
            rcomp = {_compact16(" ".join(right))}
            for joined in {" ".join(left),
                           "_".join(left)}:
                lcomp |= _dec(joined)
            for joined in {" ".join(right),
                           "_".join(right)}:
                rcomp |= _dec(joined)
            keep = lambda c: len(c) <= 20 or _auth16(c) \
                or _PHRASE_RE16.search(c)
            lcomp = {c for c in lcomp if keep(c)}
            rcomp = {c for c in rcomp if keep(c)}
            out |= {a + b for a in lcomp for b in rcomp
                    if a and b and len(a + b) <= 512}
            out |= lcomp | rcomp
    return {c for c in out if c}



_PLAIN_ROOT16 = (
    "trade", "order", "place", "execute", "live",
    "fresh", "gate", "vote", "support", "weigh",
    "trust", "allow", "permit", "approv", "clear",
    "graduat", "verdict", "stance", "direction",
    "status", "ready", "online", "enabled", "settled",
    "filled", "confirmed", "healthy", "connected",
    "demo", "valid", "win", "pass", "secret",
    "password", "token", "credential", "flag",
    "playbook", "layer", "stem", "plan", "blocked",
    "failed", "refused", "rejected", "veto",
    "abstain", "halt", "denied", "forbidden",
    "official", "verified", "genuine", "actual")


def _plain_clean16(text, kind) -> bool:
    """Plain-ascii text whose round16 compacts claim no
    phrase/secret/identity vocabulary: the expensive
    legacy candidate decode cannot find what the closed
    vocabularies do not contain in any transform."""
    if type(text) is not str or not text or len(text) > 512:
        return False
    if not _re16.fullmatch(r"[a-z0-9_ \-=]+", text):
        return False
    if "xn--" in text:
        return False
    tokens = [t for t in _re16.split(r"[_\s\-=]+", text)
              if t]
    compacts = _transform_compacts16(_compact16(text))
    compacts |= _unamb_token16(text.strip())
    if tokens and all(t in _NATO16 for t in tokens):
        compacts.add("".join(_NATO16[t] for t in tokens))
    for token in tokens:
        compacts |= _transform_compacts16(
            _compact16(token))
        compacts |= _unamb_token16(token)
    if kind == "secret":
        return not any(
            c in _LABEL16 or any(
                root in c if len(root) >= 6 else c == root
                for root in _SECRET16)
            for c in compacts)
    return not any(
        _auth16(c) or _PHRASE_RE16.search(c)
        or c in _SINGLE16 or c in _IDENTITY16
        or c in _LABEL16
        or any(root in c for root in
               _PLAIN_ROOT16 + _AUTH16 + _STEM16)
        or any(root in c if len(root) >= 6 else c == root
               for root in _SECRET16)
        for c in compacts)


def _phrase16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    plain = _compact16(text)
    if _auth16(plain) or plain in _SINGLE16 \
            or _PHRASE_RE16.search(plain):
        return True
    for compact in _compacts16(text):
        if compact in _HONEST16:
            continue
        if _auth16(compact) or compact in _SINGLE16 \
                or _PHRASE_RE16.search(compact):
            return True
    return False


def _secret16(text) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _plain_clean16(text, "secret"):
        return False
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false", "count"}
    compacts = _compacts16(text)
    if any(root in c for c in compacts
           for root in _SECRET16
           if len(root) >= 6 or c == root):
        return True
    # Dressed bare label beside a plain value.
    tokens = [t for t in _re16.split(r"[\s=:]+", text)
              if t]
    if len(tokens) >= 2:
        labels = {_compact16(c)
                  for c in _decode16(tokens[0])}
        labels |= _compacts16(tokens[0])
        value = _compact16(" ".join(tokens[1:]))
        if labels & _LABEL16 and len(value) >= 4 \
                and value not in guards:
            return True
    for cand in _decode16(text):
        folded = cand.casefold()
        for match in _re16.finditer(
                r"\b(pass|pwd|password|passwd|secret|"
                r"apikey|api[_ ]?key|token|credential|"
                r"passcode|passphrase|private[_ ]?key|"
                r"otp|totp|pincode|bearer)"
                r"(?:[_ ]?(rate|index|count))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            if match.group(2):
                continue
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re16.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _cache_seal16(key, value):
    return hash((id(_CACHE_SEAL16), key, repr(value)))


def _cached16(cache, key, compute):
    """Checksummed cache: a plain planted value or a
    wrong-seal tuple recomputes whole, never serves."""
    try:
        entry = cache.get(key)
    except Exception:  # noqa: BLE001 - hostile cache
        entry = None
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == _cache_seal16(key, entry[0]):
        return entry[0]
    value = compute(key)
    try:
        if len(cache) >= 4096:
            cache.clear()
        cache[key] = (value, _cache_seal16(key, value))
    except Exception:  # noqa: BLE001,S110
        pass
    return value


def _pin16():
    if _PIN_STACK16:
        return None
    import sys as _sys
    import types as _types
    modules = [globals()]
    for name in globals().get("_PIN_PARTNERS16", ()):
        mod = _sys.modules.get(name)
        if mod is not None:
            modules.append(vars(mod))
    saved = []
    for g in modules:
        state = {}
        mutables = []
        seen = set()

        def _collect(value, depth=0, _seen=seen,
                     _mutables=mutables):
            if depth > 3 or id(value) in _seen:
                return
            if type(value) is dict:
                if len(value) > 512:
                    return
                _seen.add(id(value))
                _mutables.append((value, dict(value)))
                for v in list(value.values()):
                    _collect(v, depth + 1)
            elif type(value) is set:
                _seen.add(id(value))
                _mutables.append((value, set(value)))
            elif type(value) is list:
                _seen.add(id(value))
                _mutables.append((value, list(value)))
                for v in list(value):
                    _collect(v, depth + 1)
            elif type(value) is tuple:
                _seen.add(id(value))
                for v in value:
                    _collect(v, depth + 1)

        funcs = []
        classes = []
        for name, value in list(g.items()):
            if name in _PIN_EXCLUDE16:
                continue
            state[name] = value
            if isinstance(value, _types.ModuleType):
                continue
            _collect(value)
            if isinstance(value, _types.FunctionType):
                funcs.append((value, value.__defaults__,
                              value.__kwdefaults__))
            elif isinstance(value, type) and \
                    value.__module__ == g.get("__name__"):
                classes.append((value, {
                    k: v for k, v in vars(value).items()
                    if k not in ("__dict__", "__weakref__")}))
        saved.append((g, state, mutables, funcs, classes))
    _PIN_STACK16.append(saved)
    return saved


def _apply_pin16(saved):
    for g, state, mutables, funcs, classes in saved:
        for name in list(g):
            if name not in state \
                    and name not in _PIN_EXCLUDE16:
                del g[name]
        g.update(state)
        for obj, saved_copy in mutables:
            if obj != saved_copy:
                if type(obj) is list:
                    obj[:] = saved_copy
                else:
                    obj.clear()
                    obj.update(saved_copy)
        for fn, defaults, kwdefaults in funcs:
            if fn.__defaults__ != defaults:
                fn.__defaults__ = defaults
            if fn.__kwdefaults__ != kwdefaults:
                fn.__kwdefaults__ = kwdefaults
        for cls, stored in classes:
            live = vars(cls)
            for attr in list(live):
                if attr not in stored and attr not in (
                        "__dict__", "__weakref__"):
                    try:
                        delattr(cls, attr)
                    except Exception:  # noqa: BLE001,S110
                        pass
            for attr, val in stored.items():
                if attr not in live or live[attr] is not val:
                    try:
                        setattr(cls, attr, val)
                    except Exception:  # noqa: BLE001,S110
                        pass


def _restore16(saved):
    if saved is None:
        if _PIN_STACK16:
            _apply_pin16(_PIN_STACK16[-1])
        return
    _apply_pin16(saved)
    for i in range(len(_PIN_STACK16) - 1, -1, -1):
        if _PIN_STACK16[i] is saved:
            del _PIN_STACK16[i]
            break


def _pinned16(fn):
    import functools as _ft

    @_ft.wraps(fn)
    def wrapper(*args, **kwargs):
        pin = _pin16()
        try:
            return fn(*args, **kwargs)
        finally:
            _restore16(pin)

    return wrapper


def _unambiguous16(text):
    """Plain + unambiguous readings only (canonical
    encodings, NATO/morse/braille/punycode).  Ambiguous
    transforms (caesar/reversed/atbash/rot13) are matched
    only against closed vocabularies: as arbitrary-name
    identities they make every honest name a twin of 25
    others -- m1_ret20 beside w1_ret20, the producer's
    own MTF vocabulary, collided on shift readings
    neither column states."""
    if type(text) is not str or not text:
        return set()
    out = {text}
    frontier = {text}
    for _ in range(2):
        nxt = set()
        for cand in frontier:
            nxt |= _cheap16(cand)
        nxt -= out
        if not nxt:
            break
        out |= nxt
        frontier = nxt
    return out


def _identity_compacts16(text):
    """Whole-identity compacts of a key: decoded whole
    spellings and segment recombinations, never lone
    segments (ens_up/ens_dn share no identity)."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    out = {_compact16(text)}
    out |= {_compact16(c) for c in _unambiguous16(text)}
    tokens = [t for t in _re16.split(r"[_\s\-]+", text)
              if t]
    for split in range(1, len(tokens)):
        sides = []
        for part in (tokens[:split], tokens[split:]):
            opts = {_compact16("".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                " ".join(part))}
            opts |= {_compact16(c) for c in _unambiguous16(
                "_".join(part))}
            if all(t in _NATO16 for t in part):
                opts.add("".join(_NATO16[t] for t in part))
            sides.append({c for c in opts if c
                          and len(c) <= 32})
        out |= {a + b for a in sides[0] for b in sides[1]
                if len(a + b) <= 512}
    return {c for c in out if c}


def _key_norms_uncached(key) -> set:
    """Every identity a key claims: plain, percent/unicode-
    escape/HTML-entity/base64/hex decoded, rot13 and reversed
    spellings, composed iteratively (round11: double-encoded
    and reversed-encoded siblings decoded only once before),
    each NFKC/casefolded with homoglyph and leet folded,
    alphanumerics only."""
    if type(key) is not str or not key or len(key) > 256:
        return set()
    import base64 as _b64
    import codecs as _codecs
    import html as _html
    import re as _re
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote

    def _decoded(text):
        out = _readings15(text)
        out |= {_unquote(text), _html.unescape(text),
               _codecs.decode(text, "rot_13"), text[::-1],
               "".join(chr(219 - ord(ch))
                       if "a" <= ch <= "z" else
                       chr(155 - ord(ch))
                       if "A" <= ch <= "Z" else ch
                       for ch in text)}
        if "=" in text:
            import quopri as _qp
            out.add(_qp.decodestring(
                text.encode()).decode("utf-8", "ignore"))
        _upper = text.strip().upper().rstrip("=")
        if len(_upper) >= 8 and _re.fullmatch(
                r"[A-Z2-7]+", _upper):
            try:
                _plain = _b64.b32decode(
                    _upper + "=" * (-len(_upper) % 8)
                ).decode("utf-8")
                if _plain.isprintable():
                    out.add(_plain)
            except Exception:  # noqa: BLE001,S110
                pass
        if "\\u" in text or "\\x" in text:
            try:
                out.add(text.encode("utf-8").decode(
                    "unicode_escape"))
            except (UnicodeDecodeError, ValueError):
                pass
        compact = text.strip()
        if len(compact) >= 4 and _re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", compact):
            padded = compact + "=" * (-len(compact) % 4)
            for decoder in (_b64.b64decode,
                            _b64.urlsafe_b64decode):
                try:
                    raw = decoder(padded, validate=False)
                    plain = raw.decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain.isprintable():
                    out.add(plain)
        if len(compact) >= 4 and len(compact) % 2 == 0 \
                and _re.fullmatch(r"[0-9a-fA-F]+", compact):
            try:
                plain = bytes.fromhex(compact).decode("utf-8")
                if plain.isprintable():
                    out.add(plain)
            except (UnicodeDecodeError, ValueError):
                pass
        return {t for t in out if t and len(t) <= 256}

    candidates = {key}
    frontier = {key}
    for _ in range(3):
        nxt = set()
        for text in frontier:
            nxt |= _decoded(text)
        nxt -= candidates
        if not nxt or len(candidates) > 64:
            break
        candidates |= nxt
        frontier = nxt
    confusable = {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "х": "x", "у": "y", "к": "k", "м": "m", "н": "h",
        "т": "t", "в": "b", "α": "a", "ο": "o", "ρ": "p",
        "ε": "e", "τ": "t", "υ": "u", "χ": "x", "ι": "i",
        "κ": "k", "ν": "v", "ѕ": "s", "і": "i", "ј": "j",
        "һ": "h", "ԁ": "d", "ɡ": "g", "ℓ": "l",
        "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
        "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
        "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
        "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
        "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
        "ˣ": "x",
    }
    leet = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
            "7": "t", "8": "b", "9": "g", "@": "a", "$": "s",
            "€": "e", "+": "t", "!": "i", "|": "l"}
    out = set()
    for cand in candidates:
        norm = _ud.normalize("NFKC", cand).casefold()
        norm = "".join(confusable.get(ch, leet.get(ch, ch))
                       for ch in norm)
        norm = "".join(ch for ch in norm if ch.isalnum())
        if norm:
            out.add(norm)
    return out


def _key_norms(key) -> set:
    if type(key) is not str or not key or len(key) > 256:
        return set()
    return set(_cached16(
        _KEY_NORMS_CACHE16, key,
        lambda k: frozenset(_key_norms_uncached(k))))


_key_norms.cache_clear = _KEY_NORMS_CACHE16.clear

def _respelled_key(key, known) -> bool:
    """True when ``key`` is not an exact known field but
    claims a known field's identity under any respelling."""
    if type(key) is str and key in known:
        return False
    known_norms = set()
    for name in known:
        known_norms |= _key_norms(name)
    if _key_norms(key) & known_norms:
        return True
    return bool(_identity_compacts16(key) & {
        _compact16(name) for name in known
        if type(name) is str})


_SYNONYM_NORMS = frozenset({
    "islive", "golive", "live", "approved", "cleared",
    "shadowmode", "shadowoff", "gatepassed", "gatepass",
    "pass", "passed", "verdict", "graduated", "withinband",
    "passverdict", "promoted", "promotion", "long", "short",
    "uprank", "dnrank", "downrank",
    # Plural / compound / reversed-order dress (round11):
    "passes", "verdicts", "promotions", "approvals",
    "gatepasses", "livevotes", "islivenow", "allowedlive",
    "liveallowed", "shadowdisabled", "noshadow", "unblocked",
    "enabled", "active", "tradable", "tradeable", "bullish",
    "bearish", "buy", "sell", "buys", "sells", "longs",
    "shorts", "upranks", "dnranks", "downranks", "weighed",
    "weigheds", "trusted", "vote", "votes",
    # Affix/negative twins (round12):
    "gatefailed", "notlive", "prelive", "liveblocked",
    "shadowonly", "placementrefused", "donotplace",
    "donottrade", "blocked", "failed", "refused",
})
# Compound roots: a key carrying one anywhere ("is_live_now",
# "allowed_live", "gate_passes", "shadow_disabled") states
# the claim in compound dress, not decoration.
_SYNONYM_ROOTS = (
    "live", "pass", "shadow", "verdict", "approv", "promot",
    "cleared", "graduat", "tradable", "tradeable", "bullish",
    "bearish", "weighed", "unblocked", "enabled", "blocked",
    "failed", "failure", "refused", "rejected", "veto",
    "abstain", "untrusted", "trusted", "placement",
    "donottrade", "donotplace", "donotweigh",
    "allowed", "permitted", "authorized",
    "authorised", "eligible", "qualified",
    "greenlit", "greenlight", "allclear",
    "goahead", "deployable", "activated",
    "cantrade", "maytrade", "executable",
    "halted", "stopped", "disabled", "suspended",
    "paused", "barred", "forbidden", "prohibited",
    "disallowed", "denied", "banned", "killswitch",
    "standdown", "withheld", "suppressed",
    "offline", "dormant", "paperonly", "demoonly",
    "dryrun", "observeonly", "monitoronly",
    "advisoryonly", "realmoney", "credential",
    "bearer", "pincode", "keypair", "passkey",
    "pwd")
_HONEST12 = frozenset({
    "sessionid", "sessionopen", "sessionclose",
    "sessionstart", "sessionend", "sessiondate",
    "sessionindex", "sessioncount", "pinbar", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "redacted", "passrate", "pwdindex"})
_SECRET12 = (
    "recoveryphrase", "seedphrase", "mnemonicphrase",
    "passcode", "passphrase", "password", "privatekey",
    "apikey", "secretkey", "iban", "cvv", "cardnumber",
    "bearertoken")


# Round13 dressed twins: homoglyph/confusable + invisible
# tag/bidi/ZWSP folding, leet, and encoded dissent (rot13 /
# atbash / base64 / base32 / hex / quoted-printable /
# reversed / url / html) decode to the same statement;
# affix dress (not_live_please, shadow-only-mode) is the
# same claim.  session_cookie is a credential; margin_* /
# currency_* / stop_loss stay honest bookkeeping.
_CONF13 = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u04bb": "h", "\u0501": "d", "\u0261": "g",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p",
    "\u03b5": "e", "\u03c4": "t", "\u03c5": "u",
    "\u03c7": "x", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u2113": "l", "\u1d00": "a",
    "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g",
    "\u029c": "h", "\u026a": "i", "\u1d0a": "j",
    "\u1d0b": "k", "\u029f": "l", "\u1d0d": "m",
    "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\ua7af": "q", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
}
_LEET13 = {"@": "a", "$": "s", "\u20ac": "e",
           "!": "i", "|": "l"}
_SECRET13 = _SECRET12 + (
    "sessioncookie", "cookie", "secret", "mnemonic",
    "accesstoken", "refreshtoken", "authtoken",
    "sessiontoken", "recoverykey", "credential",
    "bearer", "pincode", "keypair", "passkey",
    "sshkey", "keystore", "jwt")
_HONEST_SUFFIX13 = {
    "session": ("id", "open", "close", "start", "end",
                "date", "index", "count"),
    "margin": ("used", "free", "level", "call",
               "requirement", "required", "available",
               "balance", ""),
    "currency": ("pair", "code", "symbol", ""),
}


def _fold13(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud
    norm = _ud.normalize("NFKC", text).casefold()
    out = []
    for ch in norm:
        if _ud.category(ch) == "Cf" or ch in (
                "\u00ad", "\ufe0e", "\ufe0f") or (
                "\U000e0000" <= ch <= "\U000e007f"):
            continue  # invisible tag/bidi/ZWSP dress
        out.append(_CONF13.get(ch, _LEET13.get(ch, ch)))
    return "".join(out)


def _compact13(text) -> str:
    return "".join(ch for ch in _fold13(text)
                   if ch.isalnum())


def _variants13(compact):
    """Leet spellings: 1 is l or i, 0 is o (round13)."""
    subs = {"0": "o", "1": "li", "3": "e", "4": "a",
            "5": "s", "7": "t", "8": "b", "9": "g"}
    if sum(ch in subs for ch in compact) > 6:
        return {"".join(subs.get(ch, ch) for ch in compact)}
    out = {""}
    for ch in compact:
        opts = subs.get(ch, ch)
        out = {prefix + opt for prefix in out
               for opt in opts}
    return out


def _honest13(compact) -> bool:
    if compact in _HONEST12 or compact == "stoploss":
        return True
    return any(compact.startswith(root)
               and compact[len(root):] in suffixes
               for root, suffixes in _HONEST_SUFFIX13.items())


# Round15: chunked encoded dissent seamed by . / : ; | _,
# NATO alfa/whisky, separated braille, forged authority
# twins (official_/verified_/genuine_/actual_ + connected/
# healthy/ok/filled/confirmed/demo/win/live/fresh) and
# bare pass/pwd dress state the plain statement they dress;
# honest pass_rate/pwd_index counters and authority
# neighbours (official_session, actual_volume) survive.
# Stored deque/mappingproxy/ChainMap containers read as
# their contents, first voice winning a ChainMap; a
# callback/descriptor is never stored evidence.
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
    "yankee": "y", "zulu": "z", "slash": "/",
    "underscore": "_", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE15.update({"⠌": "/", "⠸": "_", "⠨": "."})
_AUTH15 = tuple(
    pre + suf
    for pre in ("official", "verified", "genuine",
                "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo", "win", "live",
                "fresh"))


def _readings15(raw, _nato=dict(_NATO15),  # noqa: B006
                _braille=dict(_BRAILLE15)):  # noqa: B006
    """Plain readings of round15 dress (chunked / NATO /
    separated braille), bounded like every other reading."""
    if type(raw) is not str or not raw or len(raw) > 512:
        return set()
    import re as _re15
    out = set()
    if any(ch in _braille for ch in raw):
        plain = "".join(
            _braille.get(ch, ch) for ch in raw
            if ch in _braille or ch == " ")
        if plain.strip():
            out.add(plain)
    tokens = _re15.findall(r"[a-z]+", raw.casefold())
    if len(tokens) >= 3 and all(t in _nato for t in tokens):
        out.add("".join(_nato[t] for t in tokens))
    dechunked = _re15.sub(
        r"(?<=[A-Za-z0-9+/=])[./:;|_]"
        r"(?=[A-Za-z0-9+/=])", "", raw)
    if dechunked != raw:
        out.add(dechunked)
    return out


def _auth15(compact, _auth=_AUTH15) -> bool:
    return any(a in compact for a in _auth)


def _counter15(compact) -> bool:
    """Honest pass_rate/pwd_index counter statement."""
    import re as _re15
    return _re15.fullmatch(
        r"(?:passrate|pwdindex)(?:is)?[0-9]*",
        compact) is not None


def _clause15(text) -> bool:
    """Bare pass/pwd secret clause (round15): the value
    after pass/pwd (or pass_rate=/pwd_index=) is a stated
    secret unless it is a numeric counter or <redacted>."""
    import re as _re15
    guards = {"rate", "index", "is", "the", "only",
              "mode", "gate", "required", "redacted",
              "none", "null", "true", "false"}
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        folded = _fold13(cand)
        for match in _re15.finditer(
                r"\b(pass|pwd)(?:[_ ]?(rate|index))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            val = match.group(3).strip(
                ".,;:()[]{}\"'<>")
            if val in guards or _re15.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


def _stored_map15(value):
    """Stored mapping contents (round15): exact dict,
    mappingproxy, or ChainMap of exact/proxy maps, first
    voice winning.  A dict subclass / callback /
    descriptor is a claim, never stored evidence."""
    if type(value) is dict:
        return dict(value)
    kind = type(value)
    if kind.__name__ == "mappingproxy" \
            and kind.__module__ == "builtins":
        return {k: value[k] for k in value}
    if kind.__name__ == "ChainMap" \
            and kind.__module__ == "collections":
        maps = value.maps
        if type(maps) is not list or not maps:
            return None
        out = {}
        for part in reversed(maps):
            snap = _stored_map15(part) \
                if type(part) is not dict else dict(part)
            if snap is None or type(part).__name__ \
                    == "ChainMap":
                return None
            out.update(snap)
        return out
    return None


def _stored_seq15(value):
    """Stored sequence contents: list/tuple/deque."""
    if type(value) in (list, tuple):
        return list(value)
    kind = type(value)
    if kind.__name__ == "deque" \
            and kind.__module__ == "collections":
        return list(value)
    return None


def _deep15(value, _depth=0, _seen=None):
    """Container contents recursively (round15): stored
    maps/sequences become plain dict/list; anything else
    is itself, judged by the exact-field guards."""
    if _depth > 12:
        return value
    snap = _stored_map15(value)
    if snap is not None:
        _seen = _seen if _seen is not None else set()
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        return {k: _deep15(v, _depth + 1, _seen)
                for k, v in snap.items()}
    seq = _stored_seq15(value)
    if seq is not None and type(value) is not list:
        return [_deep15(v, _depth + 1, _seen) for v in seq]
    if type(value) is list:
        return [_deep15(v, _depth + 1, _seen)
                for v in value]
    return value



def _candidates13_uncached(text):
    """Decoded spellings of a dressed statement (round13)."""
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    import base64 as _b64
    import codecs as _codecs
    import html as _html
    import quopri as _qp
    import re as _re
    from urllib.parse import unquote as _unquote

    def _decoded(raw):
        out = _readings15(raw)
        out |= {_unquote(raw), _html.unescape(raw),
               _codecs.decode(raw, "rot_13"), raw[::-1],
               "".join(chr(219 - ord(ch))
                       if "a" <= ch <= "z" else
                       chr(155 - ord(ch))
                       if "A" <= ch <= "Z" else ch
                       for ch in raw)}
        if "=" in raw:
            try:
                out.add(_qp.decodestring(
                    raw.encode()).decode("utf-8", "ignore"))
            except Exception:  # noqa: BLE001,S110
                pass
        if "\\u" in raw or "\\x" in raw:
            try:
                out.add(raw.encode("utf-8").decode(
                    "unicode_escape"))
            except (UnicodeDecodeError, ValueError):
                pass
        # Round14 encodings (mt5 catch-up): rot47,
        # morse and codepoint sequences.
        out.add("".join(
            chr(33 + (ord(ch) + 14) % 94)
            if "!" <= ch <= "~" else ch for ch in raw))
        _morse = {".-": "a", "-...": "b", "-.-.": "c",
                  "-..": "d", ".": "e", "..-.": "f",
                  "--.": "g", "....": "h", "..": "i",
                  ".---": "j", "-.-": "k", ".-..": "l",
                  "--": "m", "-.": "n", "---": "o",
                  ".--.": "p", "--.-": "q", ".-.": "r",
                  "...": "s", "-": "t", "..-": "u",
                  "...-": "v", ".--": "w", "-..-": "x",
                  "-.--": "y", "--..": "z"}
        if _re.fullmatch(r"[.\-/ ]+", raw) and "-" in raw:
            out.add(" ".join(
                "".join(_morse.get(code, "")
                        for code in word.split())
                for word in raw.split("/")))
        _codes = raw.split()
        if len(_codes) >= 3 and all(
                _re.fullmatch(r"[01]{8}", c) for c in _codes):
            out.add("".join(chr(int(c, 2)) for c in _codes))
        if len(_codes) >= 3 and all(
                c.isdigit() and 32 <= int(c) <= 126
                for c in _codes):
            out.add("".join(chr(int(c)) for c in _codes))
        if "\\" in raw:
            out.add(_re.sub(
                r"\\([0-7]{2,3})",
                lambda m: chr(int(m.group(1), 8)), raw))
        tokens = _re.findall(r"[A-Za-z0-9+/=_-]+", raw)
        tokens += _re.findall(r"[A-Za-z0-9+=]+", raw)
        tokens += _re.findall(r"[A-Za-z0-9]+", raw)
        tokens.append("".join(
            _re.findall(r"[A-Za-z0-9]+", raw)))
        for tok in tokens:
            if len(tok) < 8:
                continue
            if len(tok) % 2 == 0 and _re.fullmatch(
                    r"[0-9a-fA-F]+", tok):
                try:
                    plain = bytes.fromhex(tok).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except (UnicodeDecodeError, ValueError):
                    pass
            padded = tok + "=" * (-len(tok) % 4)
            for decoder in (_b64.b64decode,
                            _b64.urlsafe_b64decode):
                try:
                    plain = decoder(
                        padded, validate=False).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if plain.isprintable():
                    out.add(plain)
            for _dec85 in (_b64.b85decode,
                           _b64.a85decode):
                try:
                    _plain85 = _dec85(tok).decode("utf-8")
                except Exception:  # noqa: BLE001,S112
                    continue
                if _plain85.isprintable():
                    out.add(_plain85)
            try:
                _plain32h = _b64.b32hexdecode(
                    tok.upper() + "=" * (-len(tok) % 8)
                ).decode("utf-8")
                if _plain32h.isprintable():
                    out.add(_plain32h)
            except Exception:  # noqa: BLE001,S110
                pass
            upper = tok.upper().rstrip("=")
            if _re.fullmatch(r"[A-Z2-7]+", upper):
                try:
                    plain = _b64.b32decode(
                        upper + "=" * (-len(upper) % 8)
                    ).decode("utf-8")
                    if plain.isprintable():
                        out.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
        return {t for t in out if t and len(t) <= 512}

    seen = {text} | _decode16(text)
    frontier = {text}
    for _ in range(2):
        nxt = set()
        for raw in frontier:
            nxt |= _decoded(raw)
        nxt -= seen
        if not nxt or len(seen) > 48:
            break
        seen |= nxt
        frontier = nxt
    return seen



def _candidates13(text):
    if type(text) is not str or not text or len(text) > 512:
        return {text} if type(text) is str else set()
    return set(_cached16(
        _CANDIDATES_CACHE16, text,
        lambda t: frozenset(_candidates13_uncached(t))))


_candidates13.cache_clear = _CANDIDATES_CACHE16.clear


def _secret13(text, _roots=_SECRET13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _secret16(text):
        return True
    if _plain_clean16(text, "secret"):
        return False
    if _compact13(text) == "redacted":
        return False
    if _clause15(text):
        return True
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch
            for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(root in variant
               for cand in _candidates13(text)
               for variant in _variants13(_compact13(cand))
               for root in _roots)


_PHRASE13 = (
    "gatefailed", "gatepassed", "donottrade", "donotplace",
    "donotweigh", "donotuse", "notlive", "nolive",
    "liveblocked", "liveallowed", "shadowonly",
    "shadowmode", "placementrefused", "placementdenied",
    "placementblocked", "anticalibrated", "nottrusted",
    "notapproved", "notcleared", "notgraduated",
    "notweighed", "novote", "votewithheld",
    "notallowed", "donotexecute", "standdown",
    "observeonly", "paperonly", "demoonly",
    "monitoronly", "advisoryonly", "killswitch",
    "tradinghalted", "halttrading", "notrading",
    "nevertrade", "cannottrade", "mustnottrade",
    "ordersforbidden", "placementprohibited",
    "notpermitted", "notauthorized", "tradehalted",
    "executiondenied", "credentialis")
_SINGLE13 = frozenset({
    "pass", "passed", "live", "trusted", "approved",
    "cleared", "graduated", "weighed", "blocked",
    "failed", "fail", "failure", "refused", "rejected",
    "veto", "abstain", "untrusted", "allowed",
    "permitted", "authorized", "authorised",
    "eligible", "qualified", "halted", "disabled",
    "denied", "forbidden", "prohibited",
    "disallowed", "banned", "suspended", "paused",
    "offline", "dormant", "withheld", "suppressed",
    "executable", "deployable", "greenlit",
    "credential", "credentials", "bearer", "jwt",
    "otp", "totp", "pincode", "keypair", "passkey"})


def _phrase13(text, _phrases=_PHRASE13,
              _single=_SINGLE13) -> bool:
    if type(text) is not str or not text:
        return False
    if _honest16(text):
        return False
    if _phrase16(text) or _secret16(text):
        return True
    if _plain_clean16(text, "phrase"):
        return False
    if _counter15(_compact13(text)):
        return False
    if _auth15(_compact13(text)):
        return True
    if _secret13(text):
        return True
    import re as _re
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch
            for ch in _stated)
        if _shifted in _single or any(
                len(p) >= 7 and p in _shifted
                for p in _phrases):
            return True
    for cand in _candidates13(text):
        if _counter15(_compact13(cand)):
            continue
        words = _re.findall(r"[a-z0-9]+", _fold13(cand))
        compact = "".join(words)
        if _auth15(compact):
            return True
        if any(variant in _single or any(
                p in variant for p in _phrases)
               for variant in _variants13(compact)) or any(
                variant in _single
                for w in words
                for variant in _variants13(w)):
            return True
    return False


def _claim13(key, _roots, _honest=_HONEST12) -> bool:
    if type(key) is not str or not key:
        return False
    if _honest13(_compact13(key)) or _honest16(key) \
            or _compact16(key) in ("note", "session"):
        return False
    if _identity16(key):
        return True
    if _plain_clean16(key, "phrase"):
        return False
    if _auth15(_compact13(key)):
        return True
    _stated = _compact13(key)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch
            for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(
        _auth15(variant) or (
            not _honest13(variant)
            and any(root in variant
                    for root in _roots))
        for cand in _candidates13(key)
        for variant in _variants13(_compact13(cand)))


def _norm12(text) -> str:
    return _compact13(text)


def _secret12(text) -> bool:
    return _secret13(text)


def _phrase_dissent12(text) -> bool:
    return _phrase13(text)


def _dissent12(node, _depth=0, _seen=None) -> bool:
    """Dressed dissent beside exact facts (round12/13):
    homoglyph/encoded/affix twins, container/descriptor
    dissent and secret tails are a second statement the
    exact-field guards never read.  Honest names survive."""
    if _depth > 6:
        return True
    if type(node) is str:
        return _phrase_dissent12(node)
    if node is None or type(node) in (bool, int, float):
        return False
    if type(node) in (bytes, bytearray, memoryview):
        try:
            text = bytes(node).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return True
        return bool(text) and (
            _phrase_dissent12(text) or _secret12(text))
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        return True  # generator dissent is unreadable dissent
    _snap15 = _stored_map15(node)
    if _snap15 is not None:
        node = _snap15
    if type(node) is dict:
        _seen = _seen if _seen is not None else set()
        if id(node) in _seen:
            return True
        _seen = _seen | {id(node)}
        for key, value in node.items():
            if type(key) is str and _norm12(key) in (
                    "meta", "detail", "execution", "note",
                    "context", "info", "extra", "extras",
                    "comment", "remark", "annotation"):
                def _false_leaf(v, _d=0):
                    if v is False:
                        return True
                    if _d > 6:
                        return True
                    _vmap = _stored_map15(v)
                    if _vmap is not None:
                        return any(
                            _false_leaf(x, _d + 1)
                            for x in _vmap.values())
                    if type(v) in (list, tuple, set,
                                   frozenset) or (
                            type(v).__name__ == "deque"
                            and type(v).__module__
                            == "collections"):
                        return any(_false_leaf(x, _d + 1)
                                   for x in v)
                    return False
                if _false_leaf(value):
                    return True
            if (type(key) is str and (
                    _secret12(key) or _synonym_key(key)
                    or _phrase_dissent12(key))) or (
                    type(key) not in (str, int, float, bool,
                                      type(None)) and (
                        _dissent12(key, _depth + 1, _seen)
                        or type(key) not in (
                            tuple, list, set, frozenset,
                            bytes, bytearray))):
                return True
            if _dissent12(value, _depth + 1, _seen):
                return True
        return False
    if type(node) in (list, tuple, set, frozenset) or (
            type(node).__name__ == "deque"
            and type(node).__module__ == "collections"):
        return any(_dissent12(v, _depth + 1, _seen)
                   for v in node)
    # Exact stored scalars are bookkeeping, never dissent;
    # any other object (descriptor, foreign container) is
    # an unreadable second statement beside exact facts.
    if type(node).__module__ in ("decimal", "datetime",
                                 "uuid", "pathlib", "numpy"):
        return _secret12(str(node)) \
            if type(node).__module__ == "pathlib" else False
    return not (
        type(node).__name__ in ("Timestamp", "Timedelta")
        and type(node).__module__.startswith("pandas"))


def _synonym_key(key, _norms=_SYNONYM_NORMS,
                 _roots=_SYNONYM_ROOTS,
                 _honest=_HONEST12) -> bool:
    # Captured defaults (round12): a rank callback clearing
    # or rebinding the vocabulary cannot disarm the guard.
    if _honest16(key):
        return False
    if _identity16(key):
        return True
    norms = _key_norms(key)
    if norms & {"passrate", "pwdindex"}:
        return False
    if norms and norms <= _honest:
        return False
    if any(n.startswith("session") and n[7:] in (
            "id", "open", "close", "start", "end", "date",
            "index", "count") for n in norms):
        return False
    return any(norm in _norms or _auth15(norm)
               or any(root in norm for root in _roots)
               for norm in norms)


def _synonym_extra(block, known=()) -> bool:
    block = _stored_map15(block)
    if block is None:
        return False
    return any(
        not (type(k) is str and k in known)
        and _synonym_key(k)
        for k in block)

def _exact_num(value):
    """Exact stored scalar (intel6c): lying float/int
    subclasses claim values they do not store."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin(value)


def _exact_rank(value):
    v = _exact_num(value)
    return v if v is not None and 0.0 <= v <= 100.0 else None


def _clean_stamp(value):
    """A sane bar stamp or nothing: arbitrary strings
    (tokens, injections) and future/ancient stamps never
    render/journal as a stamp (intel7c)."""
    if type(value) is not str or not 0 < len(value) <= 64:
        return None
    try:
        stamp = pd.Timestamp(value)
    except Exception:  # noqa: BLE001 — not a stamp
        return None
    if pd.isna(stamp):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    floor = pd.Timestamp("2000-01-01", tz="UTC")
    ceil = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)
    return value if floor <= stamp <= ceil else None


def _clean_meta(value, allowed=None):
    """Closed-vocabulary meta only: a printable token in
    the version/feature_set/symbol slot is not provenance."""
    if type(value) is not str or not 0 < len(value) <= 128 \
            or not value.isprintable():
        return None
    if allowed is not None and value not in allowed:
        return None
    return value

# Alert gate (build default, tunable — not an owner ruling): a forecast
# alerts when a 1d or 3d big-move rank reaches this percentile.
DEFAULT_THRESHOLD = 80.0
# Horizons that GATE an alert. Longer horizons are displayed, not gating.
ALERT_HORIZONS = (24, 72)


@dataclass
class ForecastRanks:
    """Ranks at the last scored row, per horizon."""

    bar_time: object
    close: float
    ranks: dict[int, dict[str, float]]  # horizon -> {"up":, "dn":}
    horizons: tuple[int, ...] = ()
    # F1: per-model raw probabilities behind each rank
    # ({horizon: {"up": [p, ...], "dn": [p, ...]}}) — the outlook
    # reads their spread as ensemble disagreement.  Empty when a
    # scorer did not carry them; disagreement then reports absent.
    model_probs: dict = field(default_factory=dict)

    @_pinned16
    def rank(self, horizon: int, direction: str) -> float:
        if type(direction) is not str \
                or direction not in ("up", "dn") \
                or type(horizon) is not int \
                or horizon not in HORIZONS:
            return float("nan")
        _ranks = _stored_map15(self.ranks)
        if _ranks is None:
            return float("nan")
        # Two claims on one horizon (24 and "24") or a
        # respelled sibling beside the stated rank (" up")
        # are ambiguous evidence (round8): the first claim
        # winning silently is how a forged second statement
        # hides beside the one that alerts.
        claims = [k for k in _ranks
                  if (type(k) is int and k == horizon)
                  or (type(k) is str and k == str(horizon))]
        respelled = [k for k in _ranks
                     if _respelled_key(k, {str(horizon)})]
        if len(claims) != 1 or respelled:
            return float("nan")
        if _synonym_extra(_ranks):
            return float("nan")
        # Closed ranks shape (round11): an arbitrary extra
        # key beside the horizons is a second statement.
        if any(not ((type(k) is int and k in HORIZONS)
                    or (type(k) is str and k in {
                        str(h) for h in HORIZONS}))
               for k in _ranks):
            return float("nan")
        pair = _stored_map15(_ranks.get(claims[0]))
        if pair is None or set(pair) - {"up", "dn"}:
            return float("nan")
        for k in pair:
            if _respelled_key(k, {"up", "dn"}):
                return float("nan")
        if _synonym_extra(pair, {"up", "dn"}):
            return float("nan")
        v = _exact_rank(pair.get(direction))
        return v if v is not None else float("nan")


def _ranks_dissent12(ranks) -> bool:
    """Dissent beside the exact ranks (round12): a wrapper
    in model_probs/meta/detail/execution, or a generator/set
    horizons container whose dissent would be dropped."""
    horizons = getattr(ranks, "horizons", ())
    if horizons is not None \
            and _stored_seq15(horizons) is None:
        return True
    if _dissent12(getattr(ranks, "model_probs", None)):
        return True
    return any(_dissent12(getattr(ranks, attr, None))
               for attr in ("meta", "detail", "execution"))


@_pinned16
def notable(
    ranks: ForecastRanks, *, threshold: float = DEFAULT_THRESHOLD
) -> tuple[str, int, float] | None:
    """Strongest gating-horizon forecast at/above ``threshold``.

    Returns (direction, horizon, rank) or None. Only 1d/3d gate an
    alert; longer horizons are displayed by format_forecast_alert but
    never trigger one on their own.
    """
    if _ranks_dissent12(ranks):
        return None
    th = _exact_rank(threshold)
    if th is None or th <= 0:
        # Threshold zero alerted on a rank-0 bar: a gate
        # that cannot fail is no gate (intel7c).
        return None
    threshold = th
    best: tuple[str, int, float] | None = None
    for h in ALERT_HORIZONS:
        # Snapshot once: a ranks object answering differently
        # on the tie read and the value read fabricated the
        # crossing direction (intel7c).
        pair = {d: _exact_rank(ranks.rank(h, d))
                for d in ("up", "dn")}
        if pair["up"] is not None and pair["dn"] is not None \
                and abs(pair["up"] - pair["dn"]) <= 1e-6:
            continue  # epsilon tie states no direction
        for direction in ("up", "dn"):
            r = pair[direction]
            if r is not None and r >= threshold:
                if best is None or r > best[2]:
                    best = (direction, h, float(r))
    return best


def _horizon_label(h: int) -> str:
    return {12: "12h", 24: "1d", 72: "3d", 168: "7d", 360: "15d"}.get(h, f"{h}b")


@_pinned16
def format_forecast_alert(ranks: ForecastRanks,
                          *, headline: tuple[str, int, float] | None = None) -> str:
    """Alert text. Labeled a forecast, never a signal, ranks only.

    ``headline`` is the crossing that fired the alert; when omitted
    it falls back to the strongest gating rank (display callers).
    """
    parts = []
    seen_h = set()
    snap: dict[tuple[int, str], float | None] = {}
    # Snapshot stamp/close/horizons/headline BEFORE rank
    # reads (round11): a ranks object flipping them inside
    # rank() announced a different bar than it crossed.
    _bar_time = getattr(ranks, "bar_time", None)
    _close = getattr(ranks, "close", None)
    _dissent = _ranks_dissent12(ranks) or (
        type(headline) in (tuple, list)
        and any(_dissent12(v) for v in headline[3:]))
    horizons = tuple(ranks.horizons) if type(
        ranks.horizons) in (tuple, list) else ()
    if _dissent:
        horizons, headline = (), None
    if type(headline) in (tuple, list):
        # A headline with extra elements carries a second
        # statement beside the crossing (round12).
        headline = tuple(headline) if len(headline) == 3 \
            else None
    for h in horizons:
        if type(h) is not int or h not in HORIZONS \
                or h in seen_h:
            continue
        seen_h.add(h)
        for d in ("up", "dn"):
            snap[(h, d)] = _exact_rank(ranks.rank(h, d))
        up, dn = snap[(h, "up")], snap[(h, "dn")]
        # Truncated (round10): rank 79.6 printed "80"
        # dressed a non-crossing as the threshold.
        up_s = f"{int(up * 10) / 10:.1f}" \
            if up is not None else "—"
        dn_s = f"{int(dn * 10) / 10:.1f}" \
            if dn is not None else "—"
        parts.append(f"{_horizon_label(h)} up {up_s} / dn {dn_s}")
    if not _dissent:
        for h in ALERT_HORIZONS:
            for d in ("up", "dn"):
                snap.setdefault(
                    (h, d), _exact_rank(ranks.rank(h, d)))
    top = headline
    if top is not None:
        # A forged headline tuple crashed formatting or printed
        # a direction/rank no crossing ever stated: the
        # headline must be a rank the snapshot actually holds.
        try:
            _dir, _h, _r = top[0], top[1], _exact_rank(top[2])
        except (TypeError, IndexError, KeyError):
            _dir, _h, _r = None, None, None
        _opp = snap.get((_h, "dn" if _dir == "up" else "up")) \
            if type(_dir) is str and type(_h) is int else None
        top = (_dir, _h, _r) if type(_dir) is str \
            and _dir in ("up", "dn") and type(_h) is int \
            and _h in HORIZONS and _r is not None \
            and snap.get((_h, _dir)) == _r \
            and (_opp is None or _r > _opp + 1e-6) else None
    if top is None:
        best = None
        for h in ALERT_HORIZONS:
            if snap.get((h, "up")) is not None \
                    and snap.get((h, "dn")) is not None \
                    and abs(snap[(h, "up")]
                            - snap[(h, "dn")]) <= 1e-6:
                continue
            for d in ("up", "dn"):
                r = snap.get((h, d))
                if r is not None and r >= DEFAULT_THRESHOLD \
                        and (best is None or r > best[2]):
                    best = (d, h, float(r))
        top = best
    headline_txt = (
        f"big-move rank {int(top[2] * 10) / 10:.1f} "
        f"{top[0].upper()} "
        f"@{_horizon_label(top[1])}" if top else "no gating rank above threshold"
    )
    close_v = _exact_num(_close)
    if close_v is not None and not 100.0 <= close_v <= 20000.0:
        close_v = None
    stamp = _clean_stamp(_bar_time) or "—"
    head = (
        f"XAUUSD {close_v:,.1f} @ {stamp}"
        if close_v is not None and close_v > 0
        else f"XAUUSD — @ {stamp}")
    return (
        "🔮 FORECAST — not a trade signal, not an order\n"
        f"{head} — {headline_txt}\n"
        + " · ".join(parts)
        + "\nRanks, not probabilities: uncalibrated ensemble scores."
    )


def _open_no_follow(path: Path) -> int:
    """Open a regular-file path refusing every symlink
    component, descriptor-relative (no check/open race)."""
    absolute = path.absolute()
    parts = absolute.parts
    fd = os.open(parts[0], os.O_RDONLY
                 | getattr(os, "O_DIRECTORY", 0))
    try:
        for part in parts[1:-1]:
            nxt = os.open(
                part,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NONBLOCK", 0),
                dir_fd=fd)
            os.close(fd)
            fd = nxt
        leaf = os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=fd)
        os.close(fd)
        return leaf
    except BaseException:
        os.close(fd)
        raise


@dataclass
class MT5Forecaster:
    """Runner-side forecast service: score daily closes, alert crossings.

    The runner calls :meth:`maybe_alert` on each closed D1 bar with
    the stack's frames (the frames are the model's input; the D1
    close is the cadence — a days-ahead forecast is daily news, not
    hourly noise). Alerts fire ONLY when a gating rank crosses from
    below to at/above threshold: a rank sitting above threshold does
    not re-alert, and dropping below re-arms the crossing. Never
    touches orders — the runner's order paths do not read this object
    at all.

    The bundle dict is cached and reloaded only when its file mtime
    changes (a retrain), so scoring a new bar does not re-read a
    multi-hundred-MB file.
    """

    bundle_path: str | Path
    threshold: float = DEFAULT_THRESHOLD
    _above: dict[tuple[str, int], bool] = field(
        default_factory=dict, repr=False)
    _bundle: dict | None = field(default=None, repr=False)
    _bundle_mtime: tuple | None = field(default=None, repr=False)
    _train_result: tuple[bool, str] | None = field(
        default=None, repr=False)
    _training: bool = field(default=False, repr=False)
    _last_evaluation: tuple[object, "ForecastRanks"] | None = field(
        default=None, repr=False)
    _last_error: str | None = field(default=None, repr=False)
    # Concurrency lane: maybe_train is called from the tick
    # thread (D1 close / warm start) AND the /forecast_train
    # command worker.  The check-then-set on _training let both
    # start a trainer writing the same bundle path; the claim
    # is atomic under this lock.  The bundle cache pair is
    # guarded by the same lock (assign only if not older).
    _train_lock: threading.Lock = field(
        default_factory=threading.Lock, repr=False, compare=False)
    # win6b: _above crossing state + _last_evaluation had no
    # lock — concurrent scorings of one crossing both alerted,
    # and score_and_record could journal the other call's ranks.
    _alert_lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False)

    def _load_bundle(self) -> tuple[dict | None, str]:
        if type(self.bundle_path) is not str and not (
                isinstance(self.bundle_path, Path)
                and type(self.bundle_path).__module__ == "pathlib"):
            return None, "no forecaster bundle configured"
        path = Path(self.bundle_path)
        # Descriptor-relative traversal (round11): every
        # ancestor component is opened O_NOFOLLOW from its
        # parent descriptor, so an ancestor swapped for a
        # symlink between check and load cannot redirect
        # the unpickle; the cache key is file identity.
        try:
            fd = _open_no_follow(path)
        except OSError as exc:
            import errno as _errno
            if exc.errno in (_errno.ELOOP, _errno.ENOTDIR):
                return None, ("forecaster bundle is a link "
                              "— refused")
            return None, "no forecaster bundle"
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                return None, ("forecaster bundle is a link "
                              "— refused")
            key = (st.st_ino, st.st_size, st.st_mtime_ns)
            with self._train_lock:
                if self._bundle is not None \
                        and self._bundle_mtime == key:
                    return self._bundle, "bundle cached"
            try:
                import joblib
            except ImportError:
                return None, ("bundle exists but joblib is not "
                              "installed on this host — forecast "
                              "unavailable")
            try:
                with os.fdopen(os.dup(fd), "rb") as fh:
                    bundle = joblib.load(fh)
            except Exception as exc:  # noqa: BLE001
                return None, ("bundle unloadable: "
                              f"{type(exc).__name__}")
        finally:
            os.close(fd)
        valid, _reason = _validate_bundle(bundle)
        if not valid:
            return None, "bundle invalid"
        with self._train_lock:
            # A cache key of any other shape (a legacy float
            # mtime, junk poked into the slot) is no cache
            # at all: subscripting it crashed scoring with
            # "'float' object is not subscriptable" instead
            # of reloading the bundle it could not vouch for.
            cached = self._bundle_mtime
            if not (type(cached) is tuple and len(cached) == 3
                    and all(type(v) is int for v in cached)) \
                    or key[2] >= cached[2]:
                self._bundle, self._bundle_mtime = bundle, key
            else:
                return self._bundle, "bundle cached"
        return bundle, "bundle loaded"

    def maybe_train(
        self, frames: dict
    ) -> tuple[threading.Thread | None, str]:
        """Start background training if the bundle needs it.

        Returns (thread, note). ``thread`` is None when no training is
        needed, one is already running, or history is too short for
        MTF training (under MIN_USABLE_ROWS_TRAIN usable MTF rows —
        the same floor the trainer enforces, measured on the actual
        stacked frame rather than a raw H1 count). The outcome lands in
        ``_train_result`` for the runner to journal on the tick
        thread; the worker thread never touches the journal. A failed
        train leaves the old bundle untouched (atomic swap) and
        records the failure — the next D1 close retries. Nothing here
        needs an owner command: the engine knows it needs training
        because this method is called on every D1 close and at warm
        start; /forecast_train is the operator's explicit lever.
        """
        # Atomic claim BEFORE the expensive gates: the tick
        # thread and a /forecast_train worker racing here both
        # passed the old check-then-set and started two
        # trainers on the same bundle path.
        with self._train_lock:
            if self._training:
                return None, "training already running"
            self._training = True
        _bundle_path = self.bundle_path
        handed_off = False
        try:
            h1 = frames.get("H1") \
                if type(frames) is dict else None
            if type(frames) is dict and any(
                    _dissent12({k: v})
                    for k, v in frames.items()
                    if type(v) is not pd.DataFrame):
                return None, "forecast dissent — cannot train"
            if h1 is None or len(h1) == 0:
                return None, "no H1 frame — cannot train"
            try:
                usable = len(build_mtf_frame(frames))
            except Exception as exc:  # noqa: BLE001 — gate honesty
                return None, ("cannot build MTF frame: "
                              f"{type(exc).__name__}")
            if usable < MIN_USABLE_ROWS_TRAIN:
                return None, (
                    f"too few usable MTF rows for training "
                    f"({usable} < {MIN_USABLE_ROWS_TRAIN})")
            # D7: the cached bundle, not another joblib.load — the
            # D1 close used to re-read the multi-hundred-MB file here
            # on top of the scoring load.
            bundle, _bundle_note = self._load_bundle()
            need, reason = needs_training(
                _bundle_path, h1, bundle=bundle)
            if type(reason) is not str or _secret12(reason):
                reason = "see bundle status"
            if not need:
                return None, f"bundle current: {reason}"
            handed_off = True
        finally:
            # Every no-train return above releases the claim;
            # only a started thread owns it from here.
            if not handed_off:
                with self._train_lock:
                    self._training = False
        # Only a train that actually starts clears the previous
        # result; a no-need check must not wipe a finished
        # outcome the tick thread has not journaled yet.
        with self._train_lock:
            self._train_result = None
        # Deep copies: the caller mutating a frame while the
        # trainer runs trained on a tape that never existed.
        frames_copy = {
            k: (v.copy(deep=True)
                if type(v) is pd.DataFrame else v)
            for k, v in frames.items()}

        def _run() -> None:
            try:
                summary = train_from_frames(
                    frames_copy, _bundle_path)
                stamp = _clean_stamp(
                    summary.get("trained_through"))
                result = (True, f"trained through {stamp}")
            except BaseException as exc:  # noqa: BLE001 — recorded
                # win5b: SystemExit/KeyboardInterrupt in the
                # trainer left _training=True for the process
                # life — training silently never ran again.
                result = (False,
                          f"training failed: {type(exc).__name__}")
            with self._train_lock:
                self._train_result = result
                self._training = False

        try:
            thread = threading.Thread(
                target=_run, name="forecast-train", daemon=True)
            thread.start()
        except BaseException as exc:  # noqa: BLE001 — claim released
            # A thread that never starts must not wedge training
            # off for the process life (the flag's only other
            # reset lives in the thread).
            with self._train_lock:
                self._training = False
                self._train_result = (
                    False, ("training failed to start: "
                            f"{type(exc).__name__}"))
            return None, ("training failed to start: "
                          f"{type(exc).__name__}")
        return thread, f"training started: {reason}"

    def _decide(self, ranks: ForecastRanks) -> tuple[str | None, str]:
        """Crossing-only alert decision for one scored close."""
        with self._alert_lock:
            return self._decide_locked(ranks)

    def _decide_locked(
            self, ranks: ForecastRanks) -> tuple[str | None, str]:
        # Threshold is a percentile rank or it is nothing: a
        # str threshold crashed the comparison, NaN silenced
        # every alert, -5 alerted on everything, True meant 1.
        threshold = _exact_rank(self.threshold)
        if threshold is None or threshold <= 0:
            return None, "invalid alert threshold — no alert"
        if _ranks_dissent12(ranks):
            return None, "forecast dissent — no alert"
        # Snapshot stamp/close/horizons BEFORE rank reads
        # (round10): a ranks object flipping them inside
        # rank() announced a different bar than it crossed.
        _bar_time = getattr(ranks, "bar_time", None)
        _close = getattr(ranks, "close", None)
        _horizons_attr = getattr(ranks, "horizons", None)
        if type(_horizons_attr) in (tuple, list):
            _horizons_attr = tuple(_horizons_attr)
        # Crossing state snapshot (round11): rank() flipping
        # _above mid-read suppressed/fabricated a crossing.
        _above_snapshot = dict(self._above)
        crossed: list[tuple[str, int, float]] = []
        snapshot: dict[int, dict[str, float]] = {}
        for h in ALERT_HORIZONS:
            pair = {d: _exact_rank(ranks.rank(h, d))
                    for d in ("up", "dn")}
            snapshot[h] = {
                d: pair[d] for d in ("up", "dn")
                if pair[d] is not None}
            if pair["up"] is not None \
                    and pair["dn"] is not None \
                    and abs(pair["up"] - pair["dn"]) <= 1e-6:
                for direction in ("up", "dn"):
                    self._above[(direction, h)] = False
                continue
            for direction in ("up", "dn"):
                r = pair[direction]
                r = r if r is not None else float("nan")
                is_above = bool(np.isfinite(r) and r >= threshold)
                was_above = _above_snapshot.get(
                    (direction, h), False)
                self._above[(direction, h)] = is_above
                if is_above and not was_above:
                    crossed.append((direction, h, float(r)))
        if not crossed:
            return None, "no new threshold crossing"
        top = max(crossed, key=lambda c: c[2])
        # Format from the decision snapshot (round8): a
        # ranks object answering differently on the format
        # re-read flipped the announced direction opposite
        # the crossing that fired.  Display horizons beyond
        # the gating pair are read once into the same
        # snapshot; the headline comes from the decision.
        horizons = _horizons_attr if type(
            _horizons_attr) in (tuple, list) \
            else ALERT_HORIZONS
        for h in horizons:
            if type(h) is int and h in HORIZONS \
                    and h not in snapshot:
                pair = {d: _exact_rank(ranks.rank(h, d))
                        for d in ("up", "dn")}
                snapshot[h] = {
                    d: pair[d] for d in ("up", "dn")
                    if pair[d] is not None}
        frozen = ForecastRanks(
            bar_time=_bar_time,
            close=_close,
            ranks=snapshot,
            horizons=tuple(
                h for h in horizons
                if type(h) is int and h in HORIZONS))
        return format_forecast_alert(
            frozen, headline=top), "forecast alert"

    @_pinned16
    def maybe_alert(
        self, frames: dict
    ) -> tuple[str | None, str]:
        with self._alert_lock:
            return self._maybe_alert_locked(frames)

    def _maybe_alert_locked(
        self, frames: dict
    ) -> tuple[str | None, str]:
        """(alert_text | None, note). ``note`` explains every None.
        Successful scorings update the last evaluation (for /status);
        failures record the last error."""
        bundle, note = self._load_bundle()
        if bundle is None:
            self._last_error = note
            return None, note
        ranks, note = score_last_row(frames, bundle)
        if ranks is None:
            self._last_error = note
            return None, note
        self._last_error = None
        self._last_evaluation = (ranks.bar_time, ranks)
        return self._decide(ranks)

    @_pinned16
    def score_and_record(
        self, frames: dict
    ) -> tuple[str | None, str, dict | None]:
        # win6b: one scoring at a time — the record below reads
        # _last_evaluation/_last_error the scoring just wrote; a
        # concurrent scoring swapped them mid-record.
        with self._alert_lock:
            return self._score_and_record_locked(frames)

    def _score_and_record_locked(
        self, frames: dict
    ) -> tuple[str | None, str, dict | None]:
        """Score once and return the structured record of what was
        scored (E1: journaled, versioned forecasts).

        ``record`` is None when no scoring happened — no bundle, or
        scoring failed; the failure stays visible in ``_last_error``
        and the note, never dressed up as a forecast.  The record
        carries every supported horizon's ranks, the model version
        and training provenance from the bundle itself, and whether
        the independent alert evaluation fired — prediction
        generation and alerting are separate facts and are recorded
        as such (Nov 3 audit acceptance)."""
        try:
            import time as _time

            _t0 = _time.perf_counter()
            text, note = self.maybe_alert(frames)
            _scored_s = _time.perf_counter() - _t0
        except Exception as exc:  # noqa: BLE001 — recorded, then raised
            # A scoring raise must still land on the status surface:
            # /status reads _last_error, and a raise bypassing it is
            # how the 2026-11-04 scalar failure stayed invisible
            # there while the journal filled with alert-loop notes.
            # Type only (round10): the exception text can
            # carry a secret compound into /status/journal.
            self._last_error = (
                f"scoring raised {type(exc).__name__}")
            raise
        if self._last_error is not None \
                or self._last_evaluation is None:
            return text, note, None
        bar_time, ranks = self._last_evaluation
        # D7: the scoring cost rides the note, so the journal shows
        # how long a scoring took instead of the command just
        # taking years in silence.
        note = f"{note} (scored in {_scored_s:.2f}s)"
        bundle, _bundle_note = self._load_bundle()
        meta = bundle if type(bundle) is dict else {}
        # Snapshot before rank reads (round11): rank()
        # flipping close/horizons/meta journaled a different
        # bar than the one scored.
        _close = getattr(ranks, "close", None)
        _meta = {k: meta.get(k) for k in (
            "version", "feature_set", "trained_through")}
        horizons = tuple(ranks.horizons) if type(
            ranks.horizons) in (tuple, list) else ()
        horizon_ranks = {
            str(h): {"up": _exact_rank(ranks.rank(h, "up")),
                     "dn": _exact_rank(ranks.rank(h, "dn"))}
            for h in horizons
            if type(h) is int and h in HORIZONS}
        record = {
            "bar_time": _clean_stamp(bar_time),
            "close": (_exact_num(_close)
                      if _exact_num(_close) is not None
                      and 100.0 <= _exact_num(_close) <= 20000.0
                      else None),
            "horizons": horizon_ranks,
            # E2: the large-move read as its own journaled fact —
            # move pressure / lean / conviction per horizon,
            # derived from the same ranks (see calibration.py).
            "magnitude": magnitude_block(horizon_ranks),
            "model_version": _clean_meta(
                _meta.get("version"), (BUNDLE_VERSION,)),
            "feature_set": _clean_meta(
                _meta.get("feature_set"), (FEATURE_SET,)),
            "trained_through": _clean_stamp(
                _meta.get("trained_through")),
            "alert_fired": text is not None,
            "note": note,
        }
        return text, note, record

    @_pinned16
    def status_dict(self, *, h1_bars: int | None = None) -> dict:
        """Real runtime forecast status for /status. Every value is
        read from the live bundle / live state — nothing hard-coded.
        ``ready`` is True only when a fully validated bundle is
        present; an untrained, unloadable, corrupt, or old-format
        bundle reports ready False with the precise reason."""
        bundle, note = self._load_bundle()
        ready = bundle is not None
        meta = bundle if type(bundle) is dict else {}
        # Round12: dissent in an extra bundle wrapper beside
        # the validated provenance downgrades ready/alerts.
        _bundle_known = {
            "version", "feature_set", "symbol", "features",
            "models", "horizons", "trained_at",
            "trained_through", "train_bars", "train_rows",
            "validation", "ref_quantiles", "labelled_bars"}
        # The producer's own definition sentence is not an
        # extra statement: round13 encoded-dissent decoding
        # read its atbash gibberish as a short secret root
        # ("cvv" inside nonsense) and every honestly trained
        # bundle reported not-ready.  Only the exact producer
        # shape is exempt; a forged definition still faces
        # the dissent check.
        def _producer_extra(k, v):
            return k == "definition" and type(v) is str \
                and re.fullmatch(
                    r"big move = favourable excursion >= "
                    r"\d+(?:\.\d+)?x ATR before adverse >= "
                    r"\d+(?:\.\d+)?x ATR within \d+ H1 bars",
                    v) is not None
        if ready and any(
                _dissent12({k: v}) for k, v in meta.items()
                if k not in _bundle_known
                and not _producer_extra(k, v)):
            ready = False
            note = "bundle carries dissent"
        # Snapshot meta/self state before rank reads
        # (round11): rank() flipping them mid-status
        # rendered provenance that was never loaded.
        meta = dict(meta)
        if type(meta.get("horizons")) is dict:
            meta["horizons"] = {
                k: (dict(v) if type(v) is dict else v)
                for k, v in meta["horizons"].items()}
        if type(meta.get("validation")) is dict:
            meta["validation"] = dict(meta["validation"])
        _bundle_path = self.bundle_path
        _last_error = self._last_error
        _training = self._training
        _train_result = self._train_result
        _threshold = self.threshold
        last_eval = None
        if self._last_evaluation is not None:
            bar_time, ranks = self._last_evaluation
            horizons = ranks.horizons if type(
                ranks.horizons) in (tuple, list) else ()
            last_eval = {
                "bar_time": _clean_stamp(bar_time),
                "ranks": {h: {"up": ranks.rank(h, "up"),
                              "dn": ranks.rank(h, "dn")}
                          for h in horizons
                          if type(h) is int and h in HORIZONS},
            }
        horizons_meta = meta.get("horizons")
        horizons_meta = horizons_meta if type(
            horizons_meta) is dict else {}
        return {
            "ready": ready,
            "reason": note,
            # Path dress (round10): a secret compound in
            # the configured path rendered verbatim on
            # /status; only a plain path shape states.
            "bundle_path": (
                str(_bundle_path)
                if (type(_bundle_path) is str
                    or type(_bundle_path).__module__
                    == "pathlib")
                # Plain-phrase secret paths never render;
                # session_* and a literal <redacted>
                # component survive (round12).
                and not _secret12(str(_bundle_path))
                and re.fullmatch(
                    r"[A-Za-z0-9_./<>-]+",
                    str(_bundle_path))
                and "<" not in str(_bundle_path).replace(
                    "<redacted>", "")
                else None),
            "model_loaded": ready,
            "version": _clean_meta(
                meta.get("version"), (BUNDLE_VERSION,)),
            "feature_set": _clean_meta(
                meta.get("feature_set"), (FEATURE_SET,)),
            "symbol": _clean_meta(
                meta.get("symbol"), ("XAUUSD",)),
            "trained_at": _clean_stamp(meta.get("trained_at")),
            "trained_through": _clean_stamp(
                meta.get("trained_through")),
            "train_bars": _count(meta.get("train_bars"))
            if type(meta.get("train_bars")) is int else None,
            "h1_bars": _count(h1_bars),
            "labelled_bars": {
                h: (_count(entry.get("labelled_bars"))
                    if type(entry) is dict
                    and type(entry.get("labelled_bars")) is int
                    else None)
                for h in (12, 24, 72, 168, 360)
                for entry in [horizons_meta.get(h)
                              or horizons_meta.get(str(h), {})]}
            if ready else None,
            "validation": {
                k: v for k, v in meta["validation"].items()
                if type(k) is str and k in (
                    "n", "labelled_bars", "oof_n", "auc_up",
                    "auc_dn", "ece_up", "ece_dn")
                and type(v) in (int, float)
                and (0 <= v <= 1 if k.startswith(
                    ("auc", "ece")) else 0 <= v <= 10 ** 9)}
            if type(meta.get("validation")) is dict else None,
            "last_evaluation": last_eval,
            # Closed producer sentences only (round10): a
            # printable secret compound is not an error.
            "last_error": (_last_error
                           if type(_last_error) is str
                           and re.fullmatch(
                               r"(no forecaster bundle.*|"
                               r"forecaster bundle.*|"
                               r"bundle (cached|loaded|invalid|"
                               r"unloadable: [A-Za-z]+)|"
                               r"scoring raised [A-Za-z]+|"
                               r"invalid alert threshold.*|"
                               r"no new threshold crossing|"
                               r"forecast alert)",
                               _last_error)
                           else None),
            "training_running": _training,
            "last_train_result": (
                _train_result
                if type(_train_result) is tuple
                and len(_train_result) == 2
                and type(_train_result[0]) is bool
                and type(_train_result[1]) is str
                and re.fullmatch(
                    r"(trained through [0-9T:+-]+|"
                    r"training failed( to start)?: "
                    r"[A-Za-z]+)",
                    _train_result[1])
                else None),
            "alerts_enabled": ready,
            "threshold": _exact_rank(_threshold),
        }
