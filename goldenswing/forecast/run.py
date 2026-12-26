"""End-to-end forecaster run: data -> states -> features -> labels ->
purged walk-forward -> evaluation -> trading tests -> FORECAST.md.

The trading anchor is VALIDATION.md's Combo-A book (+25.62%, PF 1.22,
199 trades @ >=60): the gate test's full-window plain book must
reproduce it, or the comparison means nothing.
"""
from __future__ import annotations

import re as _re16
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..backtest.data import REPO_ROOT, load_gold_h1, load_peers
from ..features import FeatureEngine
from ..golden.detector import GoldenSwingDetector
from ..reader.reader import MarketReader
from . import evaluate, trading
from .features import build_feature_frame, combo_a_config, detector_opinions
from .labels import HORIZON, build_labels
from .walkforward import run_walk_forward

# Round12 plain-English / nested-wrapper dissent + plain-
# phrase secrets.  Honest names (session_*, pin_bar,
# token_count, fencing_token, sweep_index, planned_targets,
# <redacted>) survive; a second live/pass/blocked statement
# in an extra meta/execution/detail wrapper does not.
_CLAIM_ROOTS12 = (
    "live", "pass", "verdict", "shadow", "blocked", "failed",
    "failure", "refused", "refusal", "rejected", "veto",
    "abstain", "untrusted", "trusted", "weighed", "graduat",
    "approved", "cleared", "promot", "placement", "tradable",
    "tradeable", "donottrade", "donotplace", "donotweigh",
    "anticalibrated", "unblocked", "enabled",
    # Round14 synonym twins: a second permission/halt/
    # observe-only/credential statement beside exact facts.
    "allowed", "permitted", "authorized", "authorised",
    "eligible", "qualified", "greenlit", "greenlight",
    "allclear", "goahead", "deployable", "activated",
    "cantrade", "maytrade", "executable", "halted",
    "stopped", "disabled", "suspended", "paused",
    "barred", "forbidden", "prohibited", "disallowed",
    "denied", "banned", "killswitch", "standdown",
    "withheld", "suppressed", "offline", "dormant",
    "paperonly", "demoonly", "dryrun", "observeonly",
    "monitoronly", "advisoryonly", "realmoney",
    "credential", "bearer", "pincode", "keypair",
    "passkey")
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
    # Round14 confusables: dotless/IPA/Armenian/Greek/
    # eth/ae dress NFKC does not fold.
    "\u0131": "i", "\u017f": "s", "\u0251": "a",
    "\u025b": "e", "\u0259": "e", "\u0254": "o",
    "\u028b": "v", "\u0283": "s", "\u0292": "z",
    "\u014b": "n", "\u0263": "y", "\u0281": "r",
    "\u0565": "e", "\u0585": "o", "\u0578": "n",
    "\u0564": "d", "\u0561": "a", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u03b7": "n",
    "\u03c3": "s", "\u03c2": "s", "\u03c9": "w",
    "\u03bc": "u", "\u03b2": "b", "\u03b4": "d",
    "\u03bb": "l", "\u03c6": "o", "\u0451": "e",
    "\u044d": "e", "\u00e6": "a", "\u00f8": "o",
    "\u00f0": "d", "\u00fe": "p", "\u0111": "d",
    "\u0127": "h", "\u0142": "l", "\u0192": "f",
    "\u0199": "k", "\u0140": "l", "\u019e": "n",
    "\u01bf": "w", "\u028a": "u",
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


