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

    seen = {text} | _variants15(text)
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
    if _honest13(_compact13(key)):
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


def merge_spread_coverage(tick_spreads: pd.Series,
                          bar_spreads: pd.Series) -> pd.Series:
    """One spread per hour: tick median where measured, else the
    bar spread. Both are real measurements of the same hour; the
    tick median is the finer one and wins overlaps."""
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
        return pd.Series(dtype=float)
    merged = _clean(bar_spreads)
    tick = _clean(tick_spreads)
    if len(tick) == 0:
        return merged.sort_index()
    if len(merged) == 0:
        return tick.sort_index()
    merged.loc[tick.index] = tick
    return merged.sort_index()


def measure_friction(times, p_up, p_dn, y_up, y_dn, atr,
                     spreads: pd.Series, *,
                     threshold: float) -> dict:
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
                "hit_rate": None}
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
                "hit_rate": None}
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
    n = len(p_up)
    if th is None or times is None or not (
            len(p_dn) == len(y_up) == len(y_dn)
            == len(atr) == len(times) == n):
        return {"n_fired": 0, "n_signals": 0,
                "n_dropped_no_coverage": 0, "n_refused": 0,
                "hit_rate": None}
    threshold = th
    # A tie states no dominant direction; >= picked UP and
    # graded a direction the probabilities never made.
    fired = np.maximum(p_up, p_dn) >= threshold
    direction_up = p_up > p_dn
    hit = np.where(direction_up, y_up == 1.0, y_dn == 1.0)
    n_signals = n_refused = n_dropped = hits = 0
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
        if spread_f / atr[i] > max_ratio:
            n_refused += 1
            continue
        hits += int(hit[i])
    surviving = n_signals - n_refused
    return {
        "n_fired": int(fired.sum()),
        "n_signals": n_signals,
        "n_dropped_no_coverage": n_dropped,
        "n_refused": n_refused,
        "hit_rate": (hits / surviving) if surviving else None,
    }
