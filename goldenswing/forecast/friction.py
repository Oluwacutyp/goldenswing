"""Friction-gate measurement: fired signals under real spread.

The governance friction gate (``governance.GATES``) asks: of the
signals the model fires, how many survive the live friction limit
(spread / stop > 0.10 refuses), and what is the surviving set's
hit rate? Answering it needs a real spread for every fired
signal's execution hour.

Tick files cover only the days someone harvested — measuring
inside that window alone silently drops fired signals for file
availability, not friction (measured 2026-12-12: 51 fired on the
holdout, 8 counted, 43 dropped; the gate read n=8 < 10 while the
spread itself, 0.24 flat, never refused anything). MT5 bar
exports carry a real per-bar spread for every hour, and bar
spread / 1000 (XAUUSDm points) equals the tick-median spread
exactly on every overlapping hour checked (65/65 Oct 2026 hours,
23/23 Dec 2026 hours). So coverage merges both real sources —
tick medians where present (the finer measurement), bar spreads
filling the rest — and every fired signal is accounted for:
covered, refused, or dropped for no coverage, never silent.

Thresholds live in ``governance.GATES`` and do not move here.
"""
from __future__ import annotations

import re as _re16
from pathlib import Path

import numpy as np
import pandas as pd

from ._guard import _numeric_array, label_array, prob_array, stored_list, stored_str
from ._guard import fin as _fin_g
from ._guard import unit as _unit_g


def _exact(value) -> bool:
    # Exact Decimal/Fraction are real stored numerics
    # (round7 dress); their subclasses are claims.
    from decimal import Decimal
    from fractions import Fraction
    return type(value) in (int, float, Decimal, Fraction) or (
        isinstance(value, (np.integer, np.floating))
        and type(value).__module__ == "numpy")


def fin(value):
    return _fin_g(value) if _exact(value) else None


def _unit(value):
    return _unit_g(value) if _exact(value) else None


def _unmasked(values):
    """Masked array -> NaN at masked cells (np.asarray drops
    the mask and reads hidden stored values, round6)."""
    if isinstance(values, np.ma.MaskedArray):
        return np.where(np.ma.getmaskarray(values), np.nan,
                        np.asarray(values.data, dtype=float)) \
            if values.dtype.kind in "fiu" else np.full(
                values.shape, np.nan)
    return values
from .governance import (
    GATES,
    _bare_secret15,
    _compact15,
    _forged15,
    _map_items15,
    _stored_seq15,
    _variants15,
)

