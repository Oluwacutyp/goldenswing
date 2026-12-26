"""Genuine multi-timeframe forecast core.

The forecast is built from the engine's ACTUAL timeframe stack —
M5, M15, H1, H4, D1 closed bars from MT5 — not from one H1 frame
with higher timeframes resampled out of it. H1 bars cannot
reconstruct M5/M15 candle detail, and resampled H4/D1 context is
not the engine's real H4/D1 frames. Every feature below is
trailing-only (computed from bars at or before the row's time),
aligned to H1 row times by as-of merge, so no feature ever reads
a future bar. Labels still count H1 bars (horizons are defined in
H1 bars), but their inputs are multi-timeframe.

Bundle format v3 ("forecast-bundle-v3", feature_set "mtf-v3").
mtf-v2 (gap-sweep): _atr is the canonical Wilder ATR
(live/atr.atr_series); mtf-v1 used a simple rolling mean under a
"Wilder-style" docstring, so v1 bundles are refused and retrained
rather than scored against a different feature distribution.
mtf-v3 (forecast honesty round 2): stamp alignment. Live stack
frames are OPEN-stamped (MT5 bar opens; hierarchy._causal_window
stamp="open" is the same convention) while the gate's resampled
frames are CLOSE-stamped. The as-of merge compared stamps
directly, so live training rows read the H4/D1 bar containing
their decision instant — closing up to +3h/+23h after it — while
the closed-only serving row could not: train/serve skew on 18 of
51 columns. Frames are now normalized to close stamps at entry
(``stamp="open"`` default, the stack convention; the gate passes
``stamp="close"``), and v2 bundles — trained on leaked features —
are refused and retrained.
Ranks are percentiles of a fresh score against the TRAINING rows'
score distribution (reference quantiles stored in the bundle), so
a single fresh row can be scored without a history frame.
"""

from __future__ import annotations

import datetime
import re as _re16
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ._guard import (
    atomic_write,
    bare_secret15,
    check_output_path,
    class_labels,
    decoded_forms14,
    decoded_forms15,
    forged_dissent15,
    forged_key15,
    frame_arrays,
    mapping_layers15,
    model_ok,
    pos_int,
    prob_array,
    proba_ok,
    restore_modules,
    sequence_items15,
    snapshot_modules,
    stamps_sane,
    stored_mapping15,
)
from ._guard import count as _count
from ._guard import unit as _unit
from .labels import HORIZONS, build_labels_for_horizon, spec_for
from .structure import chop_member, structure_member
from .walkforward import make_models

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

_PIN_PARTNERS16 = (
    "goldenswing.forecast.structure",)


BUNDLE_VERSION = "forecast-bundle-v3"
FEATURE_SET = "mtf-v3"

# Timeframes the forecast reads, in stack-frame key form.
MTF_TFS = ("M5", "M15", "H1", "H4", "D1")

#: Bar duration per TF (minutes), for open->close stamp
#: normalization. Mirrors live.hierarchy.TF_MINUTES for the TFs
#: with a fixed duration; MN1 is calendar-exact and never a
#: forecast input, so it is absent rather than approximated.
TF_MINUTES = {"M1": 1.0, "M3": 3.0, "M5": 5.0, "M15": 15.0,
              "M30": 30.0, "H1": 60.0, "H2": 120.0, "H4": 240.0,
              "D1": 1440.0, "W1": 10080.0}


def _splice_present(close, sound) -> bool:
    """A foreign-scale segment spliced into the tape (round11):
    gold never jumps 1.5x between adjacent bars; segments
    other than the longest are another instrument."""
    ok = sound & np.isfinite(close) & (close > 0)
    idx = np.flatnonzero(ok)
    if len(idx) < 3:
        return False
    vals = close[idx]
    ratio = vals[1:] / vals[:-1]
    jumps = np.flatnonzero((ratio > 1.5) | (ratio < 2.0 / 3.0))
    if not len(jumps):
        return False
    # A splice is a SEGMENT (>=3 bars) of another tape; a 1-2
    # bar spike is a bad tick / leak-probe poison inside gold
    # scale (fixture-blessed, stamp-alignment) and the scale
    # checks above already bound it.
    bounds = np.concatenate([[0], jumps + 1, [len(idx)]])
    sizes = np.diff(bounds)
    home = int(np.argmax(sizes))
    return bool(any(sizes[i] >= 3 for i in range(len(sizes))
                    if i != home))


def _exact_scalar(value) -> bool:
    return type(value) in (int, float) or (
        isinstance(value, (np.integer, np.floating))
        and type(value).__module__ == "numpy")


def _is(value, target: str) -> bool:
    return type(value) is str and value == target


def _canon_horizon(key) -> int | None:
    """Exact int or exact ASCII digit string; fullwidth /
    leading-zero / lying-subclass respellings mint nothing."""
    if type(key) is int:
        return key if 0 < key <= 10 ** 9 else None
    if isinstance(key, np.integer) \
            and type(key).__module__ == "numpy":
        v = int(key)
        return v if 0 < v <= 10 ** 9 else None
    if type(key) is str and key.isascii() and key.isdigit() \
            and len(key) <= 10 and str(int(key)) == key:
        return int(key)
    return None


def _masked(obj) -> bool:
    """Masked arrays: np.asarray silently drops the mask and
    reads the hidden stored values as measurements."""
    return isinstance(obj, np.ma.MaskedArray)


_TF_CONFUSABLES = {"Н": "H", "М": "M", "Η": "H", "Μ": "M",
                   "Ꭰ": "D", "Ð": "D", "Ŵ": "W"}
_TF_LEET = {"MS": "M5", "HI": "H1", "HL": "H1", "DI": "D1",
            "DL": "D1", "1H": "H1", "4H": "H4", "2H": "H2",
            "5M": "M5", "15M": "M15", "30M": "M30", "1D": "D1",
            "1W": "W1", "3M": "M3", "1M": "M1"}


_TF_SYNONYMS = {
    "HOURLY": "H1", "DAILY": "D1", "WEEKLY": "W1",
    "QUARTERHOUR": "M15", "FOURHOUR": "H4", "ONEHOUR": "H1",
    "ONEDAY": "D1", "ONEWEEK": "W1", "HALFHOUR": "M30",
    "5MIN": "M5", "15MIN": "M15", "30MIN": "M30",
    "60MIN": "H1", "240MIN": "H4", "1440MIN": "D1",
    "240M": "H4", "60M": "H1", "1HOUR": "H1", "4HOUR": "H4",
    "1DAY": "D1", "7DAY": "W1",
}
_TF_SMALLCAPS = str.maketrans(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡʏᴢ",
    "ABCDEFGHIJKLMNOPQRSTUVWYZ")



#: Confusable fold (round13, local duplicate): Armenian/
#: Cherokee/IPA/Cyrillic/Greek lookalikes + accents.
_TF_FOLD = {}
for _lat, _looks in (
        ("a", "\u0430\u03b1\u0251\u0561"), ("c", "\u0441\u03f2"),
        ("d", "\u0501\u0256\u13e7"), ("e", "\u0435\u03b5\u0565"),
        ("f", "\u0192"), ("h", "\u04bb\u03b7\u043d\u0570\u13bb\u02b0"),
        ("i", "\u0456\u03b9\u0131\u056b"), ("l", "\u04cf\u056c\u13dd"),
        ("m", "\u043c\u03bc\u0574\u13b7"), ("n", "\u0578\u13c1"),
        ("o", "\u043e\u03bf\u0585"), ("p", "\u0440\u03c1"),
        ("r", "\u0433\u0580"), ("s", "\u0455\u057d"),
        ("t", "\u0442\u03c4\u057f"), ("u", "\u03c5\u028a\u057d\u13c9"),
        ("v", "\u03bd\u057e"), ("w", "\u03c9"), ("x", "\u0445\u03c7"),
        ("y", "\u0443\u03b3\u0575"),
        ("n", "\u03b7"), ("d", "\u03b4\ua4f7\u056a"),
        ("o", "\u13be\ua4f3"), ("w", "\u13ef\u03c9")):
    for _ch in _looks:
        _TF_FOLD.setdefault(_ch, _lat)
        _TF_FOLD.setdefault(_ch.upper(), _lat.upper())


def _fold_tf(text: str) -> str:
    import unicodedata as _ud
    text = "".join(
        chr(ord(c) - 0x1F1E6 + 65)
        if "\U0001f1e6" <= c <= "\U0001f1ff" else c
        for c in text)
    norm = _ud.normalize("NFKC", text)
    norm = "".join(_TF_FOLD.get(c, c) for c in norm)
    norm = _ud.normalize("NFKD", norm)
    return "".join(c for c in norm
                   if not _ud.combining(c)
                   and not _ud.category(c).startswith("C"))


def _decoded_tf(text: str) -> list[str]:
    """Encoded readings of a TF key (round13): reversed,
    rot13, atbash, base64/base32, hex."""
    import base64 as _b64
    import codecs as _codecs
    raw = text.strip()
    if not raw or len(raw) > 128:
        return []
    out = []

    def _add(v):
        if isinstance(v, bytes):
            try:
                v = v.decode("ascii")
            except UnicodeDecodeError:
                return
        if type(v) is str and v and v != raw and all(
                32 <= ord(c) < 127 for c in v) and v not in out:
            out.append(v)

    _add(raw[::-1])
    try:
        _add(_codecs.decode(raw, "rot_13"))
    except Exception:  # noqa: BLE001,S110
        pass
    _add("".join(chr(219 - ord(c)) if "a" <= c <= "z" else
                 chr(155 - ord(c)) if "A" <= c <= "Z" else c
                 for c in raw))
    compact = "".join(c for c in raw if not c.isspace())
    if len(compact) >= 4 and len(compact) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in compact):
        try:
            _add(bytes.fromhex(compact))
        except ValueError:
            pass
    for _fn in (_b64.b64decode, _b64.b32decode):
        try:
            _s = compact.rstrip("=")
            _add(_fn(_s + "=" * (-len(_s) % (8 if _fn
                     is _b64.b32decode else 4))))
        except Exception:  # noqa: BLE001,S110
            pass
    for _plain in decoded_forms14(raw):
        _add(_plain)
    for _plain in decoded_forms15(raw):
        _add(_plain)
    for _plain in _decode16(raw):
        _add(_plain)
    return out


def _dissent_compact(key) -> str:
    return "".join(c for c in _fold_tf(key).lower()
                   if c.isalnum()) if type(key) is str else ""