def _fold13(text, _conf=dict(_CONF13),  # noqa: B006
            _leet=dict(_LEET13)) -> str:  # noqa: B006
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
        out.append(_conf.get(ch, _leet.get(ch, ch)))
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
        # Round14 encodings: rot47, morse, binary/octal/
        # decimal codepoints and punycode labels decode to
        # the same statement.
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
        for _label in _re.findall(r"xn--[a-z0-9-]+", raw):
            try:
                out.add(_label.encode().decode("idna"))
            except (UnicodeError, ValueError):
                pass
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
        tokens = _re.findall(
            r"[A-Za-z0-9+/=_\-!#$%&()*;<=>?@^_`{|}~\x22\x27\\]+",
            raw)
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
            # Round14: base85/ascii85/base32hex tokens.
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
    for _ in range(3):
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
            if "a" <= ch <= "z" else ch for ch in _stated)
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
    # Round14 synonym phrases.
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
    "veto", "abstain", "untrusted",
    # Round14 synonym/credential singles (word-level:
    # footprint keeps its honest otp substring).
    "allowed", "permitted", "authorized",
    "authorised", "eligible", "qualified",
    "halted", "disabled", "denied", "forbidden",
    "prohibited", "disallowed", "banned",
    "suspended", "paused", "offline", "dormant",
    "withheld", "suppressed", "executable",
    "deployable", "greenlit", "credential",
    "credentials", "bearer", "jwt", "otp", "totp",
    "pincode", "keypair", "passkey"})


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
    # Round14: any Caesar shift of the stated compact form
    # is the same statement (long phrases / exact singles
    # only: a short-root shift of honest prose is noise).
    _stated = _compact13(text)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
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
            if "a" <= ch <= "z" else ch for ch in _stated)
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


def _claim_key12(key, _roots=_CLAIM_ROOTS12) -> bool:
    return _claim13(key, _roots)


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
                    _secret12(key) or _claim_key12(key)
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
    if type(node).__module__ == "numpy":
        # Round14: only exact numpy numerics are stored
        # bookkeeping; np.str_/bytes_/bool_/array dress is
        # a container statement beside exact facts.
        return type(node).__name__ not in (
            "int8", "int16", "int32", "int64", "uint8",
            "uint16", "uint32", "uint64", "float16",
            "float32", "float64", "longlong", "ulonglong",
            "half", "single", "double", "longdouble",
            "datetime64", "timedelta64")
    if type(node).__module__ in ("decimal", "datetime",
                                 "uuid", "pathlib"):
        return _secret12(str(node)) \
            if type(node).__module__ == "pathlib" else False
    return not (
        type(node).__name__ in ("Timestamp", "Timedelta")
        and type(node).__module__.startswith("pandas"))



@dataclass
class ForecastRun:
    bars: int
    start: str
    end: str
    oof_bars: int
    oof_start_bar: int
    base_rate_up: float
    base_rate_dn: float
    auc: pd.DataFrame
    quality_up: pd.DataFrame
    quality_dn: pd.DataFrame
    calib_up: pd.DataFrame
    calib_dn: pd.DataFrame
    gate: dict
    standalone: dict
    control: dict = field(default_factory=dict)
    importance: list = field(default_factory=list)


def run(df: pd.DataFrame | None = None,
        peers: dict | None = None) -> ForecastRun:
    if df is None:
        df = load_gold_h1()
    if peers is None:
        peers = load_peers()

    states = MarketReader().read(df)
    FeatureEngine().attach(df, states, peers)
    from ._guard import _numeric_array
    atr = _numeric_array([s.atr for s in states])

    opinions = detector_opinions(states)
    X = build_feature_frame(states, opinions)
    labels = build_labels(df, atr, horizon=HORIZON)
    labels.index = pd.RangeIndex(len(df))

    wf = run_walk_forward(X, labels, horizon=HORIZON)
    probs = wf.probs

    det_signed = (opinions["det_score"] * opinions["det_dir"])
    det_signed.index = pd.RangeIndex(len(df))
    auc = evaluate.auc_table(probs, labels, det_signed)
    quality_up = evaluate.alert_quality(probs, labels, "ens_up", "y_up")
    quality_dn = evaluate.alert_quality(probs, labels, "ens_dn", "y_dn")
    calib_up = evaluate.calibration(probs, labels, "ens_up", "y_up")
    calib_dn = evaluate.calibration(probs, labels, "ens_dn", "y_dn")

    # ---- trading tests -------------------------------------------------
    detector = GoldenSwingDetector(combo_a_config())
    signals = detector.scan(states)
    span_days = (df.index[-1] - df.index[0]).total_seconds() / 86400.0
    full_years = span_days / 365.25
    oof_span = (df.index[probs.index[-1]] - df.index[probs.index[0]]) \
        .total_seconds() / 86400.0
    oof_years = max(oof_span / 365.25, 1e-9)
    gate = trading.gate_test(df, signals, probs, full_years, oof_years)
    standalone = trading.standalone_test(df, probs, atr, oof_years)
    control = trading.permutation_control(df, probs, atr, oof_years)
    from ._guard import atomic_write
    atomic_write(REPO_ROOT / "data" / "forecast_oof_probs.csv",
                 lambda tmp: probs.to_csv(tmp))

    oof_labels = labels.loc[probs.index]
    return ForecastRun(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        oof_bars=len(probs), oof_start_bar=int(probs.index[0]),
        base_rate_up=float(oof_labels["y_up"].mean()),
        base_rate_dn=float(oof_labels["y_dn"].mean()),
        auc=auc, quality_up=quality_up, quality_dn=quality_dn,
        calib_up=calib_up, calib_dn=calib_dn,
        gate=gate, standalone=standalone, control=control)


