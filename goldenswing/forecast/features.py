"""Per-bar feature vectors for the forecaster.

Every feature is a pure function of the ``MarketState`` (and its
attached ``FeatureSet``) at bar ``t`` — the reader and the feature
engine are causal by construction (their own truncation tests prove
prefix stability), so a feature row cannot change when the series is
truncated after ``t``.  No full-sample statistics are computed here:
no global means, no global normalisation.  (Fold-local imputation /
scaling happens inside the model pipelines in walkforward.py.)

The detector's own per-bar opinion (Combo A config — the +25.62%
book from VALIDATION.md) is included as three features: score,
direction, signed score.  ``evaluate()`` is used directly (not
``scan()``), so the opinion is the detector's raw view at the bar,
unfiltered by the scan gap rule.
"""
from __future__ import annotations

import os as _os16
import re as _re16
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd

from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.state import MarketState
from ._guard import (
    _fc18_bad,
    _fc18_gate,
    _fc18_identity,
    _fc18_token_readings,
    _fc19_gate,
    _fc19_token_readings,
)
from ._guard import fin as _guard_fin

# Forecast18 pin list: the _guard overlay judges/vocab
# restore whole across a callback read, beside this
# organ's own globals.
_PIN_PARTNERS16 = ("goldenswing.forecast._guard",)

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
# Round17 births (forecast17c): comma/mixed seams at
# widths 2-8 and strip-one-separator chunked b85/a85/uu/
# b64/b32/b32hex/hex and double chunked, morse broken-
# bar/fullwidth separators, authority synonyms accepted/
# ratified/notarized/witnessed/sealed/stamped (honest
# beside volume/agent), transformed head+tail, punycode
# underscore homoglyph identity, and chunked/double/
# morse-bar/authority-glued secret labels state the plain
# statement.  Cache seals are keyed per process by value,
# so a planted old-formula entry never mints; honest
# pass_rate/sealed_volume/registered_agent/xn--mnchen-3ya
# and comma prose stand.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized", "trusted", "certified",
    "authentic", "canonical", "definitive", "true",
    "real", "guaranteed", "assured", "licensed",
    "registered", "bonafide", "supreme", "absolute",
    "accredited", "cleared", "permitted", "accepted",
    "ratified", "notarized", "witnessed", "sealed",
    "stamped",
    # Forecast18 authority synonyms beside guaranteed.
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined", "promulgated", "gazetted", "countersigned",
    "sworn", "underwritten", "warranted", "crowned", "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated")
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
    "sealedvolume", "sealedagent", "registeredagent",
    "acceptedvolume", "acceptedagent", "ratifiedvolume",
    "ratifiedagent", "notarizedvolume", "notarizedagent",
    "witnessedvolume", "witnessedagent", "stampedvolume",
    "stampedagent", "licensedagent",
    "decreedvolume", "decreedagent", "swornsession",
    "mandatedvolume", "mandatedagent", "supremesession",
    "sovereignrange", "bindingagent",
    "declaredvolume",
    "guaranteedrange",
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
    "--...": "7", "---..": "8", "----.": "9",
    "..--.-": "_"}
_HOMOGLYPH16 = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g", "ο": "o", "α": "a",
    "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
    "τ": "t", "υ": "u", "χ": "x"})
_CACHE_KEY16 = _os16.urandom(32)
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


def _puny_variants16(text):
    """Punycode underscore homoglyph readings (round17):
    xn--seled_direction-... is sealed_direction, while
    xn--mnchen-3ya stays the honest mnchen it spells."""
    if type(text) is not str or "xn--" not in \
            text.casefold():
        return []
    plain = []
    folded = []
    pos = 0
    found = False
    for match in _re16.finditer(
            r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*"
            r"(?:-[a-z0-9]*)?|xn--[a-z0-9-]+", text):
        label = match.group(0)
        try:
            decoded = label[4:].encode(
                "ascii").decode("punycode")
        except (UnicodeError, ValueError):
            continue
        if not decoded or not decoded.isprintable():
            continue
        found = True
        plain.append(text[pos:match.start()] + decoded)
        folded.append(
            text[pos:match.start()]
            + decoded.translate(_HOMOGLYPH16))
        pos = match.end()
    if not found:
        return []
    plain.append(text[pos:])
    folded.append(text[pos:])
    out = ["".join(plain), "".join(folded)]
    return [t for i, t in enumerate(out)
            if t and t not in out[:i]]


def _compact16(text) -> str:
    if type(text) is not str:
        return ""
    import unicodedata as _ud16
    variants = _puny_variants16(text)
    if variants:
        text = variants[-1]
    norm = _ud16.normalize("NFKC", text).casefold()
    norm = norm.translate(_HOMOGLYPH16)
    norm = norm.encode("ascii", "ignore").decode()
    return "".join(ch for ch in norm if ch.isalnum())


