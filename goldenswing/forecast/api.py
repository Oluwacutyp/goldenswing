"""Multi-horizon forecaster API (Phase 6.5).

The deployment-side counterpart of horizons.py: given a trained
multi-horizon bundle (``scripts/train_forecast.py``) and market
states, score every bar at every horizon the bundle carries and
express each score as a RANK — the percentile of that bar's ensemble
score within the scored history, per horizon per direction.  Ranks,
not probabilities: Phase 6 established the raw outputs are
uncalibrated ranking scores, and the rank is the honest way to cite
them ("big-move rank high @1d and @3d").

Bundle formats accepted:

- Phase-6.5 bundle: ``{"features": [...], "horizons": {horizon:
  {"models": {"up": {...}, "dn": {...}}, ...}}, "models": <72-bar
  legacy entry>, ...}``
- Phase-6 legacy bundle: only the top-level ``"models"`` /
  ``"features"`` — treated as the single 72-bar horizon, so old
  artefacts keep working unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ..backtest.data import REPO_ROOT
from ._guard import (
    _numeric_array,
    bare_secret15,
    class_labels,
    decoded_forms14,
    decoded_forms15,
    decoded_forms16,
    descriptor_claim,
    forged_dissent15,
    forged_key15,
    mapping_layers15,
    prob_array,
    proba_ok,
    rank100,
    restore_modules,
    secret_statement16,
    snapshot_modules,
    stored_mapping15,
)
from ._guard import fin as _fin
from .labels import HORIZONS, spec_for

DEFAULT_BUNDLE = REPO_ROOT / "data" / "forecast_models.joblib"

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
    "passkey",
    # Round14 slice-A synonym twins.
    "quarantin", "disqualif", "ineligib", "grounded",
    "frozen", "revoked", "barred", "unsafe", "unfit",
    "probation", "inactive", "retired", "deprecat",
    "cancelled", "canceled", "aborted", "killed",
    "embargo", "southbound", "northbound")
_HONEST12 = frozenset({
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
    "sshkey", "keystore", "jwt",
    "seedwords", "recoverywords", "backupphrase",
    "walletseed", "authcode", "onetimecode",
    "verificationcode", "logincode", "apitoken",
    "signingkey", "encryptionkey", "masterkey",
    "connectionstring")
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
    text = "".join(
        chr(ord(c) - 0x1F1E6 + 97)
        if "\U0001f1e6" <= c <= "\U0001f1ff" else c
        for c in text)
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


from functools import lru_cache as _lru_cache16


@_lru_cache16(maxsize=8192)
def _candidates13_cached(text):
    return frozenset(_candidates13_uncached(text))


def _candidates13(text):
    if type(text) is str and len(text) <= 512:
        return set(_candidates13_cached(text))
    return _candidates13_uncached(text)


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

    seen = {text} | set(decoded_forms14(text)) \
        | set(decoded_forms15(text)) \
        | set(decoded_forms16(text))
    frontier = set(seen)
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


def _secret13(text, _roots=_SECRET13) -> bool:
    if type(text) is not str or not text:
        return False
    if bare_secret15(text) or secret_statement16(text):
        return True
    import re as _re15
    text = _re15.sub(
        r"(?i)\b(?:pass_rate|pwd_index|pass_count|pwd_count)"
        r"(?:\s*[=:]\s*\d+(?:\.\d+)?%?)?(?!\s*[=:])\b",
        " ", text)
    if not text.strip():
        return False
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
    "executiondenied", "credentialis",
    "researchonly", "backtestonly", "simulationonly",
    "sandboxonly", "zeroweight", "holdfire", "gateclosed",
    "donotdeploy", "stayshadow", "notqualified",
    "unqualified", "redlight", "nogo", "headingsouth",
    "headingnorth", "redcandle", "greencandle", "dumpit",
    "pumpit", "goshort", "golong", "bearishbias",
    "bullishbias")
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
    "pincode", "keypair", "passkey",
    "quarantined", "disqualified", "ineligible",
    "grounded", "parked", "frozen", "revoked", "barred",
    "unsafe", "unfit", "probation", "inactive",
    "retired", "deprecated", "invalid", "void",
    "cancelled", "canceled", "aborted", "killed",
    "embargo", "southbound", "northbound", "tanking",
    "down", "connected", "healthy", "filled", "confirmed",
    "soaring", "nosedive", "moonshot", "selloff",
    "selling", "buying", "downward", "downwards",
    "upward", "upwards", "lower", "higher"})


def _phrase13(text, _phrases=_PHRASE13,
              _single=_SINGLE13) -> bool:
    if type(text) is not str or not text:
        return False
    if _secret13(text):
        return True
    import re as _re
    text = _re.sub(
        r"(?i)\b(?:pass_rate|pwd_index|pass_count|pwd_count)"
        r"(?:\s*[=:]\s*\d+(?:\.\d+)?%?)?(?!\s*[=:])\b",
        " ", text)
    if not text.strip():
        return False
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
    if _honest13(_compact13(key)):
        return False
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


_AUTH16_API = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "officially",
    "authorised", "authorized", "guaranteed", "cleared",
    "accredited", "confirmed", "vetted", "assured",
    "permitted", "licensed", "registered", "bonafide",
    "supreme", "absolute", "certified")
_HONEST_SUFFIX16_API = (
    "volume", "range", "count", "index", "session",
    "telemetry", "rate", "high", "low", "open", "close")


def _honest_auth16(key) -> bool:
    """Authority beside a non-stem (approved_volume,
    official_volume) is honest bookkeeping (round16)."""
    if type(key) is not str:
        return False
    compact = _compact13(key)
    return any(compact == pre + suf
               for pre in _AUTH16_API
               for suf in _HONEST_SUFFIX16_API)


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
    _layers15 = mapping_layers15(node)
    if _layers15 is not None and type(node) is not dict:
        return any(_dissent12(dict(layer), _depth + 1, _seen)
                   for layer in _layers15)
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
                    _lay = mapping_layers15(v)
                    if _lay is not None:
                        return any(_false_leaf(x, _d + 1)
                                   for layer in _lay
                                   for x in layer.values())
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
            if type(key) is str and forged_dissent15(key, value):
                return True
            if type(key) is str and forged_key15(key) and \
                    type(value) in (bool, int, float, str):
                # Agreeing forged twin mints nothing and
                # does not void the honest bundle.
                if _dissent12(value, _depth + 1, _seen) and \
                        type(value) is str and \
                        _compact13(value) not in (
                            "true", "1", "yes", "up", "long",
                            "live", "demo", "ok", "healthy",
                            "connected", "filled", "confirmed",
                            "take", "approved", "passed"):
                    return True
                continue
            if (type(key) is str and not _honest_auth16(key)
                    and (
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
                                 "uuid", "pathlib", "fractions"):
        return _secret12(str(node)) \
            if type(node).__module__ == "pathlib" else False
    return not (
        type(node).__name__ in ("Timestamp", "Timedelta")
        and type(node).__module__.startswith("pandas"))


def _exact_int(value) -> bool:
    return type(value) is int or (
        isinstance(value, np.integer)
        and type(value).__module__ == "numpy")


def _exact_fin(value):
    """Exact-scalar finite float (lying subclasses absent)."""
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin(value)


def rank_series(values: np.ndarray) -> np.ndarray:
    """Percentile rank (0-100) of each value within the finite
    values of the series itself — the same definition the live
    runner uses for its single-horizon note (share of history at or
    below the value).  NaN in, NaN out."""
    # Bool/string elements are not measurements: dtype=float
    # coerced True->1.0 and "0.9"->0.9 into fabricated ranks.
    # Lying float/int subclass elements are absent, never
    # their __float__ claim (intel6b).
    if isinstance(values, np.ma.MaskedArray):
        # Masked values are absent; np.asarray would read the
        # hidden stored values as measurements (round6).
        values = np.where(np.ma.getmaskarray(values), np.nan,
                          np.asarray(values.data, dtype=float)) \
            if values.dtype.kind in "fiu" else np.full(
                values.shape, np.nan)
    raw = np.asarray(values, dtype=object) \
        if not (isinstance(values, np.ndarray)
                and values.dtype.kind in "fiu") else None
    if raw is not None and raw.ndim > 0:
        values = np.array(
            [_exact_fin(v) if _exact_fin(v) is not None
             else np.nan for v in raw.ravel()],
            dtype=float).reshape(raw.shape)
    values = _numeric_array(values)
    if values.ndim != 1:
        return np.full(values.shape, np.nan)
    finite = np.sort(values[np.isfinite(values)])
    out = np.full(len(values), np.nan)
    if len(finite) < 2:
        return out
    if finite[-1] - finite[0] <= 1e-7:
        # No spread: share-<= called every identical bar rank
        # 100 (top 1%). A constant series is the middle (round8);
        # an epsilon spread (1e-12 between scores) is the same
        # dressing at float resolution, not a top decile (round9).
        out[np.isfinite(values)] = 50.0
        return out
    idx = np.searchsorted(finite, values[np.isfinite(values)],
                          side="right")
    out[np.isfinite(values)] = idx / len(finite) * 100.0
    return out


@dataclass
class HorizonScores:
    """Per-bar ensemble scores + ranks for one horizon."""
    horizon: int
    tag: str
    prob_up: np.ndarray
    prob_dn: np.ndarray
    rank_up: np.ndarray
    rank_dn: np.ndarray

    def __post_init__(self):
        # Copy arrays in: mutating the caller's arrays after
        # construction must not rewrite the scored table.
        if not _exact_int(self.horizon) \
                or not 0 < int(self.horizon) <= 10 ** 9:
            # A huge-int horizon crashed int->str conversion
            # instead of refusing cleanly (round12).
            raise ValueError("HorizonScores horizon not exact int")
        if type(self.tag) is not str or _secret12(self.tag) \
                or _phrase_dissent12(self.tag):
            self.tag = "—"
        lengths = set()
        for name in ("prob_up", "prob_dn", "rank_up", "rank_dn"):
            v = getattr(self, name)
            if isinstance(v, np.ma.MaskedArray):
                v = np.where(np.ma.getmaskarray(v), np.nan,
                             np.asarray(v.data, dtype=float)) \
                    if v.dtype.kind in "fiu" else np.full(
                        v.shape, np.nan)
            raw = np.asarray(v)
            if raw.dtype == np.longdouble and np.isfinite(
                    raw).any():
                # Longdouble hair past the bound rounds back
                # inside it in float64 (round11).
                _b = 1.0 if name.startswith("prob") else 100.0
                _f = raw[np.isfinite(raw)]
                if (_f < 0).any() or (_f > _b).any():
                    raise ValueError(
                        "HorizonScores series out of range")
            if raw.dtype.kind not in "fiu":
                # Bool/string/lying-object cells are absent,
                # never coerced through __float__ claims.
                raw = np.full(raw.shape, np.nan)
            arr = np.array(raw, dtype=float, copy=True)
            if arr.ndim != 1:
                raise ValueError(
                    "HorizonScores series must be 1-D")
            lengths.add(len(arr))
            bound = 1.0 if name.startswith("prob") else 100.0
            if np.isfinite(arr).any() and (
                    (arr[np.isfinite(arr)] < 0.0).any()
                    or (arr[np.isfinite(arr)] > bound).any()):
                # A prob of 999 / rank of 9999 is not a scored
                # table, however it is cited downstream (round8).
                raise ValueError(
                    "HorizonScores series out of range")
            setattr(self, name, arr)
        if len(lengths) != 1:
            # A rank series longer than the prob series cited
            # bars the scorer never scored (round7).
            raise ValueError(
                "HorizonScores series lengths disagree")
        # Rank ordering must not reverse prob ordering: a
        # lower prob cited top-1% while a higher prob cited
        # bottom is incoherent (round10). Constant probs with
        # reference-distribution ranks (fixture-blessed) and
        # single bars state no ordering and pass.
        for _p, _r in (("prob_up", "rank_up"),
                       ("prob_dn", "rank_dn")):
            _pv, _rv = getattr(self, _p), getattr(self, _r)
            _ok = np.isfinite(_pv) & np.isfinite(_rv)
            if _ok.sum() >= 2:
                _order = np.argsort(_pv[_ok], kind="stable")
                _ps, _rs = _pv[_ok][_order], _rv[_ok][_order]
                _jump = np.diff(_ps) > 1e-9
                if (_jump & (np.diff(_rs) < -1e-9)).any():
                    raise ValueError(
                        "HorizonScores rank reverses prob order")

    def rank(self, direction: int, t: int) -> float:
        if not _exact_int(direction) \
                or int(direction) not in (1, -1):
            return float("nan")
        if not _exact_int(t):
            return float("nan")
        direction, t = int(direction), int(t)
        series = self.rank_up if direction == 1 else self.rank_dn
        if not 0 <= t < len(series):
            return float("nan")
        v = rank100(_exact_fin(series[t]))
        return v if v is not None else float("nan")


@dataclass
class ForecastTable:
    """All horizons' scores for a scored history, bar-aligned."""
    scores: dict[int, HorizonScores]

    def __post_init__(self):
        # Snapshot the mapping's STORED items and each
        # horizon's arrays. An entry whose scores belong to a
        # different horizon than its key (72-bar scores cited
        # as @1d) is dropped, never relabelled (round7).
        _layers = mapping_layers15(self.scores)
        snap = stored_mapping15(self.scores)
        # Round12: dissent in a non-horizon wrapper beside
        # the scores voids the table; honest extras survive.
        # A malformed horizon entry (lying/non-horizon
        # int-like key carrying HorizonScores, intel6b) is
        # not a wrapper: it is dropped below, never cited,
        # and must not void the honest horizons beside it.
        if snap and any(
                _dissent12({k: v})
                for layer in (_layers or [snap])
                for k, v in layer.items()
                if not (type(k) is int and k in HORIZONS)
                and not (isinstance(k, (int, np.integer))
                         and isinstance(v, HorizonScores))):
            snap = {}
        self.scores = {}
        for h, hs in (snap or {}).items():
            if not (isinstance(hs, HorizonScores)
                    and _exact_int(h) and _exact_int(hs.horizon)
                    and int(h) == int(hs.horizon)):
                continue
            try:
                self.scores[h] = HorizonScores(
                    horizon=hs.horizon, tag=hs.tag,
                    prob_up=hs.prob_up, prob_dn=hs.prob_dn,
                    rank_up=hs.rank_up, rank_dn=hs.rank_dn)
            except ValueError:
                continue  # mutated into incoherence: absent

    @property
    def horizons(self) -> tuple[int, ...]:
        # Only exact registered horizon keys vote: a lying
        # int key (999 claiming 1) minted a horizon (intel6b).
        return tuple(sorted(
            int(h) for h in self.scores
            if _exact_int(h) and int(h) in HORIZONS))

    def ranks_at(self, direction: int, t: int) -> list[tuple[int, float]]:
        """(horizon, rank) pairs at bar ``t``, best rank first."""
        pairs = [(h, self.scores[h].rank(direction, t))
                 for h in self.horizons
                 if isinstance(self.scores[h], HorizonScores)]
        pairs = [(h, r) for h, r in pairs if np.isfinite(r)]
        return sorted(pairs, key=lambda p: -p[1])

    def line(self, direction: int, t: int,
             top_pct: float = 10.0) -> str | None:
        """The alert citation: horizons whose rank for ``direction``
        at bar ``t`` sits in the top ``top_pct`` of their history,
        e.g. ``big-move rank high @1d (top 8%), @3d (top 4%)``.
        None when no horizon qualifies — silence over decoration."""
        top = _exact_fin(top_pct)
        if top is None or not 0.0 < top <= 100.0:
            return None
        hits = [(h, r) for h, r in self.ranks_at(direction, t)
                if r >= 100.0 - top]
        if not hits:
            return None
        hits.sort()                      # cite short -> long horizon
        def _tag(h):
            # The registered spec's tag, never a stored label
            # a forged table supplied ("banana" cited @banana).
            return spec_for(h).tag
        parts = [f"@{_tag(h)} "
                 f"(top {max(1.0, 100.0 - r):.0f}%)" for h, r in hits]
        return "Forecaster: big-move rank high " + ", ".join(parts)