def _num(value):
    if type(value) not in (int, float):
        return None
    if type(value) is int and value.bit_length() > 63:
        return None  # huge int crashed float conversion
    import math
    return float(value) if math.isfinite(value) else None


def _bounded(value, lo, hi):
    """A finite number inside its possible range or absent
    (round8): AUC 99, win_rate 9999%, PF 1e308 and a
    negative max drawdown rendered as measurements."""
    v = _num(value)
    return v if v is not None and lo <= v <= hi else None


@_pinned16
def _book_row(name: str, b: dict) -> str:
    # Exact stored numbers only (intel6c): a lying dict/float
    # or an injected name must not mint a book row.
    b = _stored_map15(b)
    if b is None:
        b = {}
    # Round12: dissent in an extra book wrapper suppresses
    # the row; honest planned_targets/session extras survive.
    if any(_dissent12({k: v}) for k, v in b.items()
           if k not in ("trades", "win_rate", "pf",
                        "return_pct", "max_dd_pct", "sharpe",
                        "avg_r", "avg_hold")):
        b = {}
    vals = {
        "trades": _bounded(b.get("trades"), 0, 10 ** 9),
        "win_rate": _bounded(b.get("win_rate"), 0, 100),
        "pf": _bounded(b.get("pf"), 0, 1e6),
        "return_pct": _bounded(
            b.get("return_pct"), -100, 1e6),
        "max_dd_pct": _bounded(b.get("max_dd_pct"), 0, 100),
        "sharpe": _bounded(b.get("sharpe"), -1e6, 1e6),
        "avg_r": _bounded(b.get("avg_r"), -1e6, 1e6)}
    label = name if type(name) is str and name.isprintable() \
        and len(name) <= 64 and not _secret12(name) \
        and not _phrase_dissent12(name) else "book"
    if any(v is None for v in vals.values()) or (
            vals["trades"] == 0 and any(
                vals[k] != 0 for k in (
                    "win_rate", "pf", "return_pct",
                    "max_dd_pct", "avg_r"))):
        # Zero trades with a dressed book is a contradiction
        # (round9), never a measurement.
        return f"| {label} | — | — | — | — | — | — | — |"
    return (f"| {label} | {int(vals['trades'])} | "
            f"{vals['win_rate']:.1f} | {vals['pf']:.2f} | "
            f"{vals['return_pct']:+.2f}% | "
            f"{vals['max_dd_pct']:.2f}% | {vals['sharpe']:.2f} | "
            f"{vals['avg_r']:+.3f} |")



def _count(value):
    return value if type(value) is int \
        and 0 <= value <= 10 ** 9 else None


def _stamp(value):
    """A sane stamp or a dash: arbitrary strings (tokens,
    markdown injection) never render as the data window."""
    if type(value) is not str or not 0 < len(value) <= 64:
        return "—"
    try:
        stamp = pd.Timestamp(value)
    except Exception:  # noqa: BLE001
        return "—"
    if pd.isna(stamp):
        return "—"
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    floor = pd.Timestamp("2000-01-01", tz="UTC")
    ceil = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)
    return value if floor <= stamp <= ceil else "—"