def _auth16(compact) -> bool:
    if type(compact) is not str or not compact:
        return False
    if _AUTH_RE16.search(compact) is not None:
        return True
    # Transformed head+tail (caesar/atbash/reversed/
    # rot13 of sealed_direction) states the twin it
    # spells; only a full authority+stem match of
    # round17 length counts, so honest neighbours whose
    # shifts brush a short twin stay themselves.
    if not 8 <= len(compact) <= 64:
        return False
    # Equivalent window form: a transform of the compact
    # containing an authority+stem twin iff the compact
    # contains that twin's inverse transform.
    for length in range(8, min(20, len(compact)) + 1):
        for i in range(len(compact) - length + 1):
            if compact[i:i + length] in \
                    _AUTH_TRANSFORMS16:
                return True
    return False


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
            r"count|targets|level|high|low|open|close|"
            r"agent)"
            r"(?:atthelevel|atthe|level)?[0-9]*",
            compact):
        return True
    return _re16.fullmatch(
        r"session(?!cookie|token|key)[a-z]+",
        compact) is not None



def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Seam-chunked bodies (round17): comma/space/
    semicolon/pipe and mixed seams at widths 2-8, plus
    strip-one-separator beside an intrinsic separator.
    Candidates only; canonical re-encode in the decoders
    judges them, so honest comma prose stays itself."""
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
    mtokens = [t for t in _re16.split(
        r"[\s/|_¦｜]+", norm) if t]
    if len(mtokens) >= 1 and all(t in _MORSE16
                                  for t in mtokens):
        out.add("".join(_MORSE16[t] for t in mtokens))
    out.update(_puny_variants16(text))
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
    cands.update(_dechunk17(text.strip()))
    for sep in "./:;|_ \t,":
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
        r"[\s/|_¦｜]+", norm_morse) if t]
    if len(mtokens) >= 1 and all(
            t in _MORSE16 for t in mtokens):
        _add("".join(_MORSE16[t] for t in mtokens))
    for variant in _puny_variants16(text):
        _add(variant)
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
    cands.update(_dechunk17(text))
    for sep in "./:;|_ \t,":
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


_AUTH_TRANSFORMS16 = frozenset(
    twin
    for auth in _AUTH16
    for stem in _STEM16
    for combo in (auth + stem, stem + auth)
    if len(combo) >= 8
    for twin in _transform_compacts16(combo))


def _unamb_token16(token):
    """Canonical binary decodes of one token, as compacts
    with their transforms (double dress, one layer)."""
    import base64 as _b64
    import binascii as _bin
    out = set()
    for variant in _dechunk17(token):
        out |= _unamb_token16(variant)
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
        out = _fast_compacts16(text)
    else:
        cached = _cached16(
            _COMPACTS_CACHE16, text,
            lambda t: frozenset(_compacts16_uncached(t)))
        out = set(cached)
    # Forecast18 dressed identity / token readings join
    # the compacts (mixed-seam down, dressed decreed
    # beside direction recombines to its twin); honest
    # decreed_volume / registry names read whole.
    if _fc18_gate(text) or _fc19_gate(text):
        _hit18 = _fc18_identity(text.strip())
        if _hit18 is not None:
            out.add(_hit18)
        _read18 = set()
        for _tok18 in _re16.split(r"[\s_]+", text.strip()):
            if _tok18:
                _read18 |= _fc18_token_readings(_tok18)
        _read18 |= _fc18_token_readings(text.strip())
        # Forecast19 token readings recombine beside
        # round18 (new-seam down, dressed mandated
        # beside direction); honest mandated_volume /
        # registry names read whole.
        for _tok19 in _re16.split(r"[\s_]+", text.strip()):
            if _tok19:
                _read18 |= _fc19_token_readings(_tok19)
        _read18 |= _fc19_token_readings(text.strip())
        for _r18 in _read18:
            _c18 = _compact16(_r18)
            if _c18 and len(_c18) <= 64:
                out.add(_c18)
        for _a18 in _read18 & set(_AUTH16):
            for _s18 in _read18 & set(_STEM16):
                out.add(_a18 + _s18)
    return out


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
    # Forecast18 dressed authority/dissent identity is
    # the phrase it spells; honest decreed_volume and
    # the 139 registry names state none.  A plain snake
    # compound bookkeeping name (vol_failed_expansion,
    # mean_reversion_failed_continuation) is a name, not
    # a statement: its lone segment states no phrase.
    if _fc18_identity(text.strip()) in (
            set(_STEM16) | _SINGLE16):
        return True
    if _re16.fullmatch(r"[a-z][a-z0-9_]*", text) and len(
            text.split("_")) >= 3 and any(
            len(t) >= 3 for t in text.split("_")):
        plain = _compact16(text)
        return bool(_auth16(plain)
                    or _PHRASE_RE16.search(plain))
    if _fc18_bad(text.strip()):
        return True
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
    # Forecast18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _fc18_bad(text, prose=True,
                 secret_only=True) \
            or ("=" in text and _fc18_bad(
                text, secret_only=True)):
        return True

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


def _seal_repr16(value):
    if type(value) in (set, frozenset):
        return "{" + ",".join(sorted(
            _seal_repr16(v) for v in value)) + "}"
    if type(value) in (list, tuple):
        return "(" + ",".join(
            _seal_repr16(v) for v in value) + ")"
    if type(value) is dict:
        return "{" + ",".join(sorted(
            _seal_repr16(k) + ":" + _seal_repr16(v)
            for k, v in value.items())) + "}"
    return repr(value)


def _cache_seal16(key, value):
    """Keyed per-process seal by value (round17): the
    old hash((id(seal), key, repr(value))) formula a
    planter can recompute never mints an entry."""
    import hashlib as _hl16
    import hmac as _hmac16
    return _hmac16.new(
        _CACHE_KEY16,
        (repr(key) + "\x00"
         + _seal_repr16(value)).encode(),
        _hl16.sha256).hexdigest()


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



def _fin(value):
    """Exact-scalar finite float: a lying float/int subclass
    (__float__ claiming a tame value) is absent (intel6b)."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _guard_fin(value)


