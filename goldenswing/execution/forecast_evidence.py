"""Forecast → Judgment evidence feed (E3).

The ensemble's live read enters the judgment core the way every
other evidence family does: as ONE correlation group
(``forecast_ensemble``) with one weighed vote, counted by
``judgment._evidence_balance`` under the group's stated weight.
Forecasts are evidence (owner forecast doctrine, 2026-11-02) —
never sizing, never a gate, never a veto: this module can only
add or withhold a vote, and the core's hard safeguards live
outside the evidence path entirely.

Three honesty rules, mirroring the evidence_map doctrine:

1. **Absent stays absent.**  No bundle, no scored bar, a stale
   bar, or unscored ranks → no group, no vote, and the journaled
   block says which.  Nothing is synthesized to fill the gap.
2. **Recorded before weighed.**  The feed block is journaled on
   every ``judgment`` record verbatim, whether or not it
   voted.  Until the ensemble's live calibration (E2's book)
   has EARNED trust, the block is recorded with no decision
   weight — the census doctrine applied to a decision organ.
3. **Trust is measured, not assumed.**  The vote weighs only
   when the live calibration book shows the ensemble's extreme
   ranks (bands 80-90 and 90+, pooled, at the feed horizon)
   resolving at >= ``TRUST_LIFT`` × the base rate over at least
   ``TRUST_MIN_N`` resolutions for the candidate's direction.
   If those extreme ranks resolve WORSE than base
   (lift < ``ANTI_LIFT``), the feed is anti-calibrated: it
   abstains and the block says so — a forecaster that is wrong
   at its most confident gets no vote until it re-earns one.

Stance (stated, deterministic): at the feed horizon, if the
candidate-direction rank is >= 65 and leads the opposite rank
by >= 10, the ensemble supports; mirrored for contradiction;
anything else is neutral (recorded, no vote).  Magnitude alone
never votes a direction — a big move expected the OTHER way is
the contradiction branch, and a big move with no lean is
weather, not evidence.
"""
from __future__ import annotations

import copy
import datetime as _dt
import math
import re
from typing import Any

from ..forecast.fresh_pipeline import fresh_gate_live as _fresh_gate_live

GROUP = "forecast_ensemble"

# Round12 plain-English / nested-wrapper dissent + plain-
# phrase secrets.  Honest names (session_*, pin_bar,
# token_count, fencing_token, sweep_index, planned_targets,
# <redacted>) survive.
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


from functools import lru_cache as _lru15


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



@_lru15(maxsize=8192)
def _candidates13(text):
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

    seen = {text}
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


def _secret13(text, _roots=_SECRET13) -> bool:
    if type(text) is not str or not text:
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
    if _honest13(_compact13(key)):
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


STANCE_MIN_RANK = 65.0
STANCE_MIN_LEAD = 10.0
TRUST_MIN_N = 20
TRUST_LIFT = 1.25
ANTI_LIFT = 0.90
TRUST_BANDS = ("80-90", "90+")
#: Registered forecast horizons (labels.HORIZON_SPECS) — a
#: book view keyed by anything else is not forecast evidence.
REGISTERED_HORIZONS = (12, 24, 72, 168, 360)
_BAND_SPAN = {"0-50": (0.0, 50.0), "50-65": (50.0, 65.0),
              "65-80": (65.0, 80.0), "80-90": (80.0, 90.0),
              "90+": (90.0, 100.0)}

#: Candidate clock → feed horizon (H1 bars).  Shorter clocks
#: read the shortest forecast window; swing clocks read deeper.
HORIZON_BY_TF = {"M5": 12, "M15": 12, "M30": 24, "H1": 24,
                 "H4": 72, "D1": 72}
DEFAULT_HORIZON = 24
_HORIZON_ITEMS12 = tuple(HORIZON_BY_TF.items())
_HORIZON_VALUES12 = tuple(HORIZON_BY_TF.values())
_BAND_SPAN_ITEMS12 = tuple(_BAND_SPAN.items())