def _txt(value, allowed=()):
    """Closed-vocabulary label only: a printable token in
    the direction/model slot is not a measurement label."""
    return value if type(value) is str \
        and value in allowed else "—"


def _rows(frame):
    if type(frame) is not pd.DataFrame:
        return []
    # Round12: dissent in an extra frame column / attrs
    # wrapper suppresses the table; honest columns survive.
    if _dissent12(getattr(frame, "attrs", None)):
        return []
    _known = {"direction", "model", "auc", "n", "threshold",
              "alerts", "alert_rate_pct", "precision",
              "recall", "base_rate", "mean_pred", "empirical"}
    for col in frame.columns:
        if col in _known:
            continue
        if _claim_key12(col) or _phrase_dissent12(
                col if type(col) is str else ""):
            return []
        if any(_dissent12(v)
               for v in frame[col].tolist()):
            return []
    return [row for _i, row in frame.iterrows()]


@_pinned16
def build_report(r: ForecastRun) -> str:
    # Cross-field contradictions (round9): OOF rows cannot
    # exceed the bars they came from, base rates are
    # mutually exclusive, and a reversed window is no
    # window — dressed numbers render as absent.
    # Round12: snapshot gate/standalone/control before any
    # frame read, and dissent in an extra wrapper beside
    # them suppresses their books.  Honest extras survive.
    import copy as _copy
    def _snap(value):
        value = _deep15(value)
        try:
            return _copy.deepcopy(value) \
                if type(value) is dict else {}
        except Exception:  # noqa: BLE001
            return {}
    _gate_in = _snap(getattr(r, "gate", None))
    _standalone_in = _snap(getattr(r, "standalone", None))
    _control_in = _snap(getattr(r, "control", None))
    if any(_dissent12(getattr(r, attr, None))
           for attr in ("meta", "detail", "execution")):
        _gate_in = _standalone_in = _control_in = {}
    if any(_dissent12({k: v}) for k, v in _gate_in.items()
           if k not in ("full_book", "oof_signals",
                        "plain_oof_book", "plain_oof_shadow",
                        "gated")):
        _gate_in = {}
    if any(_dissent12({k: v})
           for k, v in _standalone_in.items()
           if _num(k) is None):
        _standalone_in = {}
    if any(_dissent12({k: v}) for k, v in _control_in.items()
           if k not in ("threshold", "seeds",
                        "book_return_mean", "book_return_min",
                        "book_return_max", "book_pf_mean",
                        "shadow_avg_r_mean")):
        _control_in = {}
    _bars = _count(r.bars)
    _oof = _count(r.oof_bars)
    _oof_start = _count(r.oof_start_bar)
    if _bars is None or _oof is None or _oof > _bars:
        _oof = None
    if _bars is None or _oof_start is None \
            or _oof_start > _bars:
        _oof_start = None
    _base_up = _bounded(r.base_rate_up, 0, 1)
    _base_dn = _bounded(r.base_rate_dn, 0, 1)
    if _base_up is not None and _base_dn is not None \
            and _base_up + _base_dn > 1.0 + 1e-9:
        _base_up = _base_dn = None
    _start = _stamp(r.start)
    _end = _stamp(r.end)
    if _start != "—" and _end != "—":
        try:
            if pd.Timestamp(_start) > pd.Timestamp(_end):
                _start = _end = "—"
        except Exception:  # noqa: BLE001
            _start = _end = "—"
    L: list[str] = []
    L += ["# GoldenSwing — Ensemble ML Forecaster (Phase 6)", "",
          "## What was asked", "",
          "The owner's core want: *an ML that can forecast a big move "
          "in 3 days and alert me.*  This phase builds that forecaster "
          "and grades it the house way — walk-forward, embargoed, and "
          "against the detector it would sit next to.", "",
          "## Definition", "",
          "At each H1 bar t: P(big move up) / P(big move down), where a "
          "big move = favourable excursion reaching **2x ATR(t)** "
          "within the next **72 bars** BEFORE adverse excursion "
          "reaches **1x ATR(t)** (same-bar double touch = adverse "
          "wins; labels mutually exclusive; bars without a full "
          "72-bar window are unlabelled, never zero-filled).", "",
          "## Method", "",
          f"- Data: GC=F H1, {_bars or 0:,} bars, "
          f"{_start} → {_end} "
          "(same window as Phases 1-5).",
          "- Features: reader state + Combo-A feature families + "
          "detector opinion per bar, all causal (pure functions of "
          "the bar's MarketState).",
          "- Models: HistGradientBoosting, logistic regression "
          "(median-imputed, scaled, class-weighted), ExtraTrees — "
          "trained separately per direction; ensemble = probability "
          "mean.",
          "- Walk-forward: expanding window, first test block after "
          "5,000 bars, retrain every 500 bars. PURGE: a training row "
          "is admitted only if its 72-bar label window ends before "
          "the test block opens. No shuffled splits anywhere.",
          f"- Out-of-fold coverage: {_oof or 0:,} "
          f"bars (from bar {_oof_start or 0}).  "
          "Base rates on OOF rows: big-up "
          f"{100 * (_base_up or 0):.1f}%, big-down "
          f"{100 * (_base_dn or 0):.1f}% (so "
          "always-predict-base-rate has AUC 0.500 by "
          "construction).", "",
          "## Discrimination (AUC, out-of-fold)", "",
          "| Direction | Model | AUC | n |",
          "|---|---|---|---|"]
    _auc_rows = _rows(r.auc)
    _auc_keys = [(row.get("direction"), row.get("model"))
                 for row in _auc_rows]
    for row in _auc_rows:
        auc_v = _bounded(row.get("auc"), 0, 1)
        n_v = _count(row.get("n"))
        # Duplicate (direction, model) claims contradict
        # each other (round9); neither renders.  Four
        # decimals: 0.999999 dressed as AUC 1.000.
        if auc_v is None or n_v is None or _auc_keys.count(
                (row.get("direction"),
                 row.get("model"))) != 1:
            continue
        L.append(
            f"| {_txt(row.get('direction'), ('up', 'dn'))} | "
            f"{_txt(row.get('model'), ('gbm', 'logreg', 'extratrees', 'ensemble',
             'detector_score'))} | "
            # Truncated (round10): AUC 0.99996 printed
            # 1.0000 dressed perfection in print only.
            f"{int(auc_v * 10000) / 10000:.4f} | "
                 f"{n_v} |")
    L += ["", "## Alert quality (ensemble, out-of-fold)", "",
          "### Big move UP", "",
          "| P threshold | Alerts | Alert rate | Precision | Recall | Base rate |",
          "|---|---|---|---|---|---|"]
    for q in _rows(r.quality_up):
        vals = [_bounded(q.get("threshold"), 0, 1),
                _bounded(q.get("alert_rate_pct"), 0, 100),
                _bounded(q.get("precision"), 0, 1),
                _bounded(q.get("recall"), 0, 1),
                _bounded(q.get("base_rate"), 0, 1)]
        alerts = _count(q.get("alerts"))
        if alerts is None or any(v is None for v in vals) \
                or (_oof is not None and alerts > _oof):
            continue
        L.append(f"| {vals[0]:.1f} | {alerts} | "
                 f"{vals[1]:.1f}% | {vals[2]:.3f} | "
                 f"{vals[3]:.3f} | {vals[4]:.3f} |")
    L += ["", "### Big move DOWN", "",
          "| P threshold | Alerts | Alert rate | Precision | Recall | Base rate |",
          "|---|---|---|---|---|---|"]
    for q in _rows(r.quality_dn):
        vals = [_bounded(q.get("threshold"), 0, 1),
                _bounded(q.get("alert_rate_pct"), 0, 100),
                _bounded(q.get("precision"), 0, 1),
                _bounded(q.get("recall"), 0, 1),
                _bounded(q.get("base_rate"), 0, 1)]
        alerts = _count(q.get("alerts"))
        if alerts is None or any(v is None for v in vals) \
                or (_oof is not None and alerts > _oof):
            continue
        L.append(f"| {vals[0]:.1f} | {alerts} | "
                 f"{vals[1]:.1f}% | {vals[2]:.3f} | "
                 f"{vals[3]:.3f} | {vals[4]:.3f} |")
    L += ["", "## Calibration (ensemble, by predicted-probability decile)", "",
          "### UP — mean predicted vs empirical rate", "",
          "| n | Mean predicted | Empirical |", "|---|---|---|"]
    for c in _rows(r.calib_up):
        n_v = _count(c.get("n"))
        mp = _bounded(c.get("mean_pred"), 0, 1)
        emp = _bounded(c.get("empirical"), 0, 1)
        if n_v is None or mp is None or emp is None \
                or (_oof is not None and n_v > _oof):
            continue
        L.append(f"| {n_v} | {mp:.3f} | {emp:.3f} |")
    L += ["", "### DOWN", "", "| n | Mean predicted | Empirical |",
          "|---|---|---|"]
    for c in _rows(r.calib_dn):
        n_v = _count(c.get("n"))
        mp = _bounded(c.get("mean_pred"), 0, 1)
        emp = _bounded(c.get("empirical"), 0, 1)
        if n_v is None or mp is None or emp is None \
                or (_oof is not None and n_v > _oof):
            continue
        L.append(f"| {n_v} | {mp:.3f} | {emp:.3f} |")

    g = _gate_in
    L += ["", "## Trading test 1 — forecaster as a GATE on the detector", "",
          "Full-window plain Combo-A book (reproduction anchor; "
          "VALIDATION.md says 199 trades, PF 1.22, +25.62%):", "",
          "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
          "|---|---|---|---|---|---|---|---|",
          _book_row("plain detector, full window", g.get("full_book")), "",
          f"Restricted to the {_count(g.get('oof_signals')) or 0} "
          "detector signals that "
          "fall in the out-of-fold region (the only fair arena for the "
          "gate):", "",
          "| Book | Trades | Win% | PF | Return | MaxDD | Sharpe | Avg R |",
          "|---|---|---|---|---|---|---|---|",
          _book_row("plain detector, OOF signals only",
                    g.get("plain_oof_book"))]
    gated = g.get("gated") if type(g.get("gated")) is dict else {}
    for th in sorted(k for k in gated
                     if _num(k) is not None and 0 < _num(k) <= 1):
        gt = gated[th] if type(gated[th]) is dict else {}
        if any(_dissent12({k: v}) for k, v in gt.items()
               if k not in ("kept", "dropped", "book",
                            "shadow", "dropped_shadow")):
            continue
        kept = _count(gt.get("kept")) or 0
        dropped = _count(gt.get("dropped")) or 0
        _signals = _count(g.get("oof_signals"))
        if _signals is not None \
                and kept + dropped > _signals:
            continue
        L.append(_book_row(
            f"gated @ P >= {_num(th):.1f} (kept {kept}, "
            f"dropped {dropped})", gt.get("book")))
        shadow = gt.get("shadow") \
            if type(gt.get("shadow")) is dict else {}
        dshadow = gt.get("dropped_shadow") \
            if type(gt.get("dropped_shadow")) is dict else {}
        s_r = _bounded(shadow.get("avg_r"), -1e6, 1e6)
        d_r = _bounded(dshadow.get("avg_r"), -1e6, 1e6)
        if s_r is None or d_r is None:
            continue
        L.append(
            f"Shadow grades @ {_num(th):.1f}: kept signals "
            f"avg R {s_r:+.3f} (n={_count(shadow.get('n')) or 0}) "
            f"vs dropped signals avg R {d_r:+.3f} "
            f"(n={_count(dshadow.get('n')) or 0}) — the gate "
            "ranks signals if kept > dropped.")
    L += ["", "## Trading test 2 — standalone alerts (no detector)", "",
          "Every ensemble alert (24-bar cooldown) traded directly on "
          "the label's geometry (stop 1x ATR, target 2x ATR) through "
          "the Phase-2 v2 exit machinery:", "",
          "| Threshold | Alerts | Simulated | Shadow avg R | Book trades | Book return | Book PF |",
          "|---|---|---|---|---|---|---|"]
    standalone = _standalone_in
    for th in sorted(k for k in standalone
                     if _num(k) is not None and 0 < _num(k) <= 1):
        st = standalone[th] \
            if type(standalone[th]) is dict else {}
        if any(_dissent12({k: v}) for k, v in st.items()
               if k not in ("alerts", "simulated", "shadow",
                            "book")):
            continue
        shadow = st.get("shadow") \
            if type(st.get("shadow")) is dict else {}
        book = st.get("book") \
            if type(st.get("book")) is dict else {}
        vals = [_bounded(shadow.get("avg_r"), -1e6, 1e6),
                _bounded(book.get("return_pct"), -100, 1e6),
                _bounded(book.get("pf"), 0, 1e6)]
        if any(v is None for v in vals):
            continue
        L.append(
            f"| {_num(th):.1f} | {_count(st.get('alerts')) or 0} | "
            f"{_count(st.get('simulated')) or 0} | "
            f"{vals[0]:+.3f} (n={_count(shadow.get('n')) or 0}) | "
            f"{_count(book.get('trades')) or 0} | "
            f"{vals[1]:+.2f}% | {vals[2]:.2f} |")
    c = _control_in
    c_vals = {
        "threshold": _bounded(c.get("threshold"), 0, 1),
        "book_return_mean": _bounded(
            c.get("book_return_mean"), -100, 1e6),
        "book_return_min": _bounded(
            c.get("book_return_min"), -100, 1e6),
        "book_return_max": _bounded(
            c.get("book_return_max"), -100, 1e6),
        "book_pf_mean": _bounded(c.get("book_pf_mean"), 0, 1e6),
        "shadow_avg_r_mean": _bounded(
            c.get("shadow_avg_r_mean"), -1e6, 1e6)}
    if c and all(v is not None for v in c_vals.values()) \
            and _count(c.get("seeds")) is not None:
        L += ["", "## Trading test 3 — permutation control (the null)",
              "",
              "The standalone book trades the label's own barrier "
              "geometry, so a control is mandatory: the (P_up, P_dn) "
              "pairs are permuted across out-of-fold bars (same score "
              "distribution, timing destroyed) and the standalone "
              f"book @ {c_vals['threshold']:.1f} is re-run over "
              f"{_count(c.get('seeds'))} seeds.", "",
              "- Shuffled-alert book return: mean "
              f"{c_vals['book_return_mean']:+.2f}% (range "
              f"{c_vals['book_return_min']:+.2f}% … "
              f"{c_vals['book_return_max']:+.2f}%), mean PF "
              f"{c_vals['book_pf_mean']:.2f}, shadow avg R "
              f"{c_vals['shadow_avg_r_mean']:+.3f}.",
              f"- Real-alert book @ {c_vals['threshold']:.1f} "
              "(from test 2) — see the standalone table above.",
              "- Real minus shuffled is the part of the standalone "
              "result attributable to WHEN the model fires, as opposed "
              "to the geometry it fires into.  The verdict below "
              "reads them together."]
    return "\n".join(L) + "\n"


@_pinned16
def main() -> None:
    # CLI argv degenerate (round12): unknown flags (an
    # --allow-live / secret phrase) were silently ignored
    # while the report ran and wrote.  No arguments are
    # defined; any argument refuses, naming none of it.
    import sys
    if len(sys.argv) > 1:
        raise SystemExit("usage: forecast run (no arguments)")
    r = run()
    report = build_report(r)
    out = REPO_ROOT / "FORECAST.md"
    from ._guard import atomic_write_text
    atomic_write_text(out, report)
    print(report)
    print(f"[written to {out}]")


if __name__ == "__main__":
    main()