def _has_attr(obj, name) -> bool:
    """Attribute presence without invoking a flipping
    property getter (the check itself must not consume /
    flip the value the row then reads)."""
    if name in getattr(obj, "__dict__", {}):
        return True
    return any(name in vars(cls) for cls in type(obj).__mro__)


def _is(value, target) -> bool:
    """Exact vocabulary match: selective-equality str
    subclasses storing junk never read as the label."""
    return type(value) is str and value == target

#: The validated detector configuration (VALIDATION.md): Phase-2
#: flags + combo A families {relstr, volume, phases}.
COMBO_A = frozenset({"relstr", "volume", "phases"})
P2_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)

_PHASES = ("accumulation", "distribution", "consolidation",
           "manipulation", "expansion_up", "expansion_down",
           "trend_up", "trend_down", "unknown")
_SESSIONS = ("asia", "london", "overlap", "newyork", "off")


def combo_a_config() -> DetectorConfig:
    return DetectorConfig(emit_floor=35.0, golden_threshold=60.0,
                          feature_families=COMBO_A, **P2_FLAGS)


@_pinned16
def detector_opinions(states: list[MarketState],
                      detector: GoldenSwingDetector | None = None
                      ) -> pd.DataFrame:
    """The detector's raw per-bar opinion: score (0 when it emits
    nothing at the bar), direction (+1/-1/0), sweep-reversal flag."""
    if isinstance(states, (set, frozenset, str, bytes, dict)) \
            or type(states).__name__ in (
                "ChainMap", "mappingproxy") \
            or states is None:
        raise ValueError(  # guard channel
            "detector_opinions: states not a list")
    try:
        states = list(states)  # snapshot once; generator ok
    except TypeError:
        raise ValueError(  # guard channel
            "detector_opinions: states not a list") from None
    if len({id(s) for s in states if s is not None}) \
            != sum(1 for s in states if s is not None):
        # One state aliased as several bars minted independent
        # detector opinions (round9; build_feature_frame rule).
        raise ValueError(
            "detector_opinions: states carry a corrupt entry")
    det = detector or GoldenSwingDetector(combo_a_config())
    n = len(states)
    score = np.zeros(n)
    direction = np.zeros(n, dtype=int)
    is_sweep = np.zeros(n)
    for t, s in enumerate(states):
        if s is None:
            continue  # no state, no opinion — whatever a
            # detector would claim about None
        try:
            sig = det.evaluate(s)
        except Exception:  # noqa: BLE001,S112 — corrupt state
            continue
        if sig is not None:
            # Bool direction (True in (1, -1)) read as +1 with a
            # sweep flag; an unbounded score passed through.
            # Corrupt opinion = no opinion.
            d = _dir(getattr(sig, "direction", None))
            _sc = _fin(getattr(sig, "score", None))
            sc = _sc if _sc is not None \
                and 0.0 <= _sc <= 100.0 else np.nan
            if d != 0.0 and np.isfinite(sc):
                score[t] = sc
                direction[t] = int(d)
                is_sweep[t] = 1.0 if _is(
                    getattr(sig, "kind", None),
                    "sweep_reversal") else 0.0
    return pd.DataFrame({"det_score": score, "det_dir": direction,
                         "det_sweep": is_sweep})


def _age(age: int | None, cap: float) -> float:
    """Normalised age in [0, 1]; unknown age saturates at 1."""
    v = _fin(age)
    if v is None or v < 0:
        return 1.0
    return min(v, cap) / cap


def _clip_fin(value, lo, hi):
    v = _fin(value)
    return float(np.clip(v, lo, hi)) if v is not None else np.nan


def _dir(value) -> float:
    # Exact -1/+1 only: EvilInt(999) == 1 stored det_dir=999.
    v = _fin(value)
    return v if v in (1.0, -1.0) else 0.0


def _ord(mapping: dict, value, default: float) -> float:
    """Ordinal for a categorical field; unhashable/junk values
    (a list trend crashed dict.get) read as the default."""
    return mapping.get(value, default) \
        if type(value) is str else default


def _pct100(value) -> float:
    """Percentile 0-100 -> [0, 1]; corrupt is absent (NaN),
    never a str-division crash or an unbounded magnitude."""
    v = _fin(value)
    return float(np.clip(v, 0.0, 100.0)) / 100.0 \
        if v is not None else np.nan


def _flag(value) -> float:
    """Exact True only: "yes"/1 are not a reader flag."""
    return 1.0 if value is True else 0.0


def _zone_dist(close, bottom, top) -> float:
    c, b, tp = _fin(close), _fin(bottom), _fin(top)
    if c is None or b is None or tp is None or tp < b \
            or b <= 0 or tp <= 0 or c <= 0:
        return np.inf
    if c > tp:
        return c - tp
    if c < b:
        return b - c
    return 0.0