class MultiHorizonScorer:
    """Scores states with a saved bundle at every horizon it
    carries.  Construction takes the bundle dict directly (tests
    inject fake models); :meth:`try_load` mirrors
    ``ForecasterScorer.try_load`` — every failure returns
    (None, reason), never an exception."""

    def __init__(self, bundle: dict, states):
        # Snapshot helpers before any model callback
        # (round12): predict_proba rebinding rank_series /
        # HorizonScores / ForecastTable forged the table.
        _rank_series12 = rank_series
        _scores12, _table12 = HorizonScores, ForecastTable
        _spec12 = spec_for
        _prob_array14, _proba_ok14 = prob_array, proba_ok
        _class_labels14 = class_labels
        # Round14 TOCTOU: a predict callback rebinding the
        # module vocab/helpers must not disarm the recheck
        # after scoring; snapshot whole, restore before it.
        _snap14 = snapshot_modules(
            [__name__, "goldenswing.forecast._guard",
             "goldenswing.forecast.labels",
             "goldenswing.forecast.outlook",
             "goldenswing.forecast.horizons",
             "goldenswing.forecast.governance"])
        from .features import build_feature_frame
        X = build_feature_frame(states)
        _bundle_raw15 = bundle
        if type(bundle) is not dict:
            _snap_bundle15 = stored_mapping15(bundle)
            if _snap_bundle15 is not None:
                bundle = _snap_bundle15
        if type(bundle) is not dict \
                or type(bundle.get("features")) is not list \
                or not bundle["features"] \
                or not all(type(c) is str and c
                           for c in bundle["features"]) \
                or len(set(bundle["features"])) \
                != len(bundle["features"]):
            raise ValueError("bundle has no clean feature list")
        if any(type(k) is not str for k in bundle):
            raise ValueError("bundle keys malformed")
        # Round12: dissent in an extra bundle wrapper beside
        # the exact features/models refuses the bundle;
        # honest producer/honest-name extras survive.
        _bundle_known = {
            "features", "horizons", "models", "version",
            "feature_set", "symbol", "trained_at",
            "trained_through", "train_bars", "train_rows",
            "validation", "ref_quantiles", "labelled_bars",
            "skipped_horizons"}
        def _producer_extra(k, v):
            # The producer's own definition sentence / Platt
            # calibrator slots are not extra statements:
            # round13 encoded-dissent decoding read the
            # definition's atbash gibberish as a short secret
            # root ("cvv" inside nonsense), and a calibrator
            # object is a foreign object to the dissent walk,
            # so every honestly trained bundle was refused.
            # Only the exact producer shapes are exempt; a
            # forged definition / calibrator key still faces
            # the dissent check.
            import re as _re

            if k == "definition":
                return type(v) is str and _re.fullmatch(
                    r"big move = favourable excursion >= "
                    r"\d+(?:\.\d+)?x ATR before adverse >= "
                    r"\d+(?:\.\d+)?x ATR within \d+ H1 bars",
                    v) is not None
            if k == "calibrators":
                return type(v) is dict and set(v) <= {
                    "up", "dn"}
            return False
        def _bundle_dissent():
            _raw_layers = mapping_layers15(_bundle_raw15)
            if _raw_layers is not None and any(
                    _dissent12({k: v})
                    for layer in _raw_layers
                    for k, v in layer.items()
                    if k not in _bundle_known
                    and not _producer_extra(k, v)):
                return True
            if any(_dissent12({k: v})
                   for k, v in bundle.items()
                   if k not in _bundle_known
                   and not _producer_extra(k, v)):
                return True
            _entries = []
            _hor15 = stored_mapping15(bundle.get("horizons"))
            if _hor15 is not None:
                _entries = list(_hor15.values())
            if "models" in bundle:
                _entries.append({"models": bundle["models"]})
            for _entry in _entries:
                _entry = stored_mapping15(_entry)
                if _entry is None:
                    continue
                if any(_dissent12({k: v})
                       for k, v in _entry.items()
                       if k not in ("models", "base_rates",
                                    "labelled_bars")
                       and not _producer_extra(k, v)):
                    return True
                _models = stored_mapping15(_entry.get("models"))
                if _models is not None:
                    if any(_dissent12({k: v})
                           for k, v in _models.items()
                           if k not in ("up", "dn")):
                        return True
                    for _side in _models.values():
                        _side = stored_mapping15(_side)
                        if _side is not None and any(
                                _claim_key12(k)
                                or _dissent12(v)
                                for k, v in _side.items()
                                if type(v) is dict):
                            return True
            return False
        if _bundle_dissent() or any(
                _secret12(c) for c in bundle["features"]):
            raise ValueError("bundle carries dissent")
        cols = list(bundle["features"])
        for c in cols:
            if c not in X.columns or X[c].dtype.kind not in "fiu":
                X[c] = np.nan
        Xv = X[cols].to_numpy(dtype=float)

        entries: dict[int, dict] = {}
        if "horizons" in bundle \
                and type(bundle.get("horizons")) is not dict:
            raise ValueError("bundle horizons malformed")
        if type(bundle.get("horizons")) is dict:
            for key, entry in bundle["horizons"].items():
                # Exact int, or the exact ASCII digit string a
                # JSON bundle carries. Unicode digits / leading
                # zeros / lying subclasses respelled a horizon
                # into existence (intel6b).
                if _exact_int(key) or (
                        type(key) is str and key.isascii()
                        and key.isdigit()
                        and str(int(key)) == key):
                    h = int(key)
                else:
                    raise ValueError(
                        f"bundle horizon key {key!r} malformed")
                if type(entry) is not dict:
                    continue
                if h not in HORIZONS:
                    # Unregistered horizon has no label geometry;
                    # a forged 999999b rank is not a forecast.
                    raise ValueError(
                        f"bundle horizon {h} is not registered")
                if h in entries:
                    raise ValueError(
                        "bundle has duplicate horizon keys")
                entries[h] = entry
        if not entries and "models" in bundle:
            entries[72] = {"models": bundle["models"]}   # legacy bundle

        self.table_scores: dict[int, HorizonScores] = {}
        # One object cannot be several clocks either: the same
        # model aliased across horizons cited @1d/@3d/@1w from a
        # single read (round8). First horizon wins, rest absent.
        bundle_model_ids: set[int] = set()
        # Snapshot every horizon/direction member list and
        # classes_ before any predict callback: a model
        # flipping a sibling's classes_ (or removing it from
        # the bundle) mid-scoring reversed/dropped its read
        # (round10 TOCTOU).
        _snap_members: dict[tuple[int, str], list] = {}
        for _h, _entry in entries.items():
            for _d in ("up", "dn"):
                _models = _entry.get("models")
                _models = next(
                    (v for k, v in _models.items()
                     if type(k) is str and k == _d), None) \
                    if type(_models) is dict else None
                _snap_members[(_h, _d)] = [
                    (m, _class_labels14(
                        getattr(m, "classes_", [0, 1])))
                    for m in list(_models.values())] \
                    if type(_models) is dict else []
        for h, entry in sorted(entries.items()):
            probs: dict[str, np.ndarray] = {}
            horizon_model_ids = bundle_model_ids
            for dname in ("up", "dn"):
                models = entry.get("models")
                # Exact key only: a selective-equality "up"
                # key storing junk must not answer for "up".
                models = next(
                    (v for k, v in models.items()
                     if type(k) is str and k == dname), None) \
                    if type(models) is dict else None
                ps = []
                if type(models) is dict:
                    seen_models: set[int] = set()
                    for m, classes in _snap_members[(h, dname)]:
                        if id(m) in seen_models \
                                or id(m) in horizon_model_ids:
                            # Aliased object weights once and
                            # cannot be both barrier races.
                            continue
                        seen_models.add(id(m))
                        horizon_model_ids.add(id(m))
                        try:
                            # Copy per member: a model mutating
                            # the shared matrix poisoned every
                            # later member/horizon (round9).
                            raw_obj = m.predict_proba(Xv.copy())
                            if isinstance(
                                    raw_obj, np.ma.MaskedArray):
                                continue  # masked: absent
                            raw = np.asarray(raw_obj)
                        except Exception:  # noqa: BLE001,S112
                            continue  # crashing model: absent
                        if raw.dtype.kind not in "fiu":
                            continue  # bool/string proba: absent
                        proba = raw.astype(float)
                        if classes is None:
                            continue  # lying class labels
                        if len(proba) == len(Xv) and _proba_ok14(
                                proba, classes):
                            ps.append(_prob_array14(
                                proba[:, classes.index(1)]))
                if ps:
                    stacked = np.vstack(ps)
                    finite = np.isfinite(stacked)
                    counts = finite.sum(axis=0)
                    probs[dname] = np.where(
                        counts > 0,
                        np.nansum(np.where(finite, stacked, 0.0),
                                  axis=0) / np.maximum(counts, 1),
                        np.nan)
                else:
                    probs[dname] = np.full(len(Xv), np.nan)
            try:
                tag = _spec12(h).tag
            except KeyError:
                tag = f"{h}b"
            self.table_scores[h] = _scores12(
                horizon=h, tag=tag,
                prob_up=probs["up"], prob_dn=probs["dn"],
                rank_up=_rank_series12(probs["up"]),
                rank_dn=_rank_series12(probs["dn"]))
        restore_modules(_snap14)
        if _bundle_dissent() or bundle.get("features") != cols \
                or any(_secret12(c) or _phrase_dissent12(c)
                       for c in cols):
            # A model callback planting dissent / rewriting
            # the feature list mid-scoring voids the table
            # it just scored (round12/14).
            raise ValueError("bundle carries dissent")
        self._table = _table12(scores=self.table_scores)

    @classmethod
    def try_load(cls, path, states
                 ) -> tuple["MultiHorizonScorer | None", str]:
        if path is None:
            return None, "no forecaster bundle configured"
        if isinstance(path, (bool, int, float, np.bool_)):
            return None, "no forecaster bundle configured"
        try:
            path = Path(path)
        except (TypeError, ValueError):
            return None, "no forecaster bundle configured"
        # Plain-phrase secret in the path never echoes in a
        # reason; session_*/<redacted> paths state plainly.
        _shown = "<redacted>" if _secret12(str(path)) \
            else str(path)
        # Descriptor-pinned load (round13): a symlinked /
        # hardlinked / FIFO bundle, or one under a symlinked
        # ancestor, is a traversal to a pickle somebody else
        # planted — every component opens O_NOFOLLOW from
        # its parent descriptor and the unpickle reads that
        # descriptor, never the path again.
        import os as _os
        import stat as _stat
        _parts = path.absolute().parts
        try:
            _fd = _os.open(_parts[0], _os.O_RDONLY
                           | getattr(_os, "O_DIRECTORY", 0))
            try:
                for _part in _parts[1:-1]:
                    _nxt = _os.open(
                        _part,
                        _os.O_RDONLY
                        | getattr(_os, "O_NOFOLLOW", 0)
                        | getattr(_os, "O_DIRECTORY", 0)
                        | getattr(_os, "O_NONBLOCK", 0),
                        dir_fd=_fd)
                    _os.close(_fd)
                    _fd = _nxt
                _leaf = _os.open(
                    _parts[-1],
                    _os.O_RDONLY
                    | getattr(_os, "O_NOFOLLOW", 0)
                    | getattr(_os, "O_NONBLOCK", 0),
                    dir_fd=_fd)
                _os.close(_fd)
                _fd = _leaf
            except BaseException:
                _os.close(_fd)
                raise
        except OSError as _exc:
            import errno as _errno
            if _exc.errno in (_errno.ELOOP, _errno.ENOTDIR):
                return None, ("forecaster bundle is a link "
                              "— refused")
            return None, f"no forecaster bundle at {_shown}"
        try:
            _st = _os.fstat(_fd)
            if not _stat.S_ISREG(_st.st_mode) \
                    or _st.st_nlink > 1:
                return None, ("forecaster bundle is a link "
                              "— refused")
            try:
                import joblib
            except ImportError:
                return None, ("bundle exists but "
                              "joblib/scikit-learn are not "
                              "installed on this host")
            try:
                with _os.fdopen(_os.dup(_fd), "rb") as _fh:
                    bundle = joblib.load(_fh)
                if not isinstance(bundle, dict) \
                        or "features" not in bundle \
                        or ("models" not in bundle
                            and "horizons" not in bundle):
                    return None, (
                        f"bundle at {_shown} has an "
                        "unexpected shape")
                return cls(bundle, states), \
                    f"multi-horizon bundle loaded ({_shown})"
            except Exception as exc:  # noqa: BLE001
                # Type only: exception text can carry a
                # secret path.
                return None, ("forecaster bundle could not "
                              "be loaded: "
                              f"{type(exc).__name__}")
        finally:
            _os.close(_fd)

    def table(self) -> ForecastTable:
        return self._table

    def note_for(self, signal):
        """A charts.ForecastNote citing the horizons for one signal:
        the top-decile citation when any horizon qualifies, else the
        single best horizon — always a true statement about ranks."""
        from ..charts import ForecastNote
        def _descriptor15(attr):
            # Absent attribute (SimpleNamespace without
            # meta) states nothing; a descriptor supplying
            # it is a flipping claim.
            if attr in getattr(signal, "__dict__", {}):
                return False
            if not any(attr in klass.__dict__
                       for klass in type(signal).__mro__):
                return False
            return descriptor_claim(signal, attr)
        if any(_descriptor15(attr)
               for attr in ("meta", "detail", "execution",
                            "direction", "index")):
            return None
        if any(_dissent12(getattr(signal, attr, None))
               for attr in ("meta", "detail", "execution")):
            return None
        direction = getattr(signal, "direction", None)
        index = getattr(signal, "index", None)
        line = self._table.line(direction, index)
        if line is None:
            pairs = self._table.ranks_at(direction, index)
            if not pairs:
                return None
            h, r = pairs[0]
            line = (f"Forecaster: big-move rank best "
                    f"@{spec_for(h).tag} "
                    f"(top {max(1.0, 100.0 - r):.0f}%)")
        return ForecastNote(text=line)


def forecast(df: pd.DataFrame, peers: dict | None = None,
             bundle_path: Path | None = DEFAULT_BUNDLE
             ) -> ForecastTable | None:
    """Score ``df`` at every horizon the saved bundle carries.

    Returns per-horizon rank scores (see :class:`ForecastTable`), or
    None when no usable bundle exists on this host — callers that
    need the reason should use ``MultiHorizonScorer.try_load``."""
    if not isinstance(df, pd.DataFrame) \
            or (peers is not None and type(peers) is not dict):
        return None
    if type(peers) is dict and any(
            _dissent12({k: v}) for k, v in peers.items()
            if type(v) is not pd.DataFrame):
        return None
    from ..features import FeatureEngine
    from ..reader.reader import MarketReader
    states = MarketReader().read(df)
    FeatureEngine().attach(df, states, peers)
    scorer, _reason = MultiHorizonScorer.try_load(bundle_path, states)
    return scorer.table() if scorer is not None else None