#: XAUUSDm quotes 3 decimals; MT5 bar spread is in points.
POINT = 0.001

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
    "passrate", "pwdindex", "officialsession",
    "actualvolume", "verifiedrange", "genuinerange",
    "sessionid", "sessionopen", "sessionclose",
    "sessionstart", "sessionend", "sessiondate",
    "sessionindex", "sessioncount", "pinbar", "tokencount",
    "fencingtoken", "sweepindex", "plannedtargets",
    "redacted"})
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
        out = {_unquote(raw), _html.unescape(raw),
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

    seen = {text} | _variants15(text) \
        | _decode16(text)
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
    if _bare_secret15(text):
        return True
    if _compact13(text) == "redacted":
        return False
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
    if _forged15(text) or _secret13(text):
        return True
    if _compact15(text) in ("passrate", "pwdindex"):
        return False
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
        words = _re.findall(r"[a-z0-9]+", _fold13(cand))
        compact = "".join(words)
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
    if _forged15(key) or _compact15(key) in ("pass", "pwd"):
        return True
    for _variant in _variants15(key):
        if _compact15(_variant) in (
                "pass", "pwd", "password", "fail",
                "blocked", "live", "future"):
            return True
    _stated = _compact13(key)
    for _s in range(1, 26):
        _shifted = "".join(
            chr((ord(ch) - 97 + _s) % 26 + 97)
            if "a" <= ch <= "z" else ch for ch in _stated)
        if any(len(root) >= 6 and root in _shifted
               for root in _roots):
            return True
    return any(root in variant
               for cand in _candidates13(key)
               for variant in _variants13(_compact13(cand))
               for root in _roots)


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
    _items12 = _map_items15(node)
    if _items12 is not None:
        _seen = _seen if _seen is not None else set()
        if id(node) in _seen:
            return True
        _seen = _seen | {id(node)}
        for key, value in _items12:
            if type(key) is str and _norm12(key) in (
                    "meta", "detail", "execution", "note",
                    "context", "info", "extra", "extras",
                    "comment", "remark", "annotation"):
                def _false_leaf(v, _d=0):
                    if v is False:
                        return True
                    if _d > 6:
                        return True
                    if type(v) is dict:
                        return any(_false_leaf(x, _d + 1)
                                   for x in v.values())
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
    _seq12 = _stored_seq15(node)
    if _seq12 is not None:
        return any(_dissent12(v, _depth + 1, _seen)
                   for v in _seq12)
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



def _open_no_follow13(path):
    """Descriptor-pinned open (round13): every ancestor
    component opens O_NOFOLLOW from its parent descriptor,
    so an ancestor swapped for a symlink between check and
    load cannot redirect the read."""
    import os as _os
    parts = path.absolute().parts
    fd = _os.open(parts[0], _os.O_RDONLY
                  | getattr(_os, "O_DIRECTORY", 0))
    try:
        for part in parts[1:-1]:
            nxt = _os.open(
                part,
                _os.O_RDONLY | getattr(_os, "O_NOFOLLOW", 0)
                | getattr(_os, "O_DIRECTORY", 0)
                | getattr(_os, "O_NONBLOCK", 0),
                dir_fd=fd)
            _os.close(fd)
            fd = nxt
        leaf = _os.open(
            parts[-1],
            _os.O_RDONLY | getattr(_os, "O_NOFOLLOW", 0)
            | getattr(_os, "O_NONBLOCK", 0),
            dir_fd=fd)
        _os.close(fd)
        return leaf
    except BaseException:
        _os.close(fd)
        raise


@_pinned16
def load_bar_spreads(path: str | Path) -> pd.Series:
    """Per-hour spread in dollars from an MT5 H1 bar export.

    Bars are stamped at open time, so the bar at ``h`` covers the
    execution hour ``[h, h+1)`` — the same hour a tick median
    keyed by ``floor(tick_time)`` covers. Exact duplicate rows
    (the export repeats month-boundary bars) collapse to one.
    A median outside (0, 2) dollars after conversion means the
    units are not points; refuse rather than invent a spread.
    """
    from pathlib import Path as _Path

    # Round12: junk/huge/generator paths refuse as ValueError
    # (never a TypeError crash), plain-phrase secret paths
    # never echo, and a symlinked export is not followed.
    if type(path) is not str and not (
            isinstance(path, _Path)
            and type(path).__module__ == "pathlib"):
        raise ValueError("no bar spread file")
    _shown = "<redacted>" if _secret12(str(path)) else str(path)
    _p = _Path(path)
    import errno as _errno
    import os as _os
    import stat as _stat
    try:
        _fd = _open_no_follow13(_p)
    except OSError as _exc:
        if _exc.errno in (_errno.ELOOP, _errno.ENOTDIR):
            raise ValueError(
                "bar spread file is a link — refused") \
                from None
        raise ValueError(
            f"no bar spread file at {_shown}") from None
    try:
        _st = _os.fstat(_fd)
        if not _stat.S_ISREG(_st.st_mode) or _st.st_nlink > 1:
            raise ValueError(
                "bar spread file is a link — refused")
        with _os.fdopen(_os.dup(_fd), "rb") as _fh:
            _all = pd.read_csv(_fh)
    finally:
        _os.close(_fd)
    # Duplicate/respelled columns are two truths for one
    # field (round13): pandas mangles a second time/spread
    # to time.1/spread.1 and the first silently won.
    _seen_cols = set()
    for _col in _all.columns:
        _base = _compact13(
            _col.rsplit(".", 1)[0]
            if type(_col) is str and _col.rsplit(".", 1)[-1]
            .isdigit() else _col)
        if _base in _seen_cols:
            raise ValueError(
                "bar spread file carries duplicate columns")
        _seen_cols.add(_base)
    # Dissent in an extra CSV column beside time/spread was
    # dropped by usecols while coverage still minted.
    for _col in _all.columns:
        if _col in ("time", "spread"):
            continue
        if _claim_key12(_col) or _phrase_dissent12(
                _col if type(_col) is str else "") or any(
                type(v) is str and _phrase_dissent12(v)
                for v in _all[_col].tolist()):
            raise ValueError("bar spread file carries dissent")
    if not {"time", "spread"} <= set(_all.columns):
        raise ValueError(f"no bar spreads in {_shown}")
    bars = _all[["time", "spread"]].copy()
    # Parse every respelling to the same instant: a tz-aware
    # and a naive spelling of one hour are ONE bar, and
    # conflicting duplicates drop the hour (round6).
    bars["time"] = pd.to_datetime(
        bars["time"], errors="coerce", utc=True, format="mixed")
    bars = bars[bars["time"].notna()]
    # Future/ancient spread hours are forged coverage
    # (round7): a 2099 bar cannot cover a live signal.
    import datetime as _dt
    _now = pd.Timestamp(_dt.datetime.now(_dt.timezone.utc))
    bars = bars[(bars["time"] >= pd.Timestamp(
        "2000-01-01", tz="UTC"))
        & (bars["time"] <= _now + pd.Timedelta(days=1))]
    bars["spread"] = pd.to_numeric(bars["spread"], errors="coerce")
    # Sub-point spread is a corrupt quote, not free execution.
    bars = bars[np.isfinite(bars["spread"])
                & (bars["spread"] >= 1.0)]
    # Exact duplicates collapse; CONFLICTING duplicates (same
    # hour, two spreads) are ambiguous — drop the hour rather
    # than keep whichever row came first.
    nunique = bars.groupby("time")["spread"].nunique()
    bars = bars[bars["time"].isin(nunique[nunique == 1].index)]
    bars = bars.drop_duplicates(subset="time", keep="first")
    spreads = bars.set_index("time")["spread"].sort_index() * POINT
    if len(spreads) == 0:
        raise ValueError(f"no bar spreads in {_shown}")
    median = float(spreads.median())
    if not 0.0 < median < 2.0:
        raise ValueError(
            f"bar spread median {median} dollars in {_shown} is not "
            "plausible XAUUSD spread in points — refusing to "
            "guess the units")
    return spreads


@_pinned16
def merge_spread_coverage(tick_spreads: pd.Series,
                          bar_spreads: pd.Series) -> pd.Series:
    """One spread per hour: tick median where measured, else the
    bar spread. Both are real measurements of the same hour; the
    tick median is the finer one and wins overlaps."""
    return merge_spread_coverage_sourced(
        tick_spreads, bar_spreads)[0]


def merge_spread_coverage_sourced(tick_spreads: pd.Series,
                                  bar_spreads: pd.Series):
    """Merged spreads plus the source of every hour.

    The merge used to erase which measurement priced each
    hour: a verdict priced 100% tick-median and one priced
    100% bar (points x the hardcoded XAUUSDm point) were
    byte-identical. Sources ride beside values, same index,
    closed vocabulary tick_median / bar_spread."""
    def _clean(series):
        if type(series) is pd.Series and (
                _phrase_dissent12(
                    series.name if type(series.name) is str
                    else "")
                or _dissent12(getattr(series, "attrs", None))):
            # Dissent in the series name/attrs wrapper beside
            # the exact spreads is no coverage (round12);
            # a session_* name survives.
            return pd.Series(dtype=float)
        if type(series) is not pd.Series \
                or series.dtype.kind not in "fiu":
            # Bool/string spreads coerce under to_numeric
            # (True->1.0, "0.2"->0.2): not measurements.
            # Exact Series only (round7): a subclass index
            # flipping between clean and merge is a claim.
            return pd.Series(dtype=float)
        vals = series.astype(float)
        # Respelled hours are one hour (round7): a string-
        # indexed tick series beside a Timestamp-indexed
        # bar series stated two spreads for one hour and
        # the merge kept both.
        if not pd.api.types.is_numeric_dtype(vals.index.dtype):
            try:
                vals.index = pd.to_datetime(
                    vals.index, errors="coerce", utc=True,
                    format="mixed")
            except Exception:  # noqa: BLE001 — absent index
                return pd.Series(dtype=float)
        vals = vals[np.isfinite(vals) & (vals >= POINT)]
        vals = vals[~vals.index.isna()]
        # Conflicting duplicates are ambiguous, not last-wins.
        nunique = vals.groupby(level=0).nunique()
        vals = vals[vals.index.isin(nunique[nunique == 1].index)]
        return vals[~vals.index.duplicated(keep="first")]
    def _series_dissent(series):
        return type(series) is pd.Series and (
            _phrase_dissent12(
                series.name if type(series.name) is str
                else "")
            or _dissent12(getattr(series, "attrs", None)))
    if _series_dissent(tick_spreads) \
            or _series_dissent(bar_spreads):
        return (pd.Series(dtype=float),
                pd.Series(dtype=object))
    merged = _clean(bar_spreads)
    tick = _clean(tick_spreads)
    sources = pd.Series("bar_spread", index=merged.index,
                        dtype=object)
    if len(tick):
        merged.loc[tick.index] = tick
        sources.loc[tick.index] = "tick_median"
    merged = merged.sort_index()
    return merged, sources.reindex(merged.index)


@_pinned16
def measure_friction(times, p_up, p_dn, y_up, y_dn, atr,
                     spreads: pd.Series, *,
                     threshold: float,
                     spread_sources=None) -> dict:
    """Count fired signals through the friction limit.

    A signal fires when ``max(p_up, p_dn) >= threshold``; its
    direction is the larger probability; it hits when that
    direction's label is 1. ``times`` are decision instants
    (H1 close stamps), so the execution hour is ``[t, t+1)`` and
    ``spreads`` is keyed by that hour's start. Stop = 1.0x ATR,
    the label geometry. Returns the governance gate's inputs
    (``n_signals``, ``n_refused``, ``hit_rate``) plus the full
    accounting (``n_fired``, ``n_dropped_no_coverage``) so a
    coverage hole can never again masquerade as few signals.
    """
    # The friction limit is predeclared and pinned before
    # any label parsing callback can run (round10 TOCTOU):
    # a replaced/loosened GATES object cannot widen it.
    if globals().get("POINT") != 0.001:
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None,
                "spread_source":
                    "caller_supplied_price_spread_unverified",
                "n_tick_median": 0, "n_bar_spread": 0}
    _fin12, _unit12 = fin, _unit
    _prob12, _label12 = prob_array, label_array
    _numeric12, _point12 = _numeric_array, POINT
    _ratio = _fin12(getattr(GATES, "friction_max_ratio", None))
    max_ratio = _ratio if _ratio is not None \
        and 0.0 <= _ratio <= 0.10 else 0.10
    if type(spreads) is pd.Series and (
            _phrase_dissent12(
                spreads.name if type(spreads.name) is str
                else "")
            or _dissent12(getattr(spreads, "attrs", None))):
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None,
                "spread_source":
                    "caller_supplied_price_spread_unverified",
                "n_tick_median": 0, "n_bar_spread": 0}
    p_up = _prob12(_unmasked(p_up))
    p_dn = _prob12(_unmasked(p_dn))
    y_up = _label12(_unmasked(y_up))
    y_dn = _label12(_unmasked(y_dn))
    atr = _numeric12(_unmasked(atr))
    # Stored snapshot only (round7): a generator/set/dict of
    # times crashed on len()/indexing instead of stating no
    # signals, and a flipping iterable stated one set of
    # instants to the length check and another to the loop.
    snap = stored_list(times)
    if snap is not None:
        times = snap
    elif isinstance(times, np.ndarray) \
            and not isinstance(times, np.ma.MaskedArray):
        times = list(np.asarray(times, dtype=object))
    elif type(times).__module__.startswith("pandas") \
            and type(times).__name__ in (
                "Index", "DatetimeIndex", "RangeIndex",
                "Series"):
        times = list(times)
    else:
        times = None
    th = _unit12(threshold)
    if type(spreads) is not pd.Series:
        spreads = pd.Series(dtype=float)

    def _instant_ns(value):
        """One instant under every spelling (round9): a
        string hour, a Timestamp hour, and the same wall
        time naive vs aware are ONE hour.  Naive reads as
        UTC, matching the state seam."""
        try:
            plain = stored_str(value)
            stamp = pd.Timestamp(
                plain if plain is not None else value)
            if pd.isna(stamp):
                return None
            aware = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            return int(aware.tz_convert("UTC").value)
        except Exception:  # noqa: BLE001 — absent instant
            return None

    # Conflicting duplicate spread hours are ambiguous
    # coverage (round7), never first-wins tiny — including
    # respelled duplicates (round9), whose groupby also
    # crashed on naive+aware labels.  Identical duplicates
    # collapse to the one statement.
    spread_map: dict = {}
    for label, value in zip(spreads.index, spreads.tolist()):
        ns = _instant_ns(label)
        if ns is None:
            continue
        spread_f = _fin12(value)
        if ns in spread_map:
            if spread_map[ns] != spread_f:
                spread_map[ns] = None  # ambiguous hour
        else:
            spread_map[ns] = spread_f
    # Source per hour, same instant keying/conflict rule:
    # a conflicting duplicate source is ambiguous, counted
    # as neither tick nor bar.
    source_map: dict = {}
    if type(spread_sources) is pd.Series:
        for label, value in zip(spread_sources.index,
                                spread_sources.tolist()):
            ns = _instant_ns(label)
            if ns is None or value not in (
                    "tick_median", "bar_spread"):
                continue
            if ns in source_map and source_map[ns] != value:
                source_map[ns] = None
            else:
                source_map[ns] = value
    n = len(p_up)
    if th is None or times is None or not (
            len(p_dn) == len(y_up) == len(y_dn)
            == len(atr) == len(times) == n):
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None,
                "spread_source":
                    "caller_supplied_price_spread_unverified",
                "n_tick_median": 0, "n_bar_spread": 0}
    threshold = th
    # A tie states no dominant direction; >= picked UP and
    # graded a direction the probabilities never made.
    fired = np.maximum(p_up, p_dn) >= threshold
    direction_up = p_up > p_dn
    hit = np.where(direction_up, y_up == 1.0, y_dn == 1.0)
    n_signals = n_refused = n_dropped = hits = 0
    n_tick = n_bar = 0
    seen_times: set = set()
    for i in np.flatnonzero(fired):
        # One decision instant is one signal: duplicate rows
        # double-counted the gate denominator (round6), and
        # a respelled clock is the same instant (round9).
        tkey = _instant_ns(times[i])
        if tkey is None or tkey in seen_times:
            n_dropped += 1
            continue
        seen_times.add(tkey)
        if y_up[i] == 1.0 and y_dn[i] == 1.0:
            n_dropped += 1  # both races won: impossible label
            continue
        if p_up[i] == p_dn[i]:
            n_dropped += 1  # tie: no dominant direction stated
            continue
        # Bool/string spread is absent coverage, and a zero
        # spread is a corrupt quote, not free execution.
        spread_f = spread_map.get(tkey)
        if spread_f is None or spread_f < _point12 \
                or not np.isfinite(atr[i]) or atr[i] <= 0 \
                or not np.isfinite(
                    y_up[i] if direction_up[i] else y_dn[i]):
            n_dropped += 1
            continue
        n_signals += 1
        # Fired-set source mix, not coverage hours: tick
        # hours covering zero fired signals price nothing.
        if source_map.get(tkey) == "tick_median":
            n_tick += 1
        elif source_map.get(tkey) == "bar_spread":
            n_bar += 1
        if spread_f / atr[i] > max_ratio:
            n_refused += 1
            continue
        hits += int(hit[i])
    surviving = n_signals - n_refused
    if n_tick and n_bar:
        _source = ("mixed_tick_median_and_h1_bar_spread_"
                   "points_x_hardcoded_xauusdm_point")
    elif n_tick:
        _source = "tick_median_hourly_price_spread"
    elif n_bar:
        _source = ("h1_bar_spread_points_x_hardcoded_"
                   "xauusdm_point")
    elif n_signals:
        _source = "caller_supplied_price_spread_unverified"
    else:
        _source = ("h1_bar_spread_absent_refused_at_"
                   "friction_gate")
    return {
        "n_fired": int(fired.sum()),
        "n_signals": n_signals,
        "n_dropped_no_coverage": n_dropped,
        "n_refused": n_refused,
        "hit_rate": (hits / surviving) if surviving else None,
        "spread_source": _source,
        "n_tick_median": n_tick,
        "n_bar_spread": n_bar,
    }