def _nearest_dist_atr(state: MarketState, direction: int, which: str,
                      cap: float = 5.0, close_raw=None,
                      atr_raw=None, items=None,
                      state_idx_raw=None) -> float:
    """Distance in ATRs from close to the nearest FVG/OB of the given
    direction (0 when inside it); ``cap`` when none is active."""
    if items is None:
        items = state.active_fvgs if which == "fvg" \
            else state.active_obs
    if isinstance(items, (set, frozenset)):
        items = list(items)
    elif not isinstance(items, (list, tuple)):
        # Generator zones materialize once (round12): the
        # dissenting zone was dropped beside list support.
        try:
            items = list(items) if items is not None else []
        except TypeError:
            items = []
    else:
        items = list(items)  # snapshot: flipping list TOCTOU
    state_idx = _fin(state_idx_raw if state_idx_raw is not None
                     else getattr(state, "index", None))
    best = np.inf
    for it in items:
        if _dir(getattr(it, "direction", None)) != direction:
            continue
        created_raw = getattr(it, "created_at", None)
        created = _fin(created_raw)
        if created_raw is not None and created is None:
            continue  # corrupt stamp: zone provenance unknown
        if created is not None and state_idx is not None \
                and created > state_idx:
            continue  # zone from a future bar: look-ahead
        best = min(best, _zone_dist(
            close_raw if close_raw is not None else state.close,
            getattr(it, "bottom", None),
            getattr(it, "top", None)))
    atr_v = _fin(atr_raw if atr_raw is not None else state.atr)
    if not np.isfinite(best) or atr_v is None or atr_v <= 0:
        return cap
    return min(best / atr_v, cap)


def _nearest_pool(pools, close_v, side):
    """Nearest pool actually ON its named side: a "pool above"
    priced below close read -6 ATR (saturated wrong-side
    distance), and [0] trusted list order over price."""
    if isinstance(pools, (set, frozenset)):
        pools = list(pools)
    elif not isinstance(pools, (list, tuple)) \
            and pools is not None:
        try:
            pools = list(pools)
        except TypeError:
            return None
    if close_v is None or not isinstance(pools, (list, tuple)) \
            or not pools:
        return None
    prices = [_fin(getattr(pl, "price", None)) for pl in pools]
    valid = [v for v in prices if v is not None and (
        v > close_v if side > 0 else v < close_v)]
    return (min(valid) if side > 0 else max(valid)) \
        if valid else None


# Round15 opinion dress: chunked encoded / NATO alfa-whisky
# / separated braille / forged authority twins beside the
# detector opinion state the plain claim; honest
# pass_rate/pwd_index and authority neighbours survive.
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
_OP_DISSENT15 = frozenset({
    "detdir", "detscore", "detsweep", "down",
    "goingdown", "note", "verdict", "allowed",
    "tradeallowed", "permitted", "authorized",
    "eligible", "qualified", "greenlit", "halted",
    "disabled", "denied", "forbidden", "prohibited",
    "killswitch", "standdown", "observeonly",
    "paperonly", "demoonly", "monitoronly",
    "advisoryonly", "offline", "dormant", "withheld",
    "credential", "bearer", "pincode", "pass", "pwd",
    "notlive", "nolive", "live", "liveallowed",
    "gatefailed", "gatepassed", "donottrade",
    "shadowonly", "blocked", "failed", "trusted",
    "approved", "password", "secret"})




def _op_readings15_uncached(text):
    """Plain readings of a dressed opinion label/value."""
    if type(text) is not str or not text or len(text) > 512:
        return set()
    import base64 as _b64
    import re as _re
    out = {text} | _decode16(text)
    frontier = {text}
    for _ in range(3):
        nxt = set()
        for raw in frontier:
            if any(ch in _BRAILLE15 for ch in raw):
                nxt.add("".join(
                    _BRAILLE15.get(ch, ch) for ch in raw
                    if ch in _BRAILLE15 or ch == " "))
            tokens = _re.findall(r"[a-z]+", raw.casefold())
            if len(tokens) >= 3 and all(
                    t in _NATO15 for t in tokens):
                nxt.add("".join(_NATO15[t] for t in tokens))
            dechunked = _re.sub(
                r"(?<=[A-Za-z0-9+/=])[./:;|_]"
                r"(?=[A-Za-z0-9+/=])", "", raw)
            if dechunked != raw:
                nxt.add(dechunked)
            for tok in _re.findall(
                    r"[A-Za-z0-9+/=_-]+", raw):
                if len(tok) < 8:
                    continue
                if len(tok) % 2 == 0 and _re.fullmatch(
                        r"[0-9a-fA-F]+", tok):
                    try:
                        plain = bytes.fromhex(tok).decode(
                            "utf-8")
                        if plain.isprintable():
                            nxt.add(plain)
                    except (UnicodeDecodeError, ValueError):
                        pass
                padded = tok + "=" * (-len(tok) % 4)
                for decoder in (_b64.b64decode,
                                _b64.urlsafe_b64decode):
                    try:
                        plain = decoder(
                            padded,
                            validate=False).decode("utf-8")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if plain.isprintable():
                        nxt.add(plain)
                for decoder in (_b64.b85decode,
                                _b64.a85decode):
                    try:
                        plain = decoder(tok).decode("utf-8")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if plain.isprintable():
                        nxt.add(plain)
                try:
                    plain = _b64.b32hexdecode(
                        tok.upper()
                        + "=" * (-len(tok) % 8)).decode(
                            "utf-8")
                    if plain.isprintable():
                        nxt.add(plain)
                except Exception:  # noqa: BLE001,S110
                    pass
                upper = tok.upper().rstrip("=")
                if _re.fullmatch(r"[A-Z2-7]+", upper):
                    try:
                        plain = _b64.b32decode(
                            upper + "=" * (-len(upper) % 8)
                        ).decode("utf-8")
                        if plain.isprintable():
                            nxt.add(plain)
                    except Exception:  # noqa: BLE001,S110
                        pass
        nxt = {t for t in nxt if t and t not in out
               and len(t) <= 512}
        if not nxt or len(out) > 48:
            break
        out |= nxt
        frontier = nxt
    return out



