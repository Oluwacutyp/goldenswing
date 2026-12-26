"""Trading tests for the forecaster.

Two questions, answered with the Phase-2 exit machinery
(``simulate_signal_v2``) and the harness's sequential one-position
book — the same machinery that produced the +25.62% Combo-A book:

1. GATE test — does the forecaster ADD anything on top of the
   detector?  Take the Combo-A detector's signals; keep only those
   whose bar carries an out-of-fold ensemble probability (for the
   signal's own direction) at/above a threshold.  Compare the gated
   book against the plain book RESTRICTED TO THE SAME out-of-fold
   signal set (the fair comparison), and report the full-window
   plain book as the reproduction anchor.

2. STANDALONE test — if you traded every high-probability alert
   directly (no detector), what happens?  Alerts are fabricated
   signals built on the label's own geometry (stop 1x ATR beyond the
   signal close, target 2x ATR) and run through the same v2 exits;
   the buffered stop / partial / trail machinery means this is the
   label trade as the house would actually manage it, not the raw
   label.  A 24-bar cooldown between alerts limits overlap spam.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtest.harness import (
    ExitConfig,
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)
from ..golden.detector import GoldenSignal
from ._guard import fin as _fin
from ._guard import frame_arrays
from .labels import ADV_MULT, FAV_MULT

GATE_THRESHOLDS = (0.5, 0.6)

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

ALERT_COOLDOWN = 24      # bars between standalone alerts


def _exact_num(value) -> float | None:
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin(value)


def _prob(value) -> float | None:
    """Probability or absent — np.bool_ is not a bool to
    isinstance, so the scalar guard alone waved True through
    as probability 1; a lying float subclass claims a
    probability it does not store (intel6c)."""
    v = _exact_num(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _years(value) -> float:
    v = _exact_num(value)
    return v if v is not None and v > 0 else 0.0


def _respelled_dupes(columns) -> bool:
    seen = set()
    for col in columns:
        if type(col) is not str:
            return True
        key = "".join(c for c in col if c.isalnum()).casefold()
        if key in seen:
            return True
        seen.add(key)
    return False


def _frame_dissent12(frame, known) -> bool:
    """Dissent in an extra frame column/attrs wrapper
    (round12); honest session/planned columns survive."""
    if type(frame) is not pd.DataFrame:
        return False
    if _dissent12(getattr(frame, "attrs", None)):
        return True
    for col in frame.columns:
        if col in known:
            continue
        if _claim_key12(col) or _phrase_dissent12(
                col if type(col) is str else ""):
            return True
        if any(_dissent12(v)
               for v in frame[col].tolist()):
            return True
    return False


def _prob_map(probs) -> dict[int, tuple]:
    """{bar index: (ens_up, ens_dn)} from clean rows only:
    exact int index, numeric-dtype columns, no duplicates
    (a duplicated index made .loc return a frame and crash,
    or silently pick one of two claims)."""
    out: dict[int, tuple] = {}
    if type(probs) is not pd.DataFrame \
            or probs.columns.duplicated().any() \
            or _respelled_dupes(probs.columns) \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return out
    if any(probs[c].dtype.kind not in "fiu"
           for c in ("ens_up", "ens_dn")):
        return out
    if _frame_dissent12(probs, {"ens_up", "ens_dn"}):
        return out
    dup = set(probs.index[probs.index.duplicated()])
    for t, pu, pdn in zip(probs.index, probs["ens_up"],
                          probs["ens_dn"]):
        if not (type(t) is int or (isinstance(t, np.integer)
                and type(t).__module__ == "numpy")) or t in dup:
            continue
        pu_v, pdn_v = _prob(pu), _prob(pdn)
        if pu_v is not None and pdn_v is not None \
                and pu_v + pdn_v > 1.0 + 1e-9:
            # Mutually exclusive races both near-certain is
            # impossible joint evidence (round9).
            pu_v = pdn_v = None
        out[int(t)] = (pu_v, pdn_v)
    return out


def gate_test(df: pd.DataFrame, signals: list[GoldenSignal],
              probs: pd.DataFrame, full_years: float,
              oof_years: float) -> dict:
    """``signals`` are the Combo-A detector's scanned signals over the
    full window; ``probs`` the out-of-fold ensemble frame.  Sharpe for
    the full-window book uses ``full_years``; the OOF-restricted books
    use ``oof_years`` (their own span) — returns/DD are unaffected."""
    # Snapshot helpers before simulation callbacks
    # (round12): simulate rebinding book_metrics forged books.
    _simulate12 = simulate_signal_v2
    _metrics12, _build12 = book_metrics, build_book
    _slice12, _prob_map12 = slice_stats, _prob_map
    _thresholds12 = GATE_THRESHOLDS
    outcomes = []
    # Snapshot the signal container once; a generator/set
    # must not truncate the book mid-test (round10).
    if isinstance(signals, (str, bytes, dict)) \
            or signals is None:
        signals = []
    else:
        try:
            signals = list(signals)
        except TypeError:
            signals = []
    if _frame_dissent12(df, {
            "open", "high", "low", "close", "volume"}):
        signals = []
    for sig in signals:
        if any(_dissent12(getattr(sig, attr, None))
               for attr in ("meta", "detail", "execution")):
            continue
        o = _simulate12(df, sig)
        if o is not None:
            outcomes.append(o)

    full_years, oof_years = _years(full_years), _years(oof_years)
    prob_map = _prob_map12(probs)
    full_book = _metrics12(_build12(outcomes, 60.0), full_years)

    oof = [o for o in outcomes
           if type(o.signal.index) is int
           and o.signal.index in prob_map]
    plain_oof_book = _metrics12(_build12(oof, 60.0), oof_years)
    plain_oof_shadow = _slice12(oof)

    gated = {}
    for th in _thresholds12:
        kept, dropped = [], []
        for o in oof:
            d = o.signal.direction
            if type(d) is not int or d not in (1, -1):
                dropped.append(o)
                continue
            pv = prob_map[int(o.signal.index)][0 if d == 1 else 1]
            (kept if pv is not None and pv >= th
             else dropped).append(o)
        gated[th] = {
            "kept": len(kept),
            "dropped": len(dropped),
            "book": _metrics12(_build12(kept, 60.0), oof_years),
            "shadow": _slice12(kept),
            "dropped_shadow": _slice12(dropped),
        }
    return {"full_book": full_book, "oof_signals": len(oof),
            "plain_oof_book": plain_oof_book,
            "plain_oof_shadow": plain_oof_shadow,
            "gated": gated}


def standalone_alerts(df: pd.DataFrame, probs: pd.DataFrame,
                      atr: np.ndarray, threshold: float,
                      cooldown: int = ALERT_COOLDOWN,
                      fav_mult: float = FAV_MULT,
                      adv_mult: float = ADV_MULT) -> list[GoldenSignal]:
    """Fabricated signals from ensemble probabilities alone.  The
    barrier geometry defaults to the Phase-6 label geometry (stop
    ``adv_mult`` x ATR, target ``fav_mult`` x ATR); other horizons
    pass their own registered spec (see labels.HORIZON_SPECS)."""
    th = _prob(threshold)
    cd = cooldown if type(cooldown) is int \
        and 0 <= cooldown <= 10 ** 9 else None
    fav, adv = _exact_num(fav_mult), _exact_num(adv_mult)
    # Threshold 0 admits a 0/0 tie as an UP alert — a direction
    # fabricated from no lean at all. A threshold must bite.
    if th is None or th <= 0 or cd is None or fav is None \
            or adv is None or fav <= 0 or adv <= 0 \
            or type(df) is not pd.DataFrame \
            or df.columns.duplicated().any() \
            or "close" not in df.columns \
            or df["close"].dtype.kind not in "fiu" \
            or probs is None:
        return []
    cooldown, fav_mult, adv_mult = cd, fav, adv
    if _respelled_dupes(df.columns):
        return []
    if _frame_dissent12(df, {
            "open", "high", "low", "close", "volume"}):
        return []
    # Duplicate/unsorted stamps: the alert's timestamp would
    # claim a bar the geometry never read. Future bars have
    # not happened: no alert mints off them (intel7c).
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans or df.index.duplicated().any()
            or not df.index.is_monotonic_increasing):
        return []
    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        last = df.index[-1]
        if last.tzinfo is None:
            last = last.tz_localize("UTC")
        if last > pd.Timestamp.now(tz="UTC") \
                + pd.Timedelta(days=1):
            return []
    if isinstance(df.index, pd.DatetimeIndex) \
            and len(df) > 2:
        # Dense tape (round8): cooldown/geometry are H1-bar
        # counts, so a minute tape mints an alert every
        # 24 minutes on a 24-bar cooldown meant as a day.
        # Median spacing under half an hour is not the H1
        # tape standalone alerts are defined on.
        gaps = np.diff(df.index.as_unit('ns').asi8) / 1e9
        if not 1800.0 <= float(np.median(gaps)) <= 5400.0:
            # Daily tape: a 24-bar cooldown is 24 days and the
            # geometry clock is not H1 either (round9).
            return []
    close = df["close"].to_numpy(dtype=float)
    _med = float(np.nanmedian(close)) if len(close) \
        else float("nan")
    if not np.isfinite(_med) or _med < 100.0:
        return []  # foreign-scale tape as gold (round9)
    # When full OHLC is carried, the signal bar must be sound:
    # an inverted high/low bar minted alerts off its close.
    if {"open", "high", "low"} <= set(df.columns):
        _arrays, sound = frame_arrays(df)
        if _arrays is None:
            return []
    else:
        sound = np.ones(len(df), dtype=bool)
    # Lying-float elements claim an ATR they do not store:
    # object arrays are read element-exact (intel6c).
    if atr is None:
        atr_arr = np.array([])
    elif isinstance(atr, np.ndarray) and atr.dtype.kind in "fiu":
        atr_arr = atr.astype(float)
    else:
        try:
            raw_atr = np.asarray(atr, dtype=object)
        except (TypeError, ValueError):
            raw_atr = np.array([], dtype=object)
        atr_arr = np.array(
            [_exact_num(v) if _exact_num(v) is not None
             else np.nan for v in raw_atr.ravel()],
            dtype=float).reshape(raw_atr.shape) \
            if raw_atr.ndim else np.array([])
    if atr_arr.shape != (len(df),):
        return []
    prob_map = _prob_map(probs)
    out: list[GoldenSignal] = []
    last = -10**9
    for t in sorted(prob_map):
        if not 0 <= t < len(df):
            continue
        if t - last < cooldown:
            continue
        pu, pdn = prob_map[t]
        # A tie has no dominant side; picking UP by >= invented
        # the direction the probabilities never stated.
        if pu is None or pdn is None or pu == pdn \
                or max(pu, pdn) < th:
            continue
        d = 1 if pu > pdn else -1
        a = atr_arr[t]
        if not sound[t] or not np.isfinite(a) or a <= 0 \
                or not np.isfinite(close[t]) or close[t] <= 0 \
                or close[t] < 100.0 \
                or not 0.5 <= close[t] / _med <= 2.0:
            # Spliced foreign-scale bar on a gold tape minted
            # an alert at EURUSD levels (round10).
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            invalidation = close[t] - d * adv_mult * a
            target = close[t] + d * fav_mult * a
        if not (np.isfinite(invalidation) and np.isfinite(target)
                and invalidation > 0 and target > 0
                and a <= 0.25 * close[t]
                and abs(target - close[t]) >= 0.05
                and abs(invalidation - close[t]) >= 0.05):
            # Epsilon ATR: barriers rounding onto the close;
            # huge ATR: a race wider than the instrument.
            continue
        out.append(GoldenSignal(
            index=int(t), timestamp=df.index[t], direction=d,
            score=float(100.0 * max(pu, pdn)), kind="forecast",
            factors=[f"ensemble P(big move {'up' if d == 1 else 'down'}) "
                     f"= {max(pu, pdn):.2f}"],
            entry_ref=float(close[t]),
            invalidation=float(invalidation),
            targets=[float(target)],
            atr=float(a)))
        last = t
    return out


def standalone_test(df: pd.DataFrame, probs: pd.DataFrame,
                    atr: np.ndarray, years: float,
                    thresholds: tuple[float, ...] = GATE_THRESHOLDS,
                    cooldown: int = ALERT_COOLDOWN,
                    fav_mult: float = FAV_MULT,
                    adv_mult: float = ADV_MULT,
                    exits: ExitConfig | None = None
                    ) -> dict:
    """Trade the standalone alerts through the v2 exit machinery.
    ``exits`` defaults to the harness default (72-bar time stop —
    the Phase-6 behaviour); a horizon test passes
    ``ExitConfig(horizon=<that horizon>)`` so the trade's clock
    matches the forecast's clock."""
    years = _years(years)
    # Materialize first (round12): dissent inside a
    # generator/set of thresholds was dropped while the
    # surviving thresholds still minted a book.
    try:
        thresholds = list(thresholds) if thresholds is not None \
            else []
    except TypeError:
        return {}
    if any(_dissent12(th) for th in thresholds):
        return {}
    if exits is not None and any(
            _dissent12(getattr(exits, attr, None))
            for attr in ("meta", "detail", "execution")):
        return {}
    _alerts12 = standalone_alerts
    _simulate12 = simulate_signal_v2
    _metrics12, _build12, _slice12 = \
        book_metrics, build_book, slice_stats
    res = {}
    seen_th: set[float] = set()
    for th in thresholds:
        if _prob(th) is not None:
            if float(th) in seen_th:
                continue
            seen_th.add(float(th))
        if _prob(th) is None or _prob(th) <= 0:
            continue
        sigs = _alerts12(df, probs, atr, th, cooldown=cooldown,
                                 fav_mult=fav_mult, adv_mult=adv_mult)
        outcomes = []
        for sig in sigs:
            o = _simulate12(df, sig, exits)
            if o is not None:
                outcomes.append(o)
        res[th] = {
            "alerts": len(sigs),
            "simulated": len(outcomes),
            "shadow": _slice12(outcomes),
            "book": _metrics12(_build12(outcomes, 0.0), years),
        }
    return res