def horizon_for_tf(intended_tf: str | None,
                   _map=_HORIZON_ITEMS12,
                   _default=DEFAULT_HORIZON) -> int:
    if type(intended_tf) is not str:
        return _default
    # Exact vocabulary only (intel6c): a respelled timeframe
    # ("m5", " M5 ", zero-width/fullwidth) is not the clock it
    # imitates — it reads the default horizon, never dispatches.
    return dict(_map).get(intended_tf, _default)


def _f(value: Any) -> float | None:
    # Exact scalars only (intel6c): a float subclass whose
    # __float__ claims 0.99 over a stored 0.1 is not a rank.
    if type(value) not in (int, float):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def _count(value: Any) -> int | None:
    """Bounded exact count (huge int is absent, not a crash).
    A float count (100.0 resolutions) was typed, not counted —
    the book view prints ints and JSON preserves them."""
    if type(value) is not int:
        return None
    return value if 0 < value <= 10_000_000 else None


def _bar_time_ok(value: Any) -> bool:
    """A sane bar stamp: parseable ISO in [2000, now + 1d].
    "banana" / year-2999 / 1999 stamps weighed as fresh."""
    if type(value) is not str or not 0 < len(value) <= 64:
        return False
    try:
        stamp = _dt.datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=_dt.timezone.utc)
    floor = _dt.datetime(2000, 1, 1, tzinfo=_dt.timezone.utc)
    ceil = _dt.datetime.now(_dt.timezone.utc) \
        + _dt.timedelta(days=1)
    return floor <= stamp <= ceil


def _hits_possible(rate: float, n: int) -> bool:
    """rate is printed at 4dp: rate*n must sit within rounding
    of an integer hit count (0.135*20=2.7 hits is forged)."""
    hits = rate * n
    return abs(hits - round(hits)) <= n * 0.00005 + 1e-9


def _rank(value: Any) -> float | None:
    v = _f(value)
    return v if v is not None and 0.0 <= v <= 100.0 else None