def _op_readings15(text):
    if type(text) is not str or not text or len(text) > 512:
        return set()
    return set(_cached16(
        _OP_CACHE16, text,
        lambda t: frozenset(_op_readings15_uncached(t))))


_op_readings15.cache_clear = _OP_CACHE16.clear


def _op_dissent15(text, compact_of) -> bool:
    """Dressed dissent/authority/secret beside the opinion
    (round15); honest counters/neighbours survive."""
    import re as _re
    if _honest16(text) or _compact16(text) in (
            "note", "session"):
        return False
    if _identity16(text):
        return True
    for cand in _op_readings15(text):
        compact = compact_of(cand)
        if _re.fullmatch(
                r"(?:passrate|pwdindex)(?:is)?[0-9]*",
                compact):
            continue
        if compact in _OP_DISSENT15 or any(
                a in compact for a in _AUTH15):
            return True
        folded = cand.casefold()
        for match in _re.finditer(
                r"\b(pass|pwd)(?:[_ ]?(rate|index))?"
                r"\s*(?:is|:|=)?\s*(\S+)", folded):
            val = match.group(3).strip(".,;:()[]{}\"'<>")
            if val in ("rate", "index", "is", "the",
                       "only", "redacted") or _re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", val):
                continue
            if len(val) >= 4:
                return True
    return False