def permutation_control(df: pd.DataFrame, probs: pd.DataFrame,
                        atr: np.ndarray, years: float,
                        threshold: float = 0.5,
                        seeds: tuple[int, ...] = (1, 2, 3),
                        cooldown: int = ALERT_COOLDOWN,
                        fav_mult: float = FAV_MULT,
                        adv_mult: float = ADV_MULT,
                        exits: ExitConfig | None = None) -> dict:
    """The null hypothesis for the standalone test, tested directly:
    permute the (P_up, P_dn) PAIRS across out-of-fold bars — the
    score distribution and the pair's joint structure survive, the
    TIMING information is destroyed — and re-run the standalone book.
    If shuffled alerts make what the real alerts make, the barrier
    geometry (2:1 at a ~35% base rate) plus the v2 exits are doing
    the work, not forecast skill."""
    if _prob(threshold) is None or _prob(threshold) <= 0 \
            or type(probs) is not pd.DataFrame \
            or probs.columns.duplicated().any() \
            or _respelled_dupes(probs.columns) \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return {"threshold": _prob(threshold), "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    try:
        seeds = list(seeds) if seeds is not None else []
    except TypeError:
        seeds = []
    if any(_dissent12(seed)
           or (type(seed) is int and seed > 10 ** 18)
           for seed in seeds):
        return {"threshold": _prob(threshold), "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    _standalone12 = standalone_test
    books, shadows = [], []
    seen_seeds: set[int] = set()
    for seed in seeds:
        if type(seed) is not int or seed < 0 \
                or seed in seen_seeds:
            continue
        # One permutation counted thrice is one control, not
        # three independent nulls.
        seen_seeds.add(seed)
        rng = np.random.default_rng(seed)
        shuffled = probs.copy()
        perm = rng.permutation(len(shuffled))
        for col in ("ens_up", "ens_dn"):
            shuffled[col] = shuffled[col].to_numpy()[perm]
        st = _standalone12(df, shuffled, atr, years,
                             thresholds=(threshold,), cooldown=cooldown,
                             fav_mult=fav_mult, adv_mult=adv_mult,
                             exits=exits)[threshold]
        books.append(st["book"])
        shadows.append(st["shadow"])
    if not books:
        return {"threshold": _prob(threshold), "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    return {
        "threshold": _prob(threshold),
        "seeds": len(books),
        "book_return_mean": float(np.mean([b["return_pct"] for b in books])),
        "book_return_min": float(np.min([b["return_pct"] for b in books])),
        "book_return_max": float(np.max([b["return_pct"] for b in books])),
        "book_pf_mean": float(np.mean([b["pf"] for b in books])),
        "shadow_avg_r_mean": float(np.mean([s["avg_r"] for s in shadows])),
    }