_DISSENT_COMPACTS = {
    "down", "up", "dn", "long", "short", "bull", "bear",
    "bullish", "bearish", "goingdown", "goingup", "shortside",
    "longside", "atodds", "innameonly", "detail", "meta",
    "geometry", "execution", "note", "verdict", "direction",
    # Round14 synonym/secret twins.
    "southbound", "northbound", "lower", "higher",
    "tanking", "soaring", "nosedive", "moonshot",
    "halted", "suspended", "quarantined", "disqualified",
    "ineligible", "grounded", "parked", "frozen",
    "revoked", "denied", "barred", "banned", "prohibited",
    "forbidden", "unsafe", "unfit", "probation",
    "disabled", "offline", "inactive", "dormant",
    "retired", "deprecated", "invalid", "void",
    "cancelled", "aborted", "killed", "embargo",
    "paperonly", "demoonly", "observeonly", "researchonly",
    "seedwords", "recoverywords", "backupphrase",
    "walletseed", "authcode", "onetimecode",
    "verificationcode", "apitoken", "sshkey", "signingkey",
    "encryptionkey", "masterkey", "connectionstring",
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo"}


def _entry_dissent(entry, known) -> bool:
    """Homoglyph/encoded/value dissent beside exact bundle
    facts (round13); round15 chunked/NATO/braille, forged
    authority/state twins and container layers."""
    layers = mapping_layers15(entry)
    if layers is None:
        return False
    for layer in layers:
        for k, v in layer.items():
            if type(k) is not str or k in known:
                continue
            if forged_dissent15(k, v):
                return True
            if _identity16(k):
                # Agreeing plain authority/state twin
                # (connected/official_live True) mints
                # nothing and stands; dressed/secret/
                # dissenting forms still refuse.
                if not (v is True and k in (
                        "connected", "official_live")):
                    return True
                continue
            if forged_key15(k) and type(v) in (
                    bool, int, float, str):
                continue  # agreeing: mints nothing
            cand = _dissent_compact(k)
            if cand in _DISSENT_COMPACTS or cand in {
                    _dissent_compact(x) for x in known}:
                return True
            for dec in _decoded_tf(k):
                if _dissent_compact(dec) in _DISSENT_COMPACTS \
                        or forged_key15(dec):
                    return True
            if _value_dissent14(v):
                return True
    return False

def _value_dissent14(v, _depth=0) -> bool:
    """Direction/gate value in any container (round14)."""
    if _depth > 4:
        return True
    if isinstance(v, (bytes, bytearray, memoryview)):
        try:
            v = bytes(v).decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return True
    if type(v) is not str and isinstance(v, str):
        v = str.__str__(v)
    if type(v) is str:
        if bare_secret15(v) or _identity16(v):
            return True
        return any(
            _dissent_compact(c) in _DISSENT_COMPACTS
            or forged_key15(c)
            for c in [v, *_decoded_tf(v)])
    layers = mapping_layers15(v)
    if layers is not None:
        return any(
            forged_dissent15(k, x)
            or _value_dissent14(x, _depth + 1)
            for layer in layers
            for k, x in list(layer.items())[:64])
    items = sequence_items15(v)
    if items is not None:
        return any(_value_dissent14(x, _depth + 1)
                   for x in items[:64])
    if type(v).__name__ == "ndarray":
        return any(_value_dissent14(x, _depth + 1)
                   for x in v.ravel().tolist()[:64])
    if type(v).__name__ in ("ChainMap", "mappingproxy",
                            "deque", "SimpleNamespace"):
        _vals = (list(vars(v).values())
                 if type(v).__name__ == "SimpleNamespace"
                 else list(v.values())
                 if hasattr(v, "values") else list(v))
        return any(_value_dissent14(x, _depth + 1)
                   for x in _vals[:64])
    return False


def _respelled_tf(key) -> bool:
    """A key that normalizes to a known timeframe but is not
    spelled exactly ("h4", "H4 ", fullwidth) — present but
    respelled must refuse, never silently drop the TF.
    Homoglyph (Cyrillic/Greek), leet ("MS") and reversed
    ("4H") spellings dropped the TF just as silently while
    the frame claimed multi-timeframe context (round9)."""
    if type(key) is not str:
        return True
    norm = _fold_tf(key)
    norm = norm.strip().upper().translate(_TF_SMALLCAPS)
    norm = "".join(_TF_CONFUSABLES.get(c, c) for c in norm)
    # Compound/synonym dress (round10): "4-hour", "H-4",
    # "tf_h4", "H4 frame", "hourly", "240min" silently
    # dropped the dissenting TF exactly as "h4" did.
    compact = "".join(c for c in norm if c.isalnum())
    compact = compact.removeprefix("TF")
    for suffix in ("FRAME", "BARS", "BAR", "TF"):
        if compact.endswith(suffix) and len(compact) > len(suffix):
            compact = compact[:-len(suffix)]
    if key in TF_MINUTES:
        return False
    # Encoded TF (round13): rot13 "U4", base64 "SDQ=" state
    # the H4 clock; horizon dress "72h" is no stack TF.
    for _dec in _decoded_tf(key):
        _dc = "".join(c for c in _fold_tf(_dec).upper()
                      if c.isalnum())
        if _dc in TF_MINUTES or _dc in _TF_LEET \
                or _dc in _TF_SYNONYMS:
            return True
        # Alpha-only dress (morse/NATO/braille) drops the
        # digit: .... beside the stack states H4.
        if _dc and not key.isalnum() and any(
                _tf.startswith(_dc)
                and _tf[len(_dc):].isdigit()
                for _tf in MTF_TFS):
            return True
    import re as _re0
    if _re0.fullmatch(r"\d+(H|M|D)", compact) \
            and compact not in _TF_LEET:
        return True
    if (norm in TF_MINUTES or norm in _TF_LEET
            or compact in TF_MINUTES or compact in _TF_LEET
            or compact in _TF_SYNONYMS):
        return True
    # Round11 aliases that dropped a forecast TF silently:
    # leading-zero ("H04", "M015"), minutes-as-M ("M60",
    # "M240", "M1440"), hour-count ("H24", "H1h"), bare
    # minutes ("60", "240") and compound-embedded tokens
    # ("gold_h4", "H4x", "xH4"). Honest extra stack TFs
    # (W1/M30/H12/MN1) are not forecast inputs and stay.
    import re as _re
    if _re.fullmatch(r"(M|H|D)0+\d+", compact):
        return True
    if compact in ("M60", "M240", "M1440", "H24", "H168",
                   "60", "240", "1440", "5", "15"):
        return True
    if _re.fullmatch(r"(M5|M15|H1|H4|D1)H", compact):
        return True
    # Plain-phrase TFs (round12): "four hours", "daily
    # chart", "fifteen minutes", "4hrs", "240 minutes"
    # dropped the dissenting TF beside canonical frames.
    # Honest extra names (session_high, pin_bar,
    # token_count) state no timeframe and stay.
    _phrase = {
        "FOURHOURS", "FOURHOURCHART", "DAILYCHART",
        "ONEHOURCHART", "FIFTEENMINUTES", "FIVEMINUTES",
        "SIXTYMINUTES", "THIRTYMINUTES", "4HRS", "4HR",
        "240MINUTES", "60MINUTES", "15MINUTES", "5MINUTES",
        "1440MINUTES", "WEEKLYCHART", "HOURLYCHART",
        "TWOHUNDREDFORTYMINUTES", "TWOHUNDREDFORTYMINUTE",
        "SIXTYMINUTE", "FIFTEENMINUTE", "FIVEMINUTE",
        "DAILYINNAMEONLY", "H4INNAMEONLY", "FOURHOURBARS",
        "DAILYBARSCHART", "ONEHOURBARS"}
    if compact in _phrase:
        return True
    _known_extra = {"M1", "M2", "M3", "M4", "M6", "M10", "M12",
                    "M20", "M30", "H2", "H3", "H6", "H8", "H12",
                    "W1", "MN1"}
    return compact not in _known_extra and any(
        tok in compact
        for tok in ("M15", "M5", "H1", "H4", "D1"))


@_pinned16
def close_stamped_frames(frames: dict, *, stamp: str = "open") -> dict:
    """Frames normalized to CLOSE stamps (stamp = bar close).

    ``stamp="open"`` (the live stack convention: MT5 bar opens
    converted to UTC) shifts every fixed-duration TF's index by
    its bar duration, so an as-of merge on the stamps compares
    bar ENDS — a source bar is eligible for a decision instant
    iff it had closed by then. ``stamp="close"`` (the gate's
    resampled frames) passes through untouched. Comparing open
    stamps directly is the leak this exists to prevent: an H1
    row stamped at its open would read the H4/D1 bar that merely
    CONTAINS that hour, whose close is hours in the row's future.
    """
    _frames_raw15 = frames
    frames = stored_mapping15(frames)
    if frames is None:
        raise ValueError("frames must be a dict")
    for _layer in mapping_layers15(_frames_raw15) or []:
        for _tf in _layer:
            if _respelled_tf(_tf):
                raise ValueError(
                    f"respelled timeframe key {_tf!r}")
    if len(frames) > 64:
        raise ValueError("frames junk flood")
    for tf in frames:
        if _respelled_tf(tf):
            raise ValueError(f"respelled timeframe key {tf!r}")
    if _is(stamp, "close"):
        return dict(frames)
    if not _is(stamp, "open"):
        raise ValueError(
            f"stamp must be 'open' or 'close', got {stamp!r}")
    out = {}
    for tf, frame in frames.items():
        minutes = TF_MINUTES.get(tf)
        if minutes is None:
            continue  # unknown duration: never merge unshifted
        if frame is None or not hasattr(frame, "index") \
                or len(frame) == 0:
            if frame is not None and not hasattr(frame, "index"):
                raise ValueError(f"{tf} frame is not a frame")
            out[tf] = frame
            continue
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError(  # noqa: TRY004
                f"{tf} frame index must be a DatetimeIndex, "
                f"got {type(frame.index).__name__}")
        shifted = frame.copy()
        shifted.index = frame.index + pd.Timedelta(minutes=minutes)
        out[tf] = shifted
    return out

# Per-timeframe trailing windows (in that TF's own bars). The
# stacked warmup is 63 bars: ATR needs 14 bars, and the trailing
# ATR percentile needs 50 valid ATR values after that (14 + 50 - 1).
# So D1 context needs 63 days of history before a row is usable.
# Rows before every TF's warmup are dropped.
_TF_WINDOWS = {"pct": 50, "range": 20, "ema_fast": 9, "ema_slow": 21}

# Retrain trigger (build default, tunable — not an owner ruling):
# 500 new H1 bars ≈ 3 weeks of hourly data. Tied to the forecast
# itself: the longest horizon is 360 bars (15 days), so retraining
# only after 500 genuinely new observations means the model has
# seen substantially new data relative to what it predicts over;
# the cost (minutes of background fitting) is paid roughly monthly.
MIN_NEW_BARS_RETRAIN = 500

# Minimum usable MTF rows before a training thread even starts —
# the same floor the trainer itself enforces. This is deliberately a
# USABLE-row floor, not a raw-H1-bar floor: the old 2012 raw-bar
# number assumed every TF's window starts cold (63 days of D1 warmup
# ≈ 1512 H1 bars + 500 usable), but the live stack's D1/H4 frames
# run years deep, so only H1's own 63-bar warmup binds there and a
# 1999-bar H1 stack already yields ~1900 usable rows. Measuring
# usable rows keeps the statistical floor intact without refusing a
# trainable stack.
MIN_USABLE_ROWS_TRAIN = 500


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Canonical Wilder ATR (``live.atr.atr_series``) as a Series.

    One ATR for the whole repo (live/atr.py): no second ruler.
    Warmup bars (< period) read NaN — unmeasured, as the old
    rolling mean read — never the canonical 0.0, so feature rows
    before warmup still drop instead of scoring a fake zero.
    """
    from ..live.atr import atr_series
    period = pos_int(period)
    if period is None or period > 10000:
        raise ValueError("ATR period is not a positive int")
    if any(df[c].dtype.kind not in "fiu"
           for c in ("high", "low", "close")):
        # Bool/string OHLC coerces under dtype=float.
        raise ValueError("ATR frame lacks numeric OHLC")
    vals = atr_series(df["high"].to_numpy(dtype=float),
                      df["low"].to_numpy(dtype=float),
                      df["close"].to_numpy(dtype=float), period)
    out = pd.Series(vals, index=df.index, dtype=float)
    if period > 1:
        out.iloc[:period - 1] = np.nan
    return out


def _tf_features(df: pd.DataFrame, prefix: str) -> pd.DataFrame:
    """Trailing-only features for one timeframe's closed bars.

    Every column uses bars at or before its own row: returns,
    ATR ratios, EMA trend/position, trailing ATR percentile, and
    position inside the trailing range. Nothing centered, nothing
    ranked over the full series — appending future bars cannot
    change already-computed rows (proven by test, not asserted).
    """
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    arrays, sound = frame_arrays(df)
    if arrays is None:
        raise ValueError("TF frame lacks numeric OHLC")
    df = df.copy()
    for col in ("open", "high", "low", "close"):
        vals = arrays[col].astype(float).copy()
        vals[~sound] = np.nan
        df[col] = vals
    close, open_ = df["close"], df["open"]
    atr = _atr(df)
    atr_n = atr / close.replace(0, np.nan)
    ema_fast = close.ewm(span=_TF_WINDOWS["ema_fast"], adjust=False).mean()
    ema_slow = close.ewm(span=_TF_WINDOWS["ema_slow"], adjust=False).mean()
    w = _TF_WINDOWS["pct"]
    r = _TF_WINDOWS["range"]
    hi, lo = df["high"].rolling(r).max(), df["low"].rolling(r).min()
    out = pd.DataFrame(index=df.index)
    out[f"{prefix}_ret1"] = close.pct_change(1)
    out[f"{prefix}_ret5"] = close.pct_change(5)
    out[f"{prefix}_ret20"] = close.pct_change(20)
    out[f"{prefix}_atr_n"] = atr_n
    out[f"{prefix}_atr_pct"] = atr_n.rolling(w).rank(pct=True)
    out[f"{prefix}_trend"] = (ema_fast - ema_slow) / atr.replace(0, np.nan)
    out[f"{prefix}_pos"] = (close - ema_slow) / atr.replace(0, np.nan)
    out[f"{prefix}_range_pos"] = (close - lo) / (hi - lo).replace(0, np.nan)
    out[f"{prefix}_body"] = (close - open_) / atr.replace(0, np.nan)
    return out.replace([np.inf, -np.inf], np.nan)


@_pinned16
def build_mtf_frame(frames: dict, *, as_of=None,
                    stamp: str = "open") -> pd.DataFrame:
    """One feature row per H1 bar, from the actual stack frames.

    ``frames`` maps TF -> closed-bar OHLC DataFrame (UTC
    DatetimeIndex, sorted), stamped at bar OPEN by default (the
    live stack convention; ``stamp="close"`` for the gate's
    resampled frames). Frames are normalized to close stamps
    first, so row times are H1 decision instants (bar closes)
    and every other TF contributes its last bar CLOSED at or
    before each decision instant (as-of merge on bar ends —
    never a future bar). A TF with no frame is skipped (its
    columns simply don't exist); rows missing any present TF's
    warmup are dropped. Returns the usable rows only.

    ``as_of`` (audit P5 look-ahead guard): the decision instant.
    When given, every frame bar closing after it is refused with
    ValueError — a frame built from a later snapshot must not
    score as if it were the decision instant.
    """
    from .lookahead import frame_cutoff

    if type(frames) is not dict:
        raise ValueError("cannot build MTF frame: frames not a dict")
    frames = close_stamped_frames(frames, stamp=stamp)
    h1 = frames.get("H1")
    if h1 is None or len(h1) == 0:
        raise ValueError("cannot build MTF frame: no H1 frame")
    for tf, frame in frames.items():
        if frame is None:
            continue
        if not hasattr(frame, "index"):
            raise ValueError(
                f"cannot build MTF frame: {tf} is not a frame")
        if getattr(frame, "columns", None) is not None \
                and frame.columns.duplicated().any():
            # h1["close"] is then a DataFrame: .dtype crashed
            # with AttributeError, not a named refusal (round8).
            raise ValueError(
                f"cannot build MTF frame: {tf} duplicate columns")
        if len(frame) == 0:
            continue
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError(
                f"cannot build MTF frame: {tf} needs a DatetimeIndex")
        if frame.index.hasnans:
            raise ValueError(
                f"cannot build MTF frame: {tf} index has NaT")
        if frame.index.duplicated().any():
            # Two bars claiming one close: which is real is
            # unknowable — refuse, never keep-last by stealth.
            raise ValueError(
                f"cannot build MTF frame: {tf} duplicate index")
    if as_of is not None:
        for tf, frame in frames.items():
            frame_cutoff(frame, as_of, what=f"{tf} frame")
    h1_med = None
    if "close" in h1.columns \
            and h1["close"].dtype.kind in "fiu" and len(h1):
        h1_med = float(np.nanmedian(
            h1["close"].to_numpy(dtype=float)))
        if not np.isfinite(h1_med) or not 100.0 <= h1_med <= 20000.0:
            # Foreign-scale (EURUSD) frame as gold (round6).
            raise ValueError(
                "cannot build MTF frame: H1 not gold scale")
    for tf, frame in frames.items():
        if frame is None or len(frame) == 0 \
                or tf not in MTF_TFS:
            continue
        # Every TF is the same instrument on its own clock
        # (round7): a foreign-scale H4 (EURUSD beside gold H1)
        # minted ratio features for another instrument, and one
        # hourly frame aliased as H4/D1 faked multi-timeframe
        # agreement — its bar spacing is not that TF's clock.
        if h1_med is not None and "close" in frame.columns \
                and frame["close"].dtype.kind in "fiu":
            closes = frame["close"].to_numpy(dtype=float)
            med = float(np.nanmedian(closes))
            finite = closes[np.isfinite(closes)]
            last = float(finite[-1]) if len(finite) else float("nan")
            if not np.isfinite(med) or med <= 0 \
                    or not 0.5 <= med / h1_med <= 2.0 \
                    or not np.isfinite(last) or last <= 0 \
                    or not 0.5 <= last / h1_med <= 2.0:
                # Median alone waved a spliced foreign-scale
                # tail (recent bars another instrument) (round8).
                raise ValueError(
                    f"cannot build MTF frame: {tf} not gold scale")
        if len(frame) >= 10:
            diffs = np.diff(
                frame.index.sort_values().as_unit('ns').asi8) / 60e9
            spacing = float(np.median(diffs))
            nominal = TF_MINUTES[tf]
            if not 0.9 * nominal <= spacing <= 1.5 * nominal:
                raise ValueError(
                    f"cannot build MTF frame: {tf} bar spacing "
                    f"{spacing:g}min is not the {tf} clock")
        if "close" in frame.columns \
                and frame["close"].dtype.kind in "fiu":
            _closes = frame["close"].to_numpy(dtype=float)
            if _splice_present(
                    _closes, np.isfinite(_closes)):
                # Foreign segment spliced mid-tape (round11):
                # median/tail gold, features another instrument.
                raise ValueError(
                    f"cannot build MTF frame: {tf} foreign splice")
    base = pd.DataFrame(index=h1.sort_index().index)
    blocks = []
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is None or len(frame) == 0:
            continue
        feats = _tf_features(frame, tf.lower())
        # Stale tolerance: a TF bar fills decision rows only
        # while it is plausibly the latest closed bar — its own
        # duration twice over plus the weekend gap. Beyond that
        # the read is absent (row drops), never a weeks-old bar
        # masquerading as current context.
        # Sub-H1 bars must be fresh at the H1 decision close:
        # the old flat +2d let a 2-day-dead M5 feed fill
        # current rows. H4/D1 keep a weekend allowance (their
        # last close legitimately predates a Monday H1 row).
        tol = pd.Timedelta(minutes=max(
            2 * TF_MINUTES[tf], 65.0)) + (
            pd.Timedelta(days=2) if tf in ("H4", "D1")
            else pd.Timedelta(0))
        merged = pd.merge_asof(
            base, feats, left_index=True, right_index=True,
            direction="backward", tolerance=tol)
        blocks.append(merged)
    if not blocks:
        raise ValueError("cannot build MTF frame: no usable TF frames")
    X = pd.concat(blocks, axis=1)
    # Multi-day swing-range structure (forecast down signal):
    # position in the trailing 5/10/20-day H1 range, distance
    # from the 10-day swing low, and the 20-day range width.
    # The existing per-TF range_pos uses 20-bar windows — the
    # wrong window for a 10-day swing range. Computed from the
    # H1 frame only, trailing-only; the as_of guard above
    # already refused any frame bar after the decision instant.
    from .structure import STRUCTURE_FEATURES, build_structure_features

    X = pd.concat([X, build_structure_features(h1, as_of=as_of)],
                  axis=1)
    # Cross-timeframe agreement: share of available TFs trending up.
    trend_cols = [c for c in X.columns if c.endswith("_trend")]
    if trend_cols:
        valid = X[trend_cols].notna()
        X["x_trend_agree"] = ((X[trend_cols] > 0) & valid).sum(
            axis=1) / valid.sum(axis=1).replace(0, np.nan)
    # The structure block's 480-bar window is warmup, not
    # missing data.  Dropping on it shrank usable rows by ~412
    # (800 H1 bars -> 321 rows, under the 500-row training
    # gate) when 423dc32 landed — the F2 live-sized fixture's
    # ~733-row window stopped training.  Rows drop on the
    # per-TF warmup only; the structure warmup fills with its
    # neutral read (mid-range 0.5 for positions — exactly what
    # StructureScore/ChopScore return for a no-read row — and
    # 0 for the ATR distances).  Filling, not leaving NaN:
    # an early OOF fold whose train slice is entirely inside
    # the warmup has an all-NaN column, and HistGB's binning
    # crashes on it (sliding_window_view ValueError) — the
    # first F2 retrain after the row restore proved it.
    core_cols = [c for c in X.columns
                 if c not in STRUCTURE_FEATURES]
    X = X.dropna(subset=core_cols)
    for col in STRUCTURE_FEATURES:
        if col in X.columns:
            X[col] = X[col].fillna(
                0.5 if col.startswith("swing_range_pos") else 0.0)
    return X


def _purge_mask(n: int, cut: int, horizon: int) -> np.ndarray:
    """Chronological train mask with a horizon-aware purge.

    A bar at index i carries a label window over bars (i, i+h].
    The bar is train-eligible only when its whole window ends
    BEFORE the holdout starts (i + h < cut) — otherwise its label
    reads holdout-period outcomes. Without this purge, training
    rows near the split leak the holdout into the reported metrics.
    """
    h = pos_int(horizon)
    if h is None or isinstance(cut, (bool, np.bool_)) \
            or not isinstance(cut, (int, np.integer)) \
            or not isinstance(n, (int, np.integer)) \
            or isinstance(n, bool) or n < 0:
        return np.zeros(max(int(n), 0) if isinstance(
            n, (int, np.integer)) else 0, dtype=bool)
    idx = np.arange(n)
    return (idx < cut) & (idx + h < cut)


def _validate_chronological(X: pd.DataFrame, h1: pd.DataFrame, atr,
                            *, holdout_frac: float = 0.2) -> dict:
    """Chronological holdout validation, per horizon, on the MTF
    frame's rows. Train rows are the first (1 - holdout_frac) of
    usable rows, purged by horizon (see _purge_mask); holdout rows
    are the last holdout_frac with known labels. AUCs are None when
    the holdout has too few labelled bars or a single class — the
    longest horizon on short history legitimately yields None.
    Validation failure records missing AUCs; it never fails
    training, because shipped models don't depend on validation."""
    from sklearn.metrics import roc_auc_score

    n = len(X)
    frac = _unit(holdout_frac)
    if frac is None or not 0.0 < frac < 1.0:
        return {h: {"n_train": 0, "n_holdout": 0,
                    "auc_up": None, "auc_dn": None}
                for h in HORIZONS}
    cut = int(n * (1.0 - frac))
    Xv = X.to_numpy(dtype=float)
    out: dict[int, dict] = {}
    for h in HORIZONS:
        labels = build_labels_for_horizon(h1, atr, h)
        # Labels align to H1 bars; reindex to the MTF frame's rows.
        y_up = labels["y_up"].reindex(X.index)
        y_dn = labels["y_dn"].reindex(X.index)
        known = y_up.notna().to_numpy()
        train_mask = known & _purge_mask(n, cut, h)
        hold_mask = known & (np.arange(n) >= cut)
        entry: dict = {
            "n_train": int(train_mask.sum()),
            "n_holdout": int(hold_mask.sum()),
            "auc_up": None, "auc_dn": None,
        }
        if train_mask.sum() >= 50 and hold_mask.sum() >= 10:
            try:
                val = _fit_on_rows(Xv, y_up, y_dn, h, train_mask,
                                   list(X.columns))
                for dname, y in (("up", y_up), ("dn", y_dn)):
                    yy = y.to_numpy(dtype=float)[hold_mask]
                    if len(np.unique(yy)) < 2:
                        continue
                    ps = []
                    for m in val["models"][dname].values():
                        raw_obj = m.predict_proba(Xv[hold_mask])
                        if _masked(raw_obj):
                            continue
                        proba = np.asarray(raw_obj, dtype=float)
                        classes = class_labels(getattr(
                            m, "classes_", [0, 1]))
                        if classes is not None \
                                and proba.shape[0] == int(
                                    hold_mask.sum()) \
                                and proba_ok(proba, classes):
                            ps.append(prob_array(
                                proba[:, classes.index(1)]))
                    p = np.nanmean(ps, axis=0) if ps else np.full(
                        hold_mask.sum(), np.nan)
                    ok = np.isfinite(p) & np.isfinite(yy)
                    yy, p = yy[ok], p[ok]
                    if len(np.unique(yy)) < 2:
                        continue
                    entry[f"auc_{dname}"] = round(
                        float(roc_auc_score(yy, p)), 4)
            except Exception:  # noqa: BLE001
                pass
        out[h] = entry
    return out


def _forward_oof_probs(Xv, y_up, y_dn, horizon: int, rows,
                       feature_names=None
                       ) -> tuple[np.ndarray, dict]:
    """Forward out-of-fold probs on the train rows, for the
    probability calibrator.

    Split the train rows chronologically: fit clone models on the
    first 70%, predict the last 30%. The split is the LIVE
    direction (past trains, future is predicted) with a horizon
    purge on the fit side (a fit row's label window must end
    before the predict block starts), so the OOF probs come from
    models that never saw the predicted rows' outcomes. Returns
    (predict_idx, {direction: {model: probs}}); empty when too
    few rows to split honestly.
    """
    pos = np.flatnonzero(np.asarray(rows))
    n = len(pos)
    if n < 200:
        return pos[:0], {}
    cut = int(n * 0.70)
    fit_rows = pos[:cut]
    pred_rows = pos[cut:]
    # Horizon purge on the fit side.
    fit_rows = fit_rows[fit_rows + horizon < pos[cut]]
    if len(fit_rows) < 50 or len(pred_rows) < 20:
        return pos[:0], {}
    oof: dict[str, dict] = {}
    for dname, y in (("up", y_up), ("dn", y_dn)):
        yy = y.to_numpy(dtype=float)
        oof[dname] = {}
        for name, model in make_models(0).items():
            # Int labels: float-fitted classes_ [0., 1.] was
            # refused by the exact-int class guards downstream.
            model.fit(Xv[fit_rows], yy[fit_rows].astype(int))
            oof[dname][name] = np.asarray(
                model.predict_proba(Xv[pred_rows]), dtype=float)[:, 1]
        # The structure score needs no fitting: it reads the
        # predict rows directly, so its OOF probs are the score
        # itself — and the Platt calibrator is fitted on the
        # blend that includes it, exactly as the live ensemble
        # is built.
        member = structure_member(dname, feature_names)
        if member is not None:
            oof[dname]["structure"] = np.asarray(
                member.predict_proba(Xv[pred_rows]), dtype=float)[:, 1]
        # The chop read is the same shape: a fixed read of the
        # frame's own columns, so its OOF probs are the read
        # itself, and the Platt calibrator is fitted on the
        # blend that includes it.
        chop = chop_member(dname, feature_names)
        if chop is not None:
            oof[dname]["chop"] = np.asarray(
                chop.predict_proba(Xv[pred_rows]), dtype=float)[:, 1]
    return pred_rows, oof


def _fit_on_rows(Xv, y_up, y_dn, horizon: int, rows,
                 feature_names=None) -> dict:
    """Fit one horizon's models on explicit MTF-frame rows.

    ``feature_names`` are the columns of ``Xv`` in order; when
    they include the swing-range columns, the structure score
    joins each direction's ensemble as an equal-weight member
    (see structure.StructureScore) — the simple mean is the
    system's own ensembling convention, so no weight is fitted.
    Omitted, the ensemble is just the 3 learned models (an older
    frame without the structure block)."""
    from .calibration import fit_platt_calibrator

    spec = spec_for(horizon)
    if not isinstance(rows, np.ndarray) or rows.dtype != bool \
            or rows.ndim != 1 or len(rows) != len(Xv) \
            or int(rows.sum()) < 50:
        raise ValueError(
            f"horizon {horizon}: too few labelled rows to fit")
    _yu = y_up.to_numpy(dtype=float)[rows]
    _yd = y_dn.to_numpy(dtype=float)[rows]
    if np.isfinite(_yu).all() and np.isfinite(_yd).all() \
            and ((_yu == 1.0) & (_yd == 1.0)).any():
        # Both barrier races won is impossible; fitting both
        # minted base rates summing past 1 (round8).
        raise ValueError(
            f"horizon {horizon}: both-races-won labels")
    models: dict[str, dict] = {}
    base_rates: dict[str, float] = {}
    for dname, y in (("up", y_up), ("dn", y_dn)):
        yy = y.to_numpy(dtype=float)[rows]
        if not np.isfinite(yy).all() \
                or set(np.unique(yy)) != {0.0, 1.0}:
            # Single-class/non-binary labels fit a constant
            # dressed as a model (or crash inside sklearn).
            raise ValueError(
                f"horizon {horizon} {dname}: labels are not "
                "both classes present")
        models[dname] = {}
        for name, model in make_models(0).items():
            # yy validated {0.0, 1.0} above; int labels keep
            # classes_ [0, 1] for the class guards.
            model.fit(Xv[rows], yy.astype(int))
            models[dname][name] = model
        member = structure_member(dname, feature_names)
        if member is not None:
            models[dname]["structure"] = member
        # The chop read is the same shape: a fixed read of the
        # frame's own columns, joining as an equal-weight
        # member.  No weight is fitted.
        chop = chop_member(dname, feature_names)
        if chop is not None:
            models[dname]["chop"] = chop
        base_rates[dname] = float(yy.mean())
    # Probability calibration (audit P5 fix): one Platt
    # calibrator per direction, fitted on FORWARD out-of-fold
    # probs from these train rows only. The calibrator never sees
    # the holdout, and the OOF probs come from models trained on
    # earlier rows predicting later ones. No calibrator when too
    # few rows: the raw probs are used and the gate's ECE
    # measures them as they are.
    calibrators: dict[str, object] = {}
    oof_idx, oof = _forward_oof_probs(Xv, y_up, y_dn, horizon, rows,
                                      feature_names)
    if len(oof_idx):
        for dname, y in (("up", y_up), ("dn", y_dn)):
            yy = y.to_numpy(dtype=float)[oof_idx]
            ps = np.mean([oof[dname][m] for m in oof[dname]], axis=0)
            try:
                calibrators[dname] = fit_platt_calibrator(ps, yy)
            except ValueError:
                pass
    return {"models": models, "base_rates": base_rates,
            "spec": asdict(spec), "labelled_bars": int(rows.sum()),
            "calibrators": calibrators}


@_pinned16
def calibrated_probs(fitted: dict, dname: str, Xrows) -> np.ndarray:
    """Ensemble mean probs for one direction, calibrated when the
    fitted dict carries a Platt calibrator for it.

    The calibrator is monotonic, so the ranking of the raw probs
    is preserved — only the stated probability moves toward the
    empirical rate. Without a calibrator the raw mean is
    returned unchanged.

    A junk model slot (no predict_proba, a raising model, bool
    proba, impossible classes) states nothing — NaN, never a
    crash in the scoring path."""
    from .calibration import apply_platt_calibrator

    # Snapshot module helpers before any model callback
    # (round13): rebinding prob_array/class_labels mid-
    # ensemble rewrote the stated probability.
    _prob_array, _class_labels = prob_array, class_labels
    _model_ok, _proba_ok = model_ok, proba_ok
    _snap14 = snapshot_modules([__name__])
    try:
        n = len(Xrows)
    except TypeError:
        return np.full(0, np.nan)
    if not (_is(dname, "up") or _is(dname, "dn")) \
            or type(fitted) is not dict or _masked(Xrows):
        return np.full(n, np.nan)
    # Snapshot the calibrator BEFORE any model callback
    # (round12): a callback installing/clearing
    # fitted["calibrators"] mid-ensemble rewrote the stated
    # probability after the models had spoken.
    _cals0 = fitted.get("calibrators")
    _cal0 = _cals0.get(dname) if type(_cals0) is dict else None
    ps = []
    # Exact dicts only: a lying nested dict subclass whose
    # .values()/.get() claims other models scored them (round8).
    models = fitted.get("models")
    models = models.get(dname) if type(models) is dict else None
    seen_models: set[int] = set()
    # Snapshot (model, classes) before any callback: a model
    # flipping a sibling's classes_ mid-ensemble reversed the
    # sibling's read (round10 TOCTOU).
    _members = []
    for m in list(models.values()) if type(models) is dict else []:
        if id(m) in seen_models:
            continue  # one object aliased N times weights once
        seen_models.add(id(m))
        if _model_ok(m):
            _members.append(
                (m, _class_labels(getattr(m, "classes_", [0, 1]))))
    for m, classes in _members:
        try:
            # Copy per member: a model mutating the shared
            # rows poisoned later members and the caller's
            # array itself (round9 TOCTOU).
            if isinstance(Xrows, pd.DataFrame):
                rows_copy = Xrows.copy(deep=True)
            elif isinstance(Xrows, np.ndarray):
                rows_copy = Xrows.copy()
            else:
                import copy as _copy
                rows_copy = _copy.deepcopy(Xrows)
            raw_obj = m.predict_proba(rows_copy)
            if _masked(raw_obj):
                continue  # mask hides the stated probability
            raw = np.asarray(raw_obj)
        except Exception:  # noqa: BLE001,S112 — junk absent
            continue
        if raw.dtype.kind not in "fiu":
            continue
        proba = raw.astype(float)
        if classes is None:
            continue
        if proba.shape[0] == n and _proba_ok(proba, classes):
            ps.append(_prob_array(proba[:, classes.index(1)]))
    p = np.nanmean(ps, axis=0) if ps else np.full(n, np.nan)
    cal = _cal0
    if cal is not None and ps:
        try:
            p = _prob_array(apply_platt_calibrator(cal, p))
        except Exception:  # noqa: BLE001 — junk calibrator absent
            restore_modules(_snap14)
            return np.full(n, np.nan)
        if p.shape != (n,):
            restore_modules(_snap14)
            return np.full(n, np.nan)
    restore_modules(_snap14)
    return p


def _models_ok(models) -> bool:
    """A direction's model slot: a non-empty dict of fitted
    models (callable predict_proba), never junk truthiness."""
    # Exact dict only: a lying subclass .values() claimed
    # models nothing stored (round9).
    models = stored_mapping15(models)
    return models is not None and bool(models) and all(
        model_ok(m) for m in models.values())


@_pinned16
def _validate_bundle(bundle) -> tuple[bool, str]:
    """Full bundle validation. A dict with a 'features' key is NOT
    enough: every model, horizon, and schema entry must be present
    and well-formed, or the bundle is not READY. Old (v1) bundles
    fail here on version — and are retrained automatically."""
    _bundle_raw15 = bundle
    bundle = stored_mapping15(bundle)
    if bundle is None:
        return False, "bundle is not a dict"
    if not _is(bundle.get("version"), BUNDLE_VERSION):
        return False, (f"bundle version {bundle.get('version')!r} "
                       f"!= {BUNDLE_VERSION!r}")
    if not _is(bundle.get("symbol"), "XAUUSD"):
        return False, "bundle symbol is not XAUUSD"
    feats = bundle.get("features")
    if type(feats) is not list:
        feats = sequence_items15(feats)
    if type(feats) is not list or not feats \
            or not all(type(f) is str and f for f in feats) \
            or len(set(feats)) != len(feats):
        return False, "bundle has no clean feature list"
    # Affix/currency/plural twins (round12): displacement
    # beside usd_displacement / displacement2 / displacements
    # is one feature stated twice, weighting it double.
    # Honest names (session_high, pin_bar, token_count,
    # fencing_token, sweep_index, planned_targets) survive.
    _feat_set = set(feats)
    _folded = [_dissent_compact(_f) for _f in feats]
    if any(_f in _DISSENT_COMPACTS for _f in _folded) or any(
            forged_key15(_f) or bare_secret15(_f)
            or _identity16(_f)
            for _f in feats):
        # A direction/gate/secret statement as a feature
        # name (round14) is not a measurement column.
        return False, "bundle feature dissent"
    if len(set(_folded)) != len(_folded):
        # Homoglyph twin (round13): displacement beside
        # displac\u0435ment weights one feature double.
        return False, "bundle feature twin"
    _ident16 = [_identity_compacts16(_f)
                for _f in feats]
    _plains16 = [_compact16(_f) for _f in feats]
    for _i, _norms in enumerate(_ident16):
        # Plain-anchored: m1_* beside w1_* share only
        # caesar-shift readings, neither states the other.
        if any(_plains16[_j] in _norms
               or _plains16[_i] in _ident16[_j]
               for _j in range(len(feats)) if _j != _i):
            return False, "bundle feature twin"
        if any(len(_c) >= 6 and _j != _i and (
                _compact16(feats[_j]).startswith(_c)
                or _c.startswith(_compact16(feats[_j])))
               for _c in _norms
               for _j in range(len(feats))):
            return False, "bundle feature twin"
    for _f in feats:
        for _twin in ("usd_" + _f, _f + "_usd", _f + "2",
                      _f + "s", "xau_" + _f, "gold_" + _f):
            if _twin in _feat_set:
                return False, "bundle feature twin"
        for _dec in _decoded_tf(_f):
            if _dissent_compact(_dec) in _folded or \
                    _dissent_compact(_dec) in _DISSENT_COMPACTS:
                return False, "bundle feature twin"
    if not _is(bundle.get("feature_set"), FEATURE_SET):
        return False, "bundle is not an MTF feature set"
    models = stored_mapping15(bundle.get("models"))
    if models is None \
            or not _models_ok(models.get("up")) \
            or not _models_ok(models.get("dn")):
        return False, "bundle lacks up/dn models"
    horizons = stored_mapping15(bundle.get("horizons"))
    if horizons is None:
        return False, "bundle lacks horizons"
    def _norm_keys(mapping):
        seen = {}
        for key in mapping:
            h = _canon_horizon(key)
            if h is None or h in seen:
                return None
            seen[h] = key
        return seen
    # Duplicate int/str keys (24 and "24" carrying different
    # models) and unregistered extra horizons are forgery
    # shapes: which entry scores must never be ambiguous.
    if _norm_keys(horizons) is None or set(
            _norm_keys(horizons)) != set(HORIZONS):
        return False, "bundle horizon keys are not the registered set"
    _seen_model_ids: set[int] = set()
    for h in HORIZONS:
        entry_raw = horizons.get(h) or horizons.get(str(h))
        entry = stored_mapping15(entry_raw)
        if entry is None:
            return False, f"bundle lacks horizon {h}"
        # Nested wrapper / phrase / homoglyph / encoded /
        # value dissent beside the exact horizon entry
        # (round12/13) is a second statement.
        if _entry_dissent(entry_raw, (
                "models", "base_rates", "labelled_bars",
                "spec", "calibrators", "definition")):
            return False, f"bundle horizon {h} dissent"
        mh = stored_mapping15(entry.get("models"))
        if mh is None or not _models_ok(mh.get("up")) \
                or not _models_ok(mh.get("dn")):
            return False, f"bundle horizon {h} lacks up/dn models"
        for _d in ("up", "dn"):
            for _m in mh[_d].values():
                if id(_m) in _seen_model_ids:
                    # One object aliased across horizons /
                    # directions is one read, not a bundle of
                    # independent clocks (round8).
                    return False, "bundle model aliased"
                _seen_model_ids.add(id(_m))
        rates = stored_mapping15(entry.get("base_rates")) \
            if entry.get("base_rates") is not None else None
        if entry.get("base_rates") is not None and (rates is None
                or any(not _exact_scalar(rates.get(d))
                       or _unit(rates.get(d)) is None
                       for d in ("up", "dn"))
                or _unit(rates.get("up"))
                + _unit(rates.get("dn")) > 1.0 + 1e-9):
            return False, f"bundle horizon {h} base_rates junk"
        labelled = entry.get("labelled_bars")
        if labelled is not None and (
                not _exact_scalar(labelled)
                or not _count(labelled)):
            return False, f"bundle horizon {h} labelled_bars junk"
    stamp_reason = stamps_sane(bundle.get("trained_through"),
                               bundle.get("trained_at"))
    if stamp_reason:
        return False, f"bundle {stamp_reason}"
    quantiles = stored_mapping15(bundle.get("ref_quantiles"))
    if quantiles is None \
            or _norm_keys(quantiles) is None or set(
                _norm_keys(quantiles)) != set(HORIZONS):
        return False, "bundle lacks reference quantiles"
    for h in HORIZONS:
        entry = stored_mapping15(
            quantiles.get(h) or quantiles.get(str(h)))
        if entry is None:
            return False, f"bundle lacks reference quantiles for {h}"
        for dname in ("up", "dn"):
            # Bool/str quantiles coerce under dtype=float
            # (True->1.0): prob_array maps them absent instead.
            # Masked/lying-subclass quantiles state nothing.
            raw_q = entry.get(dname)
            if type(raw_q) is not list:
                _seq_q = sequence_items15(raw_q)
                if _seq_q is not None:
                    raw_q = _seq_q
            if _masked(raw_q) or (
                    isinstance(raw_q, (list, tuple))
                    and any(not _exact_scalar(v) for v in raw_q)):
                return False, \
                    f"bundle quantiles {h}/{dname} invalid"
            q = prob_array(raw_q)
            # 101 percentiles is the format; a 2-point "quantile"
            # list mints ranks of 0/50/100 from nothing.
            if q.ndim != 1 or len(q) != 101 \
                    or not np.isfinite(q).all() \
                    or (q < 0).any() or (q > 1).any() \
                    or (np.diff(q) < -1e-9).any():
                return False, \
                    f"bundle quantiles {h}/{dname} invalid"
    if _entry_dissent(_bundle_raw15, (
            "version", "symbol", "features", "feature_set",
            "models", "horizons", "trained_through",
            "trained_at", "ref_quantiles", "base_rates",
            "train_bars", "train_start", "definition",
            "validation", "train_frame", "labelled_bars",
            "spec", "calibrators")):
        return False, "bundle dissent"
    return True, "bundle valid"


def _reference_quantiles(Xv, horizons: dict) -> dict:
    """Per-horizon/direction score distribution of the shipped
    models on their own training rows (101 percentiles each).
    Fresh-row ranks are percentiles against this distribution."""
    quantiles: dict[int, dict] = {}
    for h, entry in horizons.items():
        quantiles[h] = {}
        for dname in ("up", "dn"):
            ps = []
            for m in entry["models"][dname].values():
                raw_obj = m.predict_proba(Xv.copy())
                if _masked(raw_obj):
                    continue
                raw = np.asarray(raw_obj)
                if raw.dtype.kind not in "fiu":
                    continue
                proba = raw.astype(float)
                classes = class_labels(
                    getattr(m, "classes_", [0, 1]))
                if classes is not None \
                        and proba.shape[0] == len(Xv) \
                        and proba_ok(proba, classes):
                    ps.append(prob_array(proba[:, classes.index(1)]))
            p = np.nanmean(ps, axis=0) if ps else np.full(
                len(Xv), np.nan)
            quantiles[h][dname] = (
                np.nanpercentile(p, np.linspace(0, 100, 101))
                .tolist() if np.isfinite(p).any()
                else [float("nan")] * 101)
    return quantiles


def _rank_from_quantiles(score: float, quantiles,
                         _prob_array=prob_array) -> float:
    """Percentile rank of one fresh score against 101 reference
    percentiles (0-100). NaN score -> NaN rank."""
    if not _exact_scalar(score) or _unit(score) is None:
        return float("nan")
    if _masked(quantiles) or (
            isinstance(quantiles, (list, tuple))
            and any(not _exact_scalar(v) for v in quantiles)):
        return float("nan")
    q = _prob_array(quantiles)
    if q.ndim != 1 or len(q) < 2 or not np.isfinite(q).all() \
            or (q < 0).any() or (q > 1).any() \
            or (np.diff(q) < -1e-9).any():
        return float("nan")
    if q[-1] - q[0] <= 1e-7 and q[0] - 1e-7 <= float(score) \
            <= q[-1] + 1e-7:
        # Epsilon hair above a constant reference minted
        # rank 100 / top-1% (round10; rank_series rule).
        return 50.0
    return float(100.0 * (q <= score).mean())


@_pinned16
def train_from_frames(frames: dict, out_path: str | Path, *,
                      as_of=None, stamp: str = "open") -> dict:
    """Train a v3 MTF bundle from the engine's own stack frames and
    save it atomically. Raises ValueError on failed data-quality
    gates — the caller records the precise reason and the old bundle
    (if any) stays untouched. Returns a metadata summary.

    ``as_of`` is the decision instant; when given, any frame bar
    closing after it is refused (audit P5 look-ahead guard).
    ``stamp`` is the frames' stamp convention (see
    ``close_stamped_frames``); normalization happens once here so
    features, labels, and ``trained_through`` share close stamps."""
    try:
        import joblib
    except ImportError:
        # Training genuinely cannot run without joblib; the
        # caller records the failure and the old bundle stays
        # live — same shape as any other training failure.
        raise ValueError(
            "cannot train: joblib is not installed on this host")

    check_output_path(out_path)
    frames = close_stamped_frames(frames, stamp=stamp)
    h1 = frames.get("H1")
    if h1 is None or len(h1) == 0:
        raise ValueError("cannot train: no H1 frame")
    if not isinstance(h1.index, pd.DatetimeIndex):
        raise ValueError("cannot train: H1 frame needs a DatetimeIndex")
    for col in ("open", "high", "low", "close"):
        if col not in h1.columns:
            raise ValueError(f"cannot train: H1 frame lacks '{col}'")
    X = build_mtf_frame(frames, as_of=as_of, stamp="close")
    if len(X) < MIN_USABLE_ROWS_TRAIN:
        raise ValueError(
            f"cannot train: too few usable MTF rows "
            f"({len(X)} < {MIN_USABLE_ROWS_TRAIN})")
    h1 = h1.sort_index()
    atr = _atr(h1).to_numpy(dtype=float)
    # Labels align to H1 bars; reindex to the MTF frame's rows.
    keep = [c for c in X.columns
            if X[c].notna().sum() > 0 and X[c].dropna().nunique() >= 2]
    if not keep:
        raise ValueError("no varying features in frame — cannot train")
    Xv = X[keep].to_numpy(dtype=float)
    horizons: dict[int, dict] = {}
    for h in HORIZONS:
        labels = build_labels_for_horizon(h1, atr, h)
        y_up = labels["y_up"].reindex(X.index)
        y_dn = labels["y_dn"].reindex(X.index)
        known = y_up.notna().to_numpy()
        horizons[h] = _fit_on_rows(Xv, y_up, y_dn, h, known, keep)
        horizons[h]["definition"] = (
            f"big move = favourable excursion >= "
            f"{spec_for(h).fav_mult:g}x ATR before adverse >= "
            f"{spec_for(h).adv_mult:g}x ATR within "
            f"{spec_for(h).horizon} H1 bars")
    try:
        validation = _validate_chronological(X[keep], h1, atr)
    except Exception as exc:  # noqa: BLE001
        validation = {"error": f"validation failed: {exc}"}
    legacy = horizons[72]
    bundle = {
        "version": BUNDLE_VERSION,
        "feature_set": FEATURE_SET,
        "symbol": "XAUUSD",
        "models": legacy["models"],
        "features": keep,
        "base_rates": legacy["base_rates"],
        "train_bars": int(len(X)),
        "train_start": str(X.index[0]),
        "trained_through": str(X.index[-1]),
        "trained_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "definition": legacy["definition"],
        "horizons": horizons,
        "validation": validation,
        "ref_quantiles": _reference_quantiles(Xv, horizons),
        "train_frame": "mt5_stack",
    }
    valid, reason = _validate_bundle(bundle)
    if not valid:
        # Never replace a live bundle with one validation
        # itself refuses (NaN quantiles, junk stamps).
        raise ValueError(f"trained bundle invalid: {reason}")
    out_path = Path(out_path)
    # Atomic swap via mkstemp temp: a predictable name.tmp was
    # a symlink write-through onto whatever it pointed at.
    atomic_write(out_path, lambda tmp: joblib.dump(bundle, tmp))
    return {
        "saved": str(out_path),
        "version": BUNDLE_VERSION,
        "feature_set": FEATURE_SET,
        "symbol": "XAUUSD",
        "trained_at": bundle["trained_at"],
        "train_bars": bundle["train_bars"],
        "trained_through": bundle["trained_through"],
        "horizons": {h: horizons[h]["labelled_bars"] for h in HORIZONS},
        "base_rates": legacy["base_rates"],
        "validation": validation,
        "dropped_constant_features": [c for c in X.columns if c not in keep],
    }


class ScalarConversionError(ValueError):
    """A forecast value that had to be ONE number arrived as a
    multi-element array.  Raised (never silently resolved by
    picking an element) so the failure names the field at fault."""


def _scalar(value, *, field: str) -> float:
    """Extract ONE Python float from a forecast value, honestly.

    Accepts Python numbers, NumPy scalars, and 0-d / 1-element
    arrays — a single-row ``predict_proba`` column is the live
    shape.  A multi-element value is an upstream programming
    error: raise :class:`ScalarConversionError` naming the field
    and the shape instead of silently picking one element.

    This boundary exists because NumPy >= 2 made ``float()`` on
    any ndim >= 1 array a hard TypeError ("only 0-dimensional
    arrays can be converted to Python scalars") where NumPy 1.x
    only deprecated it — the per-model probability carry in
    :func:`score_last_row` shipped on 1.x semantics and killed
    every live forecast cycle the morning the runner restarted
    on a NumPy 2 stack (journal, 2026-11-04)."""
    if isinstance(value, (bool, np.bool_, str, bytes, bytearray)) \
            or _masked(value) or (
                not isinstance(value, np.ndarray)
                and not _exact_scalar(value)):
        raise ScalarConversionError(
            f"{field}: bool/string is not a measurement")
    try:
        raw = np.asarray(value)
    except Exception as exc:
        raise ScalarConversionError(
            f"{field}: non-numeric value") from exc
    if raw.dtype.kind not in "fiu":
        raise ScalarConversionError(
            f"{field}: non-numeric value {value!r}")
    try:
        arr = raw.astype(float)
    except (OverflowError, ValueError) as exc:
        raise ScalarConversionError(
            f"{field}: magnitude is not a measurement") from exc
    if arr.size != 1:
        raise ScalarConversionError(
            f"{field}: expected a single value, got {arr.size} "
            f"values (shape {arr.shape})")
    return float(arr.reshape(-1)[0])


# ── last-row cache (D7) ─────────────────────────────────────────
# score_last_row and TrainedOutlook.predict both need only the
# LAST MTF row, but each rebuilt the whole frame (~300ms at live
# sizes) — twice per scored bar.  The cache holds the last row
# behind a full-content fingerprint (every frame's columns,
# index and values), so a hit is exact: any bar appended, any
# value revised, any column added changes the fingerprint and
# rebuilds.  One entry only — the frames move forward, never
# back to an older shape.  Callers must not mutate the returned
# row (both reindex it, which copies).
_LAST_ROW_CACHE: dict = {"fingerprint": None, "row": None}


def _frames_fingerprint(frames: dict) -> str:
    """Exact content hash of the stack frames, or "" when the
    frames cannot be hashed (the caller then builds fresh)."""
    import hashlib

    try:
        h = hashlib.sha256()
        for tf in sorted(frames):
            frame = frames[tf]
            if frame is None:
                h.update(str(tf).encode("utf-8") + b":none")
                continue
            # perf24c: exact frames only, empty frames are
            # content (dup columns), attrs are content — the
            # old fingerprint skipped all three and served a
            # cached row build_mtf_frame would refuse.
            if type(frame) is not pd.DataFrame:
                return ""
            if frame.attrs:
                h.update(repr(sorted(
                    frame.attrs.items(), key=repr)).encode(
                        "utf-8", "replace"))
            if len(frame) == 0:
                h.update(str(tf).encode("utf-8"))
                h.update(str(tuple(frame.columns)).encode(
                    "utf-8"))
                h.update(b":empty")
                continue
            h.update(str(tf).encode("utf-8"))
            h.update(str(tuple(frame.columns)).encode("utf-8"))
            # Dtypes are content: string OHLC ("4000.0") hashed
            # identical to float OHLC under to_numpy(dtype=float)
            # and the cache served the float row for a corrupt
            # string frame that build_mtf_frame refuses.
            h.update(str(tuple(
                str(frame[c].dtype) for c in frame.columns)
            ).encode("utf-8"))
            h.update(str(frame.index.dtype).encode("utf-8"))
            h.update(np.asarray(frame.index.values).tobytes())
            h.update(np.asarray(
                frame.to_numpy(dtype=float)).tobytes())
        return h.hexdigest()
    except Exception:  # noqa: BLE001
        return ""


@_pinned16
def last_mtf_row(frames: dict, *, as_of=None,
                 stamp: str = "open") -> pd.DataFrame:
    """The last MTF row for these frames — cached behind the
    content fingerprint, rebuilt only when the frames changed.
    An empty frame (no usable rows) is returned empty, not
    raised: the callers report that state in their own words.

    ``as_of`` is the decision instant; when given, any frame bar
    closing after it is refused (audit P5 look-ahead guard). The
    check runs before the cache lookup, so a leaked frame cannot
    slip through on a cached row. ``stamp`` is the frames' stamp
    convention (see ``close_stamped_frames``)."""
    frames = close_stamped_frames(frames, stamp=stamp)
    if as_of is not None:
        from .lookahead import frame_cutoff

        for tf, frame in frames.items():
            frame_cutoff(frame, as_of, what=f"{tf} frame")
    # perf24c gate before cache: subclass frames and
    # dissent/secret attrs refuse exactly as a build would,
    # never ride a warm fingerprint.
    for tf, frame in frames.items():
        if frame is None:
            continue
        if type(frame) is not pd.DataFrame:
            raise ValueError(
                f"cannot build MTF frame: {tf} is not a frame")
        for _k, _v in frame.attrs.items():
            _blob = f"{_k}={_v}".casefold()
            if bare_secret15(f"{_k}={_v}") or \
                    _identity16(str(_k)) or \
                    (type(_v) is str and _identity16(_v)) or \
                    forged_dissent15(str(_k), _v) or any(
                    w in _blob for w in (
                    "feed disconnected", "complete=false",
                    "password=", "token=", "secret=")):
                raise ValueError(
                    f"cannot build MTF frame: {tf} attrs dissent")
    fp = _frames_fingerprint(frames)

    def _row_seal(row):
        try:
            return _cache_seal16(fp, repr((
                tuple(row.columns),
                tuple(str(v) for v in row.index),
                tuple(row.to_numpy(
                    dtype=float).ravel().tolist()))))
        except Exception:  # noqa: BLE001 - unsealable row
            return None

    if fp and _LAST_ROW_CACHE.get("fingerprint") == fp \
            and _LAST_ROW_CACHE.get("row") is not None \
            and _LAST_ROW_CACHE.get("seal") == _row_seal(
                _LAST_ROW_CACHE["row"]):
        # Copy on serve: columns/index/attrs of the cached
        # row were mutable by identity (perf24c).
        return _LAST_ROW_CACHE["row"].copy(deep=True)
    X = build_mtf_frame(frames, as_of=as_of, stamp="close")
    row = X.iloc[[-1]].copy(deep=True) if len(X) else X
    if fp:
        # Read-only cached row: identity is the cache contract,
        # but a caller mutating it must not poison the next
        # scoring of the same frames (round6).
        try:
            vals = row.to_numpy(dtype=float, copy=True)
            vals.setflags(write=False)
            row = pd.DataFrame(vals, index=row.index,
                               columns=row.columns, copy=False)
        except Exception:  # noqa: BLE001,S110 — cache stays usable
            pass
        _LAST_ROW_CACHE.update(
            fingerprint=fp, row=row, seal=_row_seal(row))
    return row.copy(deep=True) if len(row) else row


@_pinned16
def score_last_row(frames: dict, bundle: dict,
                   X_row: pd.DataFrame | None = None,
                   *, as_of=None, stamp: str = "open"
                   ) -> tuple[dict | None, str]:
    """Score the last H1 row's MTF features against a validated
    bundle. Returns (ForecastRanks-like dict, note) — ranks are
    percentiles against the training distribution. Returns
    (None, reason) when scoring is impossible.

    ``X_row`` reuses an already-built last MTF row (the
    forecaster's cached one); omitted, the row comes from the
    module's fingerprint cache, so a second scoring of the same
    frames costs ~10ms, not another ~300ms frame build.

    ``as_of`` is the decision instant; when given, any frame bar
    closing after it is refused (audit P5 look-ahead guard).
    ``stamp`` is the frames' stamp convention; ``bar_time`` in
    the result is the scored bar's CLOSE (the decision instant)."""
    from .mt5 import ForecastRanks  # local import: mt5 owns the rank type

    # Structural guard only: full bundle validation is the
    # loader's job (_validate_bundle at load); scoring must
    # still answer (None, reason) on junk, never crash.
    _prob_array, _class_labels = prob_array, class_labels
    _proba_ok, _unit_snap, _scalar_snap = proba_ok, _unit, _scalar
    _rank_snap = _rank_from_quantiles
    _snap14 = snapshot_modules(
        [__name__, "goldenswing.forecast._guard",
         "goldenswing.forecast.labels",
         "goldenswing.forecast.structure"])
    _entry_dissent14 = _entry_dissent
    _bundle_raw15 = bundle
    if type(bundle) is not dict:
        _snap_b15 = stored_mapping15(bundle)
        if _snap_b15 is not None:
            bundle = _snap_b15
    feats = bundle.get("features") if type(bundle) is dict \
        else None
    if type(feats) is not list:
        feats = sequence_items15(feats)
    if type(bundle) is dict:
        for _ck in ("horizons", "ref_quantiles"):
            if type(bundle.get(_ck)) is not dict:
                _cv = stored_mapping15(bundle.get(_ck))
                if _cv is not None:
                    bundle = {**bundle, _ck: _cv}
    if type(bundle) is not dict \
            or type(feats) is not list or not feats \
            or not all(type(f) is str and f for f in feats) \
            or len(set(feats)) != len(feats) \
            or type(bundle.get("horizons")) is not dict \
            or not bundle["horizons"] \
            or type(bundle.get("ref_quantiles")) is not dict:
        restore_modules(_snap14)
        return None, "bundle invalid: missing features/horizons"
    # Horizon keys: exact positive ints (or digit strings), no
    # normalized duplicates, every entry carrying model dicts
    # and reference quantiles.
    horizon_keys: dict[int, Any] = {}
    for key in bundle["horizons"]:
        h = _canon_horizon(key)
        if h is None or h in horizon_keys or h not in HORIZONS:
            # Unregistered horizon (999999) has no agreed label
            # geometry — it scored NaN ranks as success.
            restore_modules(_snap14)
            return None, "bundle invalid: horizon keys"
        horizon_keys[h] = key
    quantile_keys: dict[int, Any] = {}
    for key in bundle["ref_quantiles"]:
        h = _canon_horizon(key)
        if h is None or h in quantile_keys:
            restore_modules(_snap14)
            return None, "bundle invalid: quantile keys"
        quantile_keys[h] = key
    for h, key in horizon_keys.items():
        entry = bundle["horizons"][key]
        models = entry.get("models") if type(entry) is dict \
            else None
        if type(models) is not dict or not all(
                type(models.get(d)) is dict and models[d]
                for d in ("up", "dn")):
            restore_modules(_snap14)
            return None, f"bundle invalid: horizon {h} models"
        qentry = bundle["ref_quantiles"].get(
            quantile_keys.get(h))
        if type(qentry) is not dict or not all(
                d in qentry for d in ("up", "dn")) or any(
                _masked(qentry[d]) or (
                    isinstance(qentry[d], (list, tuple))
                    and any(not _exact_scalar(v)
                            for v in qentry[d]))
                or len(_prob_array(qentry[d])) != 101
                for d in ("up", "dn")):
            restore_modules(_snap14)
            return None, f"bundle invalid: horizon {h} quantiles"
    # Dissent beside the exact bundle facts (round13):
    # homoglyph model/quantile twins and feature twins score
    # nothing, exactly as _validate_bundle refuses them.
    _folded_feats = [_dissent_compact(_f) for _f in feats]
    if len(set(_folded_feats)) != len(_folded_feats) or any(
            _f in _DISSENT_COMPACTS for _f in _folded_feats) \
            or any(forged_key15(_f) or bare_secret15(_f)
                   for _f in feats):
        restore_modules(_snap14)
        return None, "bundle invalid: feature twin"
    for _h, _key in horizon_keys.items():
        _entry = bundle["horizons"][_key]
        if _entry_dissent(_entry, ("models", "base_rates",
                                   "labelled_bars", "spec",
                                   "calibrators", "definition")) \
                or _entry_dissent(_entry.get("models")
                                  if type(_entry) is dict
                                  else None, ("up", "dn")):
            restore_modules(_snap14)
            return None, f"bundle invalid: horizon {_h} dissent"
        _q = bundle["ref_quantiles"].get(quantile_keys.get(_h))
        if _entry_dissent(_q, ("up", "dn")):
            restore_modules(_snap14)
            return None, f"bundle invalid: horizon {_h} dissent"
    try:
        if type(frames) is not dict:
            restore_modules(_snap14)
            return None, "frames invalid: not a dict"
        frames = close_stamped_frames(frames, stamp=stamp)
        h1 = frames.get("H1")
        if h1 is None or len(h1) == 0 or "close" not in h1.columns \
                or h1.columns.duplicated().any() \
                or not isinstance(h1.index, pd.DatetimeIndex) \
                or h1.index.hasnans \
                or h1.index.duplicated().any():
            restore_modules(_snap14)
            return None, "no H1 frame to score"
        h1 = h1.sort_index()
        if h1["close"].dtype.kind not in "fiu":
            restore_modules(_snap14)
            return None, "last H1 close is corrupt"
        close_v = float(h1["close"].iloc[-1])
        if not np.isfinite(close_v) or close_v <= 0:
            restore_modules(_snap14)
            return None, "last H1 close is corrupt"
        # Foreign-scale series as gold: an EURUSD-scale frame
        # (~1.08) scored ranks under an XAUUSD bundle. Gold
        # has not traded under $100 in the modern era; a
        # sub-$100 close is another instrument (round6).
        if not 100.0 <= close_v <= 20000.0:
            restore_modules(_snap14)
            return None, "last H1 close is not gold scale"
        if {"open", "high", "low"} <= set(h1.columns):
            _arr, _sound = frame_arrays(h1)
            if _arr is None or not _sound[-1]:
                # A supplied X_row bypassed bar soundness: an
                # inverted last bar scored under a fresh stamp.
                restore_modules(_snap14)
                return None, "last H1 bar is corrupt"
        bar_time = h1.index[-1]
        if as_of is not None:
            from .lookahead import frame_cutoff
            for tf, frame in frames.items():
                frame_cutoff(frame, as_of, what=f"{tf} frame")
            cutoff = pd.Timestamp(as_of)
            a, b = bar_time, cutoff
            if (a.tzinfo is None) != (b.tzinfo is None):
                a = a.tz_localize("UTC") if a.tzinfo is None \
                    else a.tz_localize(None)
            if b - a > pd.Timedelta(days=4):
                restore_modules(_snap14)
                return None, (f"stale: last H1 close {bar_time} "
                              f"is over 4 days before as_of")
        if X_row is not None:
            # A supplied row must be THE decision row: one row,
            # stamped exactly at the H1 last close — a stale or
            # future row bypassed the lookahead guard and would
            # score old features under a fresh bar_time.
            if not isinstance(X_row, pd.DataFrame) \
                    or len(X_row) != 1 \
                    or not isinstance(X_row.index, pd.DatetimeIndex) \
                    or X_row.index.hasnans:
                restore_modules(_snap14)
                return None, "supplied X_row is not one stamped row"
            if X_row.index[0] != bar_time:
                restore_modules(_snap14)
                return None, (
                    f"stale X_row: row time {X_row.index[0]} does "
                    f"not match last H1 close {bar_time}")
            row = X_row
        else:
            row = last_mtf_row(frames, as_of=as_of, stamp="close")
    except Exception as exc:  # noqa: BLE001
        restore_modules(_snap14)
        return None, f"cannot build MTF frame: {exc}"
    if len(row) == 0:
        restore_modules(_snap14)
        return None, "no usable MTF rows"
    if row.index[0] != bar_time:
        restore_modules(_snap14)
        return None, (
            f"stale MTF row: {row.index[0]} does not match "
            f"last H1 close {bar_time}")
    if row.columns.duplicated().any() \
            or not set(feats) <= set(row.columns):
        restore_modules(_snap14)
        return None, "MTF row lacks bundle feature columns"
    Xrow = row[feats]
    if any(Xrow[c].dtype.kind not in "fiu" for c in feats):
        restore_modules(_snap14)
        return None, "MTF row feature is bool/string, not numeric"
    Xv = Xrow.to_numpy(dtype=float)
    if not np.isfinite(Xv).all():
        restore_modules(_snap14)
        return None, "MTF row has NaN/non-finite features"
    ranks: dict[int, dict[str, float]] = {}
    model_probs: dict[int, dict[str, list]] = {}
    _bundle_model_ids: set[int] = set()
    # Snapshot every horizon's models/quantiles BEFORE any
    # predict callback (round12): a callback clearing or
    # rebinding a later horizon's entry rewrote clocks that
    # had not spoken yet.
    _snap = {}
    for _h in sorted(horizon_keys):
        _e = bundle["horizons"][horizon_keys[_h]]
        _q = bundle["ref_quantiles"][quantile_keys[_h]]
        _snap[_h] = (
            {d: list(_e["models"][d].values())
             for d in ("up", "dn")},
            {d: list(_q[d]) if isinstance(_q[d], (list, tuple))
             else _q[d] for d in ("up", "dn")})
    feats = list(feats)
    for h in sorted(horizon_keys):
        _models_snap, qentry = _snap[h]
        entry = {"models": _models_snap}
        ranks[h] = {}
        model_probs[h] = {}
        horizon_model_ids = _bundle_model_ids
        for dname in ("up", "dn"):
            # Each predict_proba answers for the ONE scored row, so
            # its [:, 1] column is a 1-element array; extract the
            # scalar through _scalar (float() on the array itself
            # is a hard TypeError on NumPy >= 2 — see _scalar).
            ps = []
            seen_models = set()
            # Snapshot members+classes before callbacks
            # (round10 TOCTOU, as calibrated_probs).
            _members = [
                (m, _class_labels(getattr(m, "classes_", [0, 1])))
                for m in entry["models"][dname]]
            for m, classes in _members:
                if id(m) in seen_models:
                    continue  # aliased object weights once
                seen_models.add(id(m))
                if id(m) in horizon_model_ids:
                    # One object cannot be both barrier races.
                    restore_modules(_snap14)
                    return None, (f"bundle invalid: horizon {h} "
                                  "model aliased across directions/horizons")
                horizon_model_ids.add(id(m))
                try:
                    raw_obj = m.predict_proba(Xv.copy())
                    if _masked(raw_obj):
                        continue  # masked proba states nothing
                    raw = np.asarray(raw_obj)
                except Exception as exc:  # noqa: BLE001
                    restore_modules(_snap14)
                    return None, f"model failed at horizon {h}: {exc}"
                if raw.dtype.kind not in "fiu":
                    continue  # bool/string proba is not a probability
                proba = raw.astype(float)
                if classes is None:
                    continue
                if proba.ndim == 2 and proba.shape[0] != 1 \
                        and classes.count(1) == 1 \
                        and proba.shape[1] == len(classes):
                    # Multi-row answer for a one-row input: fail
                    # loudly (scalar-guard contract), never pick
                    # an element or silently drop the model.
                    _scalar_snap(proba[:, classes.index(1)],
                            field=f"per-model probability "
                                  f"(horizon {h}, {dname})")
                if proba.shape[0] != 1 or not _proba_ok(
                        proba, classes):
                    continue
                v = _unit_snap(_scalar_snap(
                    proba[:, classes.index(1)],
                    field=f"per-model probability "
                          f"(horizon {h}, {dname})"))
                if v is not None:
                    ps.append(v)
            if not ps:
                # Every model stated nothing (junk/bool proba):
                # "forecast scored" with NaN ranks was a
                # fabricated success downstream reads as quiet.
                restore_modules(_snap14)
                return None, (f"no usable model probs at "
                              f"horizon {h} {dname}")
            p = float(np.mean(ps))
            # F1: keep the per-model spread the mean hides — the
            # outlook's disagreement measure reads it.
            model_probs[h][dname] = ps
            rank = _rank_snap(p, qentry[dname])
            if not np.isfinite(rank):
                restore_modules(_snap14)
                return None, (f"invalid reference quantiles at "
                              f"horizon {h} {dname}")
            ranks[h][dname] = rank
    restore_modules(_snap14)
    if _entry_dissent14(_bundle_raw15, (
            "version", "symbol", "features", "feature_set",
            "models", "horizons", "trained_through",
            "trained_at", "ref_quantiles", "base_rates",
            "train_bars", "train_start", "definition",
            "validation", "train_frame", "labelled_bars",
            "spec", "calibrators")) or any(
            _entry_dissent14(
                bundle["horizons"][horizon_keys[_h]],
                ("models", "base_rates", "labelled_bars",
                 "spec", "calibrators", "definition"))
            for _h in horizon_keys):
        # Callback-planted dissent voids the score (round14).
        restore_modules(_snap14)
        return None, "bundle invalid: dissent"
    return ForecastRanks(
        bar_time=bar_time,
        close=float(close_v),
        ranks=ranks,
        horizons=tuple(sorted(ranks)),
        model_probs=model_probs,
    ), "forecast scored"


#: Sentinel for "no bundle passed": distinct from an explicitly
#: passed None (which means "there is no bundle").  Lets callers
#: that already hold the loaded bundle reuse it instead of paying
#: another multi-hundred-MB joblib.load on every /status render.
_UNSET: Any = object()


@_pinned16
def bundle_accrual(bundle_path: str | Path, h1,
                   bundle: dict | None | Any = _UNSET) -> dict:
    """The ensemble bundle's retrain accrual as DATA
    (completion-04): new H1 bars accrued against
    ``MIN_NEW_BARS_RETRAIN`` since the bundle's training cutoff.
    ``needs_training`` is this computation's verdict; the status
    surface and the runtime manifest read the same numbers.

    D7: ``bundle`` reuses an already-loaded bundle (the
    forecaster's mtime-cached one) — every /status render and
    every D1 close used to joblib.load the multi-hundred-MB file
    again.  Omitted, the bundle loads from ``bundle_path`` as
    before; explicitly None means no bundle (same accrual as a
    missing file, without touching the path)."""
    acc: dict = {
        "new_bars": None, "threshold": MIN_NEW_BARS_RETRAIN,
        "trained_through": None, "due": True, "cause": None,
        "reason": ""}
    if isinstance(bundle_path, (bool, int, float, np.bool_)):
        acc.update(cause="no_bundle",
                   reason="no forecaster bundle configured")
        return acc
    path = Path(bundle_path)
    if bundle is _UNSET:
        if not path.is_file():
            acc.update(cause="no_bundle",
                       reason=f"no forecaster bundle at {path}")
            return acc
        try:
            import joblib
        except ImportError:
            # Missing optional dependency, not a bad bundle: the
            # accrual is unknown, retraining is due, and the
            # reason says why — never a raise out of /status.
            acc.update(
                cause="unavailable",
                reason=("bundle exists but joblib is not installed "
                        "on this host — forecast unavailable"))
            return acc
        try:
            bundle = joblib.load(path)
        except Exception as exc:  # noqa: BLE001
            acc.update(cause="unloadable",
                       reason=f"bundle unloadable ({exc}) — retraining")
            return acc
    elif bundle is None:
        acc.update(cause="no_bundle",
                   reason=f"no forecaster bundle at {path}")
        return acc
    valid, reason = _validate_bundle(bundle)
    if not valid:
        acc.update(cause="invalid",
                   reason=f"bundle invalid ({reason}) — retraining")
        return acc
    through = pd.Timestamp(bundle["trained_through"])
    if h1 is None or not hasattr(h1, "index") or not isinstance(
            h1.index, pd.DatetimeIndex):
        acc.update(cause="invalid",
                   reason="h1 frame unusable — retraining")
        return acc
    idx = h1.index[~h1.index.isna()].unique()
    # A naive stamp (old bundle, hand-edited stamp) must not crash
    # the comparison against a tz-aware stack: read it under the
    # engine's UTC convention, and vice versa for a naive stack.
    if idx.tz is not None and through.tzinfo is None:
        through = through.tz_localize("UTC")
    elif idx.tz is None and through.tzinfo is not None:
        # Convert by offset, never strip it (round13).
        through = through.tz_convert("UTC").tz_localize(None)
    # trained_through is a CLOSE stamp: the next bar's open
    # equals it and is genuinely new — count >=, not >.
    new_bars = int((idx >= through).sum())
    acc.update(new_bars=new_bars,
               trained_through=str(bundle["trained_through"]))
    if new_bars >= MIN_NEW_BARS_RETRAIN:
        acc.update(due=True, cause="new_bars",
                   reason=f"{new_bars} new H1 bars since {through}")
    else:
        acc.update(
            due=False, cause=None,
            reason=(f"bundle current ({new_bars} new H1 bars "
                    f"< {MIN_NEW_BARS_RETRAIN})"))
    return acc


@_pinned16
def needs_training(bundle_path: str | Path, h1,
                   bundle: dict | None | Any = _UNSET
                   ) -> tuple[bool, str]:
    """Does the engine need to (re)train? No bundle, an unloadable
    bundle, or a bundle failing full validation all mean yes.
    Otherwise yes only when MIN_NEW_BARS_RETRAIN H1 bars arrived
    since trained_through. Never raises on a bad bundle — a bad
    bundle is a reason to train, not a crash.  ``bundle`` reuses
    an already-loaded bundle (see bundle_accrual)."""
    acc = bundle_accrual(bundle_path, h1, bundle=bundle)
    return bool(acc["due"]), str(acc["reason"])