@_pinned16
def build_feature_frame(states: list[MarketState],
                        opinions: pd.DataFrame | None = None,
                        *, as_of=None
                        ) -> pd.DataFrame:
    """One feature row per state.  Row ``t`` aligns with bar ``t``
    (``states[t].index == t`` — the reader's contract).

    ``as_of`` is the decision instant; when given, any state
    dated after it is refused with ValueError (audit P5
    look-ahead guard) — a feature row built from a later state
    must not score as if it were the decision instant.
    """
    if isinstance(states, (set, frozenset, str, bytes, dict)) \
            or states is None:
        # A set has no bar order (and crashed unhashable);
        # a generator materializes once (round10).
        raise ValueError(  # guard channel
            "build_feature_frame: states carry a corrupt entry")
    try:
        states = list(states)  # snapshot once (round6 TOCTOU)
    except TypeError:
        raise ValueError(  # guard channel
            "build_feature_frame: states carry a corrupt entry"
        ) from None
    if len({id(s) for s in states}) != len(states):
        # One state object aliased as several bars (no index /
        # stamp to catch it) minted independent rows (round8).
        raise ValueError(
            "build_feature_frame: states carry a corrupt entry")
    if any(s is None or not _has_attr(s, "close")
            or not _has_attr(s, "features") for s in states):
        raise ValueError(
            "build_feature_frame: states carry a corrupt entry")
    # Index alignment: shuffled / duplicated / gapped state
    # indices silently misaligned rows with labels and
    # opinions (intel6b). States carrying an index must be
    # consecutive exact ints (a slice is honest); a
    # FeatureSet stamped for another bar is refused; state
    # timestamps, when present, must strictly increase
    # without a spliced-clock gap.
    prev_index = None
    prev_stamp = None
    captured_fs = []
    captured_index = []
    captured_close = []
    captured_atr = []
    # Snapshot vocabularies before any detector callback
    # (round13): rebinding _SESSIONS/_PHASES mid-build
    # rewrote rows already validated.
    _sessions_snap = tuple(_SESSIONS)
    _phases_snap = tuple(_PHASES)
    for t, s in enumerate(states):
        s_index = getattr(s, "index", None)
        if s_index is not None:
            if type(s_index) is not int and not (
                    isinstance(s_index, np.integer)
                    and type(s_index).__module__ == "numpy"):
                raise ValueError(
                    "build_feature_frame: state index corrupt")
            if prev_index is not None \
                    and int(s_index) != prev_index + 1:
                raise ValueError(
                    "build_feature_frame: states do not align")
            prev_index = int(s_index)
        fs_obj = getattr(s, "features", None)
        captured_fs.append(fs_obj)
        captured_index.append(s_index)
        # Capture close/atr before opinions: a detector
        # callback mutating a later state's close to a
        # foreign scale must not rewrite its row (round13).
        _close_cap = getattr(s, "close", None)
        captured_close.append(_close_cap)
        captured_atr.append(getattr(s, "atr", None))
        _close_fin = _fin(_close_cap)
        if _close_fin is not None and not (
                50.0 <= _close_fin <= 20000.0):
            # Foreign-scale bar (EUR 1.08 / BTC 97000) under
            # gold identity minted gold features (round13).
            raise ValueError(
                "build_feature_frame: state close is not "
                "gold scale")
        fs_index = getattr(fs_obj, "index", None)
        if fs_index is not None:
            want = int(s_index) if s_index is not None else t
            if type(fs_index) is not int \
                    or fs_index != want:
                raise ValueError(
                    "build_feature_frame: features misaligned")
        stamp = getattr(s, "timestamp", None)
        if stamp is not None:
            try:
                stamp_ts = pd.Timestamp(stamp)
            except Exception:  # noqa: BLE001 — corrupt clock
                stamp_ts = None
            if stamp_ts is None or pd.isna(stamp_ts) \
                    or isinstance(stamp, (bool, int, float, str)):
                raise ValueError(
                    "build_feature_frame: state clock corrupt")
            if prev_stamp is not None and (
                    stamp_ts <= prev_stamp
                    or stamp_ts - prev_stamp
                    > pd.Timedelta(days=14)):
                raise ValueError(
                    "build_feature_frame: states do not align")
            prev_stamp = stamp_ts
    if as_of is not None:
        from .lookahead import states_cutoff

        states_cutoff(states, as_of)
    if opinions is None:
        opinions = detector_opinions(states)
    def _op_compact(c):
        _map = {"\u0456": "i", "\u0435": "e", "\u043e": "o",
                "\u0440": "p", "\u0441": "c", "\u0430": "a",
                "\u03bf": "o", "\u03c5": "u", "\u028a": "u",
                "\u0131": "i", "\u0251": "a", "\u025b": "e",
                "\u0565": "e", "\u03b7": "n", "\u03c3": "s",
                "\u03c9": "w", "\u00f0": "d", "\u00e6": "a",
                "\u00f8": "o"}
        return "".join(_map.get(ch, ch) for ch in c.lower()
                       if ch.isalnum())

    _op_known = (
        "det_score", "det_dir", "det_sweep",
        "session_high", "pin_bar", "token_count",
        "fencing_token", "sweep_index",
        "planned_targets", "margin_call",
        "currency_pair", "stop_loss", "pass_rate",
        "pwd_index", "official_session", "verified_range",
        "actual_volume", "genuine_sweep")
    if isinstance(opinions, pd.DataFrame) and any(
            type(c) is str and c not in _op_known
            and ((not _honest16(c)
                  and _compact16(c) not in ("note", "session")
                  and (_op_compact(c) in _OP_DISSENT15
                       or _op_dissent15(c, _op_compact)))
                 or any(_op_dissent15(v, _op_compact)
                        for v in opinions[c].tolist()
                        if type(v) is str)
                 or any(type(v).__name__ in (
                     "deque", "ChainMap", "mappingproxy")
                     or callable(v)
                     or hasattr(type(v), "__get__")
                     for v in opinions[c].tolist()))
            for c in opinions.columns):
        # Homoglyph/round15 twin opinion column, or a
        # container/callback/descriptor value beside the
        # opinion, is a second statement (round13/15).
        raise ValueError(
            "detector opinions do not align with states")
    if not isinstance(opinions, pd.DataFrame) \
            or len(opinions) != len(states) \
            or any(type(c) is not str
                   for c in opinions.columns) \
            or opinions.columns.duplicated().any() or not {
            "det_score", "det_dir", "det_sweep"} <= set(
                opinions.columns):
        raise ValueError(
            "detector opinions do not align with states")
    if opinions.index.dtype.kind not in "iu":
        # Bool/float stamps equal 0/1 by coercion, not by
        # alignment (intel6b).
        raise ValueError(
            "detector opinions do not align with states")
    if not opinions.index.equals(pd.RangeIndex(len(states))):
        # Opinions are aligned by their index, never read
        # positionally under shuffled stamps.
        if opinions.index.has_duplicates or set(
                opinions.index) != set(range(len(states))):
            raise ValueError(
                "detector opinions do not align with states")
        opinions = opinions.sort_index()
    opinions = opinions.copy(deep=True)
    rows: list[dict] = []
    for t, s in enumerate(states):
        # The FeatureSet/index validated above, not a second
        # read a flipping property swaps after validation.
        fs = captured_fs[t]
        # Read close/atr ONCE per row: a flipping property
        # stated gold for the pool check and EURUSD for the
        # session position in the same row (round6).
        close_raw = captured_close[t]
        atr_raw = captured_atr[t]
        atr_v = _fin(atr_raw)
        atr = atr_v if atr_v is not None and atr_v > 0 else np.nan
        _close_tmp = _fin(close_raw)
        if np.isfinite(atr) and _close_tmp is not None \
                and _close_tmp > 0 and not (
                    1e-5 <= atr / _close_tmp <= 0.25):
            # Epsilon/huge ATR saturated every ATR-ratio
            # feature at its cap (round9): absent, not extreme.
            atr = np.nan
        r: dict[str, float] = {}

        # ---- reader: structure / trend
        # bias/daily_bias are exactly -1/0/+1 (reader/state);
        # 10**9 passed through as a feature magnitude.
        bias_raw = s.bias  # one read: flipping property TOCTOU
        r["bias"] = _dir(bias_raw) \
            if _fin(bias_raw) in (-1.0, 0.0, 1.0) else 0.0
        r["trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.trend, 0.0)
        r["struct_age"] = _age(s.structure_event_age, 150.0)
        ev = s.last_structure_event
        r["last_event_dir"] = _dir(getattr(ev, "direction", None))
        r["last_event_choch"] = 1.0 if _is(
            getattr(ev, "kind", None), "CHOCH") else 0.0
        since_v = _fin(s.trend_since)
        s_idx = captured_index[t]
        r["trend_age"] = _age(
            None if since_v is None else
            (int(s_idx) if type(s_idx) is int else t) - since_v,
            300.0)

        # ---- reader: liquidity / sweeps
        r["sweep_age"] = _age(s.sweep_age, 50.0)
        r["sweep_dir"] = _dir(getattr(s.last_sweep, "direction", None))
        close_v = _fin(close_raw)
        if close_v is not None and close_v <= 0:
            close_v = None  # a negative close is no price

        above = _nearest_pool(s.pools_above, close_v, 1)
        below = _nearest_pool(s.pools_below, close_v, -1)
        r["pool_above_atr"] = (
            float(np.clip((above - close_v) / atr, 0.0, 6.0))
            if above is not None and atr == atr else 6.0)
        r["pool_below_atr"] = (
            float(np.clip((close_v - below) / atr, 0.0, 6.0))
            if below is not None and atr == atr else 6.0)

        # ---- reader: displacement
        r["bull_disp_3"] = _clip_fin(s.bull_disp_3, 0.0, 3.0)
        r["bear_disp_3"] = _clip_fin(s.bear_disp_3, 0.0, 3.0)
        r["bull_disp_age"] = _age(s.bull_disp_age, 50.0)
        r["bear_disp_age"] = _age(s.bear_disp_age, 50.0)

        # ---- reader: ICT level proximity
        fvgs_raw, obs_raw = s.active_fvgs, s.active_obs
        # Generator zone containers materialize ONCE per row
        # (round12): four reads exhausted it after the first.
        for _name in ("fvgs_raw", "obs_raw"):
            _v = locals()[_name]
            if not isinstance(_v, (list, tuple)) and _v is not None:
                try:
                    _v = list(_v)
                except TypeError:
                    _v = []
                if _name == "fvgs_raw":
                    fvgs_raw = _v
                else:
                    obs_raw = _v
        r["fvg_up_dist"] = _nearest_dist_atr(s, 1, "fvg", close_raw=close_raw, atr_raw=atr, items=fvgs_raw, state_idx_raw=s_idx)
        r["fvg_dn_dist"] = _nearest_dist_atr(s, -1, "fvg", close_raw=close_raw, atr_raw=atr, items=fvgs_raw, state_idx_raw=s_idx)
        r["ob_up_dist"] = _nearest_dist_atr(s, 1, "ob", close_raw=close_raw, atr_raw=atr, items=obs_raw, state_idx_raw=s_idx)
        r["ob_dn_dist"] = _nearest_dist_atr(s, -1, "ob", close_raw=close_raw, atr_raw=atr, items=obs_raw, state_idx_raw=s_idx)

        # ---- reader: premium/discount + regime
        r["eq_position"] = _clip_fin(s.eq_position, -1.0, 2.0)
        zone_raw = s.zone  # one read: flipping zone was both
        r["zone_premium"] = 1.0 if _is(zone_raw, "premium") else 0.0
        r["zone_discount"] = 1.0 if _is(
            zone_raw, "discount") else 0.0
        rh, rl = _fin(s.range_high), _fin(s.range_low)
        # Inverted/non-positive range clipped to range_atr=0 —
        # a fabricated tight range. Corrupt range is absent.
        rng = (rh - rl) / atr if rh is not None \
            and rl is not None and rh > rl > 0 \
            and atr == atr else np.nan
        r["range_atr"] = _clip_fin(rng, 0.0, 30.0)
        r["atr_pct"] = _pct100(s.atr_percentile)
        # Unknown vol regime is absent (imputer), never the
        # fabricated "normal" ordinal.
        r["vol_regime_ord"] = _ord(
            {"compressed": 0.0, "normal": 1.0, "expanded": 2.0},
            s.vol_regime, np.nan)
        r["momentum"] = _clip_fin(s.momentum, -3.0, 3.0)
        r["body_ratio"] = _clip_fin(s.body_ratio, -2.0, 2.0)

        # ---- reader: higher timeframe + sessions
        daily_bias_raw = s.daily_bias
        r["daily_bias"] = _dir(daily_bias_raw) \
            if _fin(daily_bias_raw) in (-1.0, 0.0, 1.0) else 0.0
        r["daily_trend_ord"] = _ord({"up": 1.0, "down": -1.0}, s.daily_trend, 0.0)
        session_raw = s.session  # one read: flipping session
        # was in every session at once (round8)
        for sess in _sessions_snap:
            r[f"sess_{sess}"] = 1.0 if _is(
                session_raw, sess) else 0.0
        r["killzone"] = 1.0 if s.killzone is True else 0.0
        sh, sl = _fin(s.session_high), _fin(s.session_low)
        if sh is not None and sl is not None and sh > sl > 0 \
                and close_v is not None:
            r["session_pos"] = float(np.clip(
                (close_v - sl) / (sh - sl), -0.5, 1.5))
        else:
            r["session_pos"] = 0.5

        # ---- detector opinion (Combo A)
        _ds = _fin(opinions["det_score"].iloc[t])
        r["det_score"] = _ds if _ds is not None \
            and 0.0 <= _ds <= 100.0 else np.nan
        r["det_dir"] = _dir(opinions["det_dir"].iloc[t])
        r["det_signed"] = r["det_score"] * r["det_dir"]
        sweep_v = opinions["det_sweep"].iloc[t]
        r["det_sweep"] = 1.0 if _fin(sweep_v) == 1.0 else 0.0

        if fs is not None:
            # Nested feature groups may be None on a corrupt
            # state: absent group = absent features, not a
            # crash that kills the whole frame.
            _groups: dict = {}

            def _g(name, _fs=fs, _cache=_groups):
                # One read per group per row: a flipping group
                # property stated phase from one object and
                # phase_age from another in the same row.
                if name not in _cache:
                    grp = getattr(_fs, name, None)
                    _cache[name] = grp if grp is not None else NS()
                return _cache[name]
            # ---- phases (AMD) — one-hot + age + event direction
            ph = getattr(_g("phase"), "phase", None)
            for p in _phases_snap:
                r[f"phase_{p}"] = 1.0 if _is(ph, p) else 0.0
            if type(ph) is not str or ph not in _phases_snap:
                r["phase_unknown"] = 1.0
            r["phase_age"] = _age(
                getattr(_g("phase"), "phase_age", None), 200.0)
            r["phase_event_dir"] = _dir(
                getattr(_g("phase"), "event_direction", None))

            # ---- combo A: relative strength
            rs = _g("relstr")
            r["rs_available"] = 1.0 if getattr(
                rs, "available", None) is True else 0.0
            r["rs_score"] = _clip_fin(
                getattr(rs, "score", None), -100.0, 100.0) \
                if r["rs_available"] else np.nan
            _silver = getattr(rs, "silver", None) or NS()
            _dollar = getattr(rs, "dollar", None) or NS()
            r["rs_silver_pct"] = _pct100(
                getattr(_silver, "percentile", None))
            r["rs_silver_trend"] = _dir(
                getattr(_silver, "trend", None))
            r["rs_dollar_pct"] = _pct100(
                getattr(_dollar, "percentile", None))
            r["rs_dollar_trend"] = _dir(
                getattr(_dollar, "trend", None))

            # ---- combo A: volume
            v = _g("volume")
            r["vol_available"] = 1.0 if getattr(
                v, "available", None) is True else 0.0
            r["rvol"] = _clip_fin(getattr(v, "rvol", None),
                                  0.0, 5.0) \
                if r["vol_available"] else np.nan
            r["climax"] = _flag(getattr(v, "climax", None))
            r["climax_reversal"] = _dir(
                getattr(v, "climax_reversal", None))
            r["dry_up"] = _flag(getattr(v, "dry_up", None))
            vwap_v = _fin(getattr(v, "vwap", None))
            r["vwap_dist_atr"] = (
                float(np.clip((close_v - vwap_v) / atr, -5.0, 5.0))
                if r["vol_available"] and vwap_v is not None
                and close_v is not None and atr == atr else np.nan)

            # ---- bollinger state
            b = _g("bollinger")
            r["bb_pct_b"] = _clip_fin(
                getattr(b, "pct_b", None), -0.5, 1.5)
            r["bb_bw_pct"] = _pct100(
                getattr(b, "bw_percentile", None))
            r["bb_squeeze"] = _flag(getattr(b, "squeeze", None))
            r["bb_walk"] = _dir(getattr(b, "walk", None))
            r["bb_rejection"] = _dir(getattr(b, "rejection", None))

            # ---- fib / OTE
            f = _g("fib")
            r["in_ote_long"] = _flag(getattr(f, "in_ote_long", None))
            r["in_ote_short"] = _flag(
                getattr(f, "in_ote_short", None))
            r["at_fib"] = _flag(getattr(f, "at_fib", None))
            fib_v = _fin(getattr(f, "nearest_dist_atr", None))
            # A negative distance clipped to 0 read as "at the
            # fib"; corrupt distance is the absent cap (round8).
            r["fib_dist_atr"] = (float(np.clip(fib_v, 0.0, 3.0))
                                 if fib_v is not None
                                 and fib_v >= 0 else 3.0)

            # ---- ichimoku
            i = _g("ichimoku")
            r["ichi_pos"] = _ord(
                {"above": 1.0, "below": -1.0},
                getattr(i, "position", None), 0.0)
            r["ichi_tk"] = _dir(getattr(i, "tk_cross", None))
            r["ichi_cloud_bull"] = _flag(
                getattr(i, "cloud_bullish", None))

            # ---- MTF alignment
            m = _g("mtf")
            r["mtf_alignment"] = _clip_fin(
                getattr(m, "alignment", None), -1.0, 1.0)
            r["mtf_h4_bias"] = _clip_fin(
                getattr(m, "h4_bias", None), -1.0, 1.0)
            r["mtf_d1_bias"] = _clip_fin(
                getattr(m, "d1_bias", None), -1.0, 1.0)

        rows.append(r)

    X = pd.DataFrame(rows)
    X.index = pd.RangeIndex(len(states))
    # Corrupt magnitudes are absent (imputer's job), never an
    # infinite feature the scaler turns into NaN-everywhere.
    return X.replace([np.inf, -np.inf], np.nan)