def _unit(value: Any) -> float | None:
    v = _f(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _rounded4(value: Any) -> float | None:
    """A rate as CalibrationBook.view() prints it: unit range,
    rounded to 4dp.  Finer precision (base_rate 0.00001, which
    the view would print as 0.0) is forged granularity and
    manufactures lift from nothing."""
    v = _unit(value)
    if v is None or abs(v * 10000 - round(v * 10000)) > 1e-4:
        return None
    return v


def trust_state(book_view: dict | None, horizon: int,
                direction_word: str,
                _min_n=TRUST_MIN_N, _lift=TRUST_LIFT,
                _anti=ANTI_LIFT, _trust_bands12=TRUST_BANDS,
                _registered=REGISTERED_HORIZONS,
                _span=_BAND_SPAN_ITEMS12) -> dict:
    # Captured constants (round12): a rank/deepcopy callback
    # rebinding the trust constants cannot mint trust.
    _band_span = dict(_span)
    """The E3 trust evaluation as DATA (completion-04) for one
    horizon + direction: the verdict ``trust_for`` returns, the
    pooled top-band evidence behind it (n per trust band, the
    pooled rate, the base rate, the lift), and the gates.  One
    computation, two readers — the judgment feed's per-candidate
    verdict and the status surface's standing answer to "why
    isn't the forecast weighing in".

    Slice B: the view is untrusted input here.  Rates must
    carry the view's own 4dp granularity, a base_rate needs a
    real base n behind it, the pooled top bands cannot exceed
    that base (they are its subset), a band's mean_rank (when
    stated) must lie in its band, and a stated lift must agree
    with rate/base_rate.  Anything else is unproven — never a
    manufactured trusted/anti verdict."""
    state: dict[str, Any] = {
        "state": "unproven",
        "horizon": horizon if type(horizon) is int
        and horizon in _registered else 0,
        "direction": direction_word
        if type(direction_word) is str
        and direction_word in ("up", "dn") else None,
        "base_rate": None,
        "n_pool": 0, "pool_rate": None, "lift": None,
        "bands": [], "min_n": _min_n,
        "trust_lift": _lift, "anti_lift": _anti}
    book_view = _deep15(book_view)
    if type(book_view) is not dict \
            or type(direction_word) is not str \
            or direction_word not in ("up", "dn") \
            or type(horizon) is not int \
            or horizon not in _registered:
        return state
    # Closed book shape (round11): extra/twin keys anywhere
    # in the view ("trusted" beside the bands, an int or
    # zero-padded horizon twin, a "long" direction twin) are
    # a second statement beside the measured bands.
    if set(book_view) - {"horizons"}:
        return state
    horizons = book_view.get("horizons")
    if type(horizons) is dict:
        import unicodedata as _ud
        for _k in horizons:
            if type(_k) is not str:
                return state
            _norm = _ud.normalize("NFKC", _k).strip()
            if _norm.lstrip("0") in {
                    str(h) for h in _registered} \
                    and _k not in {
                        str(h) for h in _registered}:
                return state
    entry = horizons.get(str(horizon)) \
        if type(horizons) is dict else None
    if type(entry) is dict and set(entry) - {
            "up", "dn", "magnitude"}:
        return state
    for _side_name in ("up", "dn", "magnitude"):
        _side = entry.get(_side_name) \
            if type(entry) is dict else None
        if _side is not None and (
                type(_side) is not dict
                or set(_side) - {"base_rate", "n", "bands"}):
            return state
        _bands = _side.get("bands") \
            if type(_side) is dict else None
        if type(_bands) is list and any(
                type(b) is not dict or set(b) - {
                    "band", "n", "mean_rank", "rate", "lift"}
                for b in _bands):
            return state
    side = entry.get(direction_word) \
        if type(entry) is dict else None
    side = side if type(side) is dict else {}
    base_n = _count(side.get("n"))
    base_rate = _rounded4(side.get("base_rate")) \
        if base_n is not None else None
    if base_rate is not None \
            and not _hits_possible(base_rate, base_n):
        base_rate = None
    state["base_rate"] = base_rate
    n_pool = 0
    hits_pool = 0.0
    n_all = 0
    hits_all = 0.0
    seen_bands: set[str] = set()
    bands_in = side.get("bands")
    if bands_in is not None and type(bands_in) is not list:
        return state
    for band in bands_in if type(bands_in) is list else []:
        # A corrupt band anywhere in the view poisons it:
        # dropping an impossible sibling band let the
        # surviving band alone manufacture trust, and a
        # duplicated band is a corrupt view the same way.
        # The book view omits empty bands, so a stated band
        # always carries a real count and rate.
        if type(band) is not dict \
                or type(band.get("band")) is not str \
                or band.get("band") not in _band_span \
                or band.get("band") in seen_bands:
            return state
        seen_bands.add(band["band"])
        n_v, rate_v = _count(band.get("n")), \
            _rounded4(band.get("rate"))
        if n_v is None or rate_v is None \
                or not _hits_possible(rate_v, n_v):
            return state
        mean_rank = band.get("mean_rank")
        if mean_rank is not None:
            mr = _rank(mean_rank)
            lo, hi = _band_span[band["band"]]
            if mr is None or not lo - 0.05 <= mr <= hi + 0.05 \
                    or (hi < 100.0 and mr >= hi + 0.05):
                return state
        lift_v = band.get("lift")
        lift_f = None
        if lift_v is not None:
            lift_f = _f(lift_v)
            if lift_f is None or not base_rate \
                    or abs(lift_f - rate_v / base_rate) > 0.01:
                return state
        n_all += n_v
        hits_all += rate_v * n_v
        if band["band"] not in _trust_bands12:
            continue
        n_pool += n_v
        hits_pool += rate_v * n_v
        state["bands"].append({
            "band": band.get("band"), "n": n_v,
            "rate": rate_v, "lift": lift_f})
    # Every stated band is a subset of the base: together
    # they cannot claim more rows/hits/misses than it holds.
    if base_n is not None and base_rate is not None:
        tol_all = (base_n + n_all) * 0.00005 + 1e-6
        if n_all > base_n \
                or hits_all > base_rate * base_n + tol_all \
                or (n_all - hits_all) > \
                (base_n - base_rate * base_n) + tol_all:
            state["bands"] = []
            return state
    elif n_all:
        state["bands"] = []
        return state
    state["n_pool"] = n_pool
    if base_rate is None or not base_rate or not n_pool \
            or base_n is None or n_pool > base_n:
        return state
    # The pooled bands are a SUBSET of the base: their hits
    # cannot exceed base hits, nor their misses base misses
    # (20 base @0.1 = 2 hits; a 20-band @0.5 claims 10).
    base_hits = base_rate * base_n
    tol = (base_n + n_pool) * 0.00005 + 1e-6
    if hits_pool > base_hits + tol \
            or (n_pool - hits_pool) > (base_n - base_hits) + tol:
        return state
    state["pool_rate"] = round(hits_pool / n_pool, 4)
    lift = (hits_pool / n_pool) / base_rate
    state["lift"] = round(lift, 4)
    if n_pool < _min_n:
        return state
    # The verdict compares the RAW lift (the rounded value is
    # display only) — trust_for's historical boundary behavior
    # is unchanged by this refactor.
    if lift >= _lift:
        state["state"] = "trusted"
    elif lift < _anti:
        state["state"] = "anti_calibrated"
    return state


def trust_for(book_view: dict | None, horizon: int,
              direction_word: str) -> str:
    """'trusted' | 'anti_calibrated' | 'unproven' from the E2
    calibration book's view for one horizon + direction."""
    return str(trust_state(book_view, horizon,
                           direction_word)["state"])


def render_trust_lines(book_view: dict | None) -> list[str]:
    """The /status E3 trust section (completion-04): per horizon
    and direction with any book data, the verdict with its
    evidence — pooled top-band resolutions against the gate,
    the lift against the trust/anti lines, and the per-band n.
    A horizon whose bands are still 0–2 deep reads exactly that
    here, instead of the answer living inside individual shadow
    records.  Empty when the book has nothing at all."""
    book_view = _deep15(book_view)
    if type(book_view) is not dict or not book_view:
        return []
    horizons = book_view.get("horizons") or {}
    lines: list[str] = []
    if type(horizons) is not dict:
        return []
    # Canonical horizon keys only: "0024" and fullwidth
    # digits rendered lines for a horizon the trust read
    # never saw.
    for key in (str(h) for h in REGISTERED_HORIZONS
                if str(h) in horizons):
        for word in ("up", "dn"):
            st = trust_state(book_view, int(key), word)
            entry = horizons.get(key)
            side = entry.get(word) if type(entry) is dict \
                else None
            side = side if type(side) is dict else {}
            if not st["bands"] and not side.get("n"):
                continue
            band_bits = " · ".join(
                f"{b['band']} n={b['n']}" for b in st["bands"])
            lift_bit = (f"lift {st['lift']:.2f} "
                        f"(trust ≥{TRUST_LIFT}, anti <{ANTI_LIFT})"
                        if st["lift"] is not None
                        else "lift — (no base rate)")
            lines.append(
                f"    {key}h {word}: {st['state']} — top-band "
                f"{st['n_pool']}/{TRUST_MIN_N} resolutions · "
                f"{lift_bit}"
                + (f" · {band_bits}" if band_bits else ""))
    if not lines:
        return []
    return ["  forecast trust (E3 — weighed only when trusted):",
            *lines]


def forecast_block(*, ranks: Any, direction: int,
                   horizon: int, fresh: bool,
                   book_view: dict | None = None,
                   fresh_gate: dict | None = None,
                   _stance_rank=STANCE_MIN_RANK,
                   _stance_lead=STANCE_MIN_LEAD,
                   _horizons=_HORIZON_VALUES12,
                   _default=DEFAULT_HORIZON) -> dict:
    """The journaled feed block for one candidate.

    ``ranks`` is a ForecastRanks (``.rank(h, word)`` /
    ``.bar_time``) or None.  The block is always returned —
    absence is a stated fact inside it, never a missing key."""
    _gate_live12 = _fresh_gate_live
    _trust12, _rank12 = trust_for, _rank
    block: dict[str, Any] = {
        "group": GROUP, "horizon": horizon,
        "bar_time": None, "dir_rank": None, "opp_rank": None,
        "move_pressure": None, "lean": None,
        "stance": "absent", "trust": "unproven",
        "direction": None,
        "weighed": False, "text": None,
        "fresh": fresh is True,
        # Post-Dec-11 fresh gate (forecast/fresh_pipeline.py):
        # the vote is live only on an honest cumulative PASS.
        # No verdict yet = blocked, fail-closed — the Oct-Dec
        # window failed and cannot be re-graded into a pass.
        # Deep-consistent verdict only: fresh_gate_live
        # requires the full evaluate_fresh payload shape
        # (all variants, four PASS gates, honest counts) —
        # a shallow forged {"live_allowed": true, ...}
        # state is corrupt or forged, never a PASS.
        "fresh_gate": ("live" if _gate_live12(fresh_gate)
                       else "blocked"),
        # Only a live gate's predeclared variant is journaled:
        # an arbitrary string in a blocked/forged payload
        # (a token, an injection) never reaches the record.
        "fresh_gate_variant": fresh_gate.get("live_variant")
        if _gate_live12(fresh_gate)
        else None,
    }
    # Exact direction/horizon/ranks shape: True == 1 and 1.0
    # fabricated a candidate direction; a junk ranks object
    # crashed the judgment path instead of stating absence.
    if ranks is None or type(direction) is not int \
            or direction not in (1, -1) \
            or type(horizon) is not int \
            or horizon not in _horizons \
            or not callable(getattr(ranks, "rank", None)) \
            or any(_dissent12(getattr(ranks, attr, None))
                   for attr in ("meta", "detail",
                                "execution", "model_probs")):
        # Journal a plain horizon even for a junk caller.
        block["horizon"] = horizon if type(horizon) is int \
            else _default
        return block
    word = "up" if direction == 1 else "dn"
    opp = "dn" if direction == 1 else "up"
    block["direction"] = word
    # Snapshot trust BEFORE reading ranks: a ranks object
    # that mutates the gate/book mid-read (TOCTOU, intel7c)
    # must not mint a vote from state that was revoked or
    # forged during the read.
    trust_snapshot = _trust12(book_view, horizon, word)
    # Stamp snapshot BEFORE rank reads (round11): rank()
    # flipping bar_time announced a fresh bar for stale
    # ranks.
    _bt_raw = getattr(ranks, "bar_time", None)
    try:
        dir_rank = _rank12(ranks.rank(horizon, word))
        opp_rank = _rank12(ranks.rank(horizon, opp))
    except Exception:  # noqa: BLE001 — absent, stated in block
        return block
    _bt = _bt_raw if type(_bt_raw) is str else ""
    # A stamp is a short ISO string; a 100k-char or exploding
    # __str__ bar_time crashed / flooded the journal (judge4b).
    block["bar_time"] = _bt if _bar_time_ok(_bt) else None
    block["dir_rank"] = dir_rank
    block["opp_rank"] = opp_rank
    if dir_rank is None and opp_rank is None:
        return block
    vals = [v for v in (dir_rank, opp_rank) if v is not None]
    block["move_pressure"] = max(vals)
    if dir_rank is not None and opp_rank is not None:
        block["lean"] = round(dir_rank - opp_rank, 2)
    stance = "neutral"
    if dir_rank is not None and opp_rank is not None:
        if dir_rank >= _stance_rank \
                and dir_rank - opp_rank >= _stance_lead:
            stance = "supporting"
        elif opp_rank >= _stance_rank \
                and opp_rank - dir_rank >= _stance_lead:
            stance = "contradictory"
    block["stance"] = stance
    if not _gate_live12(fresh_gate):
        block["fresh_gate"] = "blocked"
        block["fresh_gate_variant"] = None
    block["trust"] = trust_snapshot \
        if _trust12(book_view, horizon, word) \
        == trust_snapshot else "unproven"
    if stance in ("supporting", "contradictory") \
            and block["bar_time"] is not None \
            and fresh is True \
            and block["trust"] == "trusted" \
            and block["fresh_gate"] == "live":
        block["weighed"] = True
        # Truncated, never rounded up (round11): rank 99.6
        # printed "100" dressed a hair below the ceiling.
        block["text"] = (
            f"forecast {word}@{horizon}h rank "
            f"{int(dir_rank)} vs {opp} {int(opp_rank)} "
            f"(pressure {int(block['move_pressure'])}, "
            f"trust {block['trust']})")
    return block


_TEXT_RE = re.compile(
    r"forecast (up|dn)@(\d+)h rank (\d+) vs (up|dn) (\d+) "
    r"\(pressure (\d+), trust trusted\)")


def merge_into_evidence(evidence: dict | None,
                        block: dict,
                        _stance_rank=STANCE_MIN_RANK,
                        _stance_lead=STANCE_MIN_LEAD,
                        _horizons=_HORIZON_VALUES12,
                        _text_re=_TEXT_RE) -> dict:
    """A copy of ``evidence`` with the forecast group merged in
    when the block weighed.  Unweighed blocks (recorded-only,
    neutral, stale, absent) return the evidence unchanged — the
    funnel record's own evidence is never mutated either way.

    Slice B: ``weighed`` alone is not believed.  A forged block
    claiming weighed while anti-calibrated/unproven, fresh-gate
    blocked, or stale (fresh is not True) is refused, as is any
    block whose stance, ranks, pressure/lean, horizon, group
    or text do not agree with each other — the text merged
    into evidence must be exactly the text forecast_block
    would have written for those ranks."""
    def _scrub15(node, _depth=0):
        # Round15: a bare pass/pwd (or any secret) clause
        # beside the evidence is redacted in the copy the
        # journal keeps; honest counters survive verbatim.
        if _depth > 8:
            return "<redacted>"
        if type(node) is str:
            return "<redacted>" if _secret13(node) else node
        if type(node) is dict:
            return {
                k: _scrub15(v, _depth + 1)
                for k, v in node.items()
                if not (type(k) is str and _secret13(k))}
        if type(node) in (list, tuple):
            scrubbed = [_scrub15(v, _depth + 1)
                        for v in node]
            return tuple(scrubbed) \
                if type(node) is tuple else scrubbed
        return node

    def _evidence_copy():
        try:
            return _scrub15(copy.deepcopy(evidence)) \
                if type(evidence) is dict else {}
        except Exception:  # noqa: BLE001 - uncopyable
            return {}

    # Round14 TOCTOU: a dict subclass whose items() flips
    # stated honest extras to the dissent walk and dissent
    # to the merge; non-exact evidence mints nothing.
    # Round15: stored mappingproxy/ChainMap evidence and
    # block read as their contents; a deque/callback/
    # descriptor states no evidence and mints nothing.
    evidence = _deep15(evidence) \
        if evidence is not None else None
    block = _deep15(block)
    if evidence is not None and type(evidence) is not dict:
        return {}
    # Round12: dissent beside the evidence (extra wrapper,
    # opposite-side phrase, forecast-group phrase) refuses
    # the merge; honest session/token/planned extras merge.
    if type(evidence) is dict:
        # Dressed dissent at the top level beside the exact
        # evidence fields (round13) withholds the merge;
        # honest margin/currency/session extras merge.
        _ev_dissent = any(
            _dissent12({k: v}) for k, v in evidence.items()
            if k not in ("evidence_groups", "supporting",
                         "contradictory"))
        # The block's own canonical text carries "trusted",
        # a dissent word: an exact copy already on a side
        # (stale opposite-side copy, judge4b) or as the
        # forecast group is this same vote, deduplicated /
        # moved below — not dissent beside it.  Any other
        # forecast phrase still refuses; an invalid block
        # still returns the evidence unchanged below.
        _own_text = block.get("text") \
            if type(block) is dict \
            and type(block.get("text")) is str else None
        _groups = evidence.get("evidence_groups")
        if type(_groups) is dict and _dissent12(
                _groups.get(GROUP)) and not (
                _own_text is not None
                and type(_groups.get(GROUP)) is list
                and _groups.get(GROUP) == [_own_text]):
            _ev_dissent = True
        for _side in ("supporting", "contradictory"):
            _items = evidence.get(_side)
            if type(_items) is list and any(
                    type(x) is str and x != _own_text
                    and _phrase_dissent12(x)
                    and "forecast" in x.casefold()
                    for x in _items):
                _ev_dissent = True
        if _ev_dissent:
            return _evidence_copy()
    if type(block) is not dict or set(block) - {
            "group", "horizon", "bar_time", "dir_rank",
            "opp_rank", "move_pressure", "lean", "stance",
            "trust", "direction", "weighed", "text", "fresh",
            "fresh_gate", "fresh_gate_variant"} \
            or type(block.get("group")) is not str \
            or block.get("group") != GROUP \
            or block.get("weighed") is not True \
            or type(block.get("trust")) is not str \
            or block.get("trust") != "trusted" \
            or block.get("fresh") is not True \
            or type(block.get("fresh_gate")) is not str \
            or block.get("fresh_gate") != "live" \
            or type(block.get("fresh_gate_variant")) is not str \
            or block.get("fresh_gate_variant") not in (
                "expanding_all", "trend_matched",
                "vol_matched", "trend_vol_matched") \
            or type(block.get("stance")) is not str \
            or block.get("stance") not in (
                "supporting", "contradictory") \
            or type(block.get("horizon")) is not int \
            or block.get("horizon") not in HORIZON_BY_TF.values() \
            or not _bar_time_ok(block.get("bar_time")) \
            or type(block.get("direction")) is not str \
            or block.get("direction") not in ("up", "dn") \
            or type(block.get("text")) is not str:
        return _evidence_copy()
    dir_rank, opp_rank = _rank(block.get("dir_rank")), \
        _rank(block.get("opp_rank"))
    if dir_rank is None or opp_rank is None:
        return _evidence_copy()
    if block["stance"] == "supporting":
        stance_ok = dir_rank >= _stance_rank \
            and dir_rank - opp_rank >= _stance_lead
    else:
        stance_ok = opp_rank >= _stance_rank \
            and opp_rank - dir_rank >= _stance_lead
    pressure = _rank(block.get("move_pressure"))
    lean = _f(block.get("lean"))
    if not stance_ok or pressure != max(dir_rank, opp_rank) \
            or (block["stance"] == "supporting") != (dir_rank > opp_rank) \
            or lean is None \
            or abs(lean - round(dir_rank - opp_rank, 2)) > 1e-9:
        return _evidence_copy()
    match = _text_re.fullmatch(block["text"])
    if match is None:
        return _evidence_copy()
    word, h_s, dir_s, opp, opp_s, pressure_s = match.groups()
    # The text names the candidate direction first; a
    # supporting block carrying opposite-direction text voted
    # the wrong way in words while claiming support.
    if opp == word or word != block["direction"] \
            or int(h_s) != block["horizon"] \
            or dir_s != f"{int(dir_rank)}" \
            or opp_s != f"{int(opp_rank)}" \
            or pressure_s != f"{int(pressure)}":
        return _evidence_copy()
    text = block["text"]
    side = "supporting" if block["stance"] == "supporting" \
        else "contradictory"
    evidence = _evidence_copy()
    groups_in = evidence.get("evidence_groups")
    groups = dict(groups_in) if type(groups_in) is dict else {}
    groups[GROUP] = [text]
    evidence["evidence_groups"] = groups
    other = "contradictory" if side == "supporting" \
        else "supporting"
    other_in = evidence.get(other)
    if type(other_in) is list and text in other_in:
        # One forecast text, one side: a stale copy on the
        # opposite side voted both ways (judge4b duplicate).
        evidence[other] = [x for x in other_in if x != text]
    items_in = evidence.get(side)
    items = list(items_in) if type(items_in) is list else []
    if text not in items:
        items.append(text)
    evidence[side] = items
    return evidence
