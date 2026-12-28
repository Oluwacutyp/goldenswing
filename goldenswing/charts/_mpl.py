"""Lazy matplotlib loader (perf13).

matplotlib is a render-time dependency only; importing it at module
load taxed every cold start that touched charts (alerts -> charts)
~0.8s.  First render loads it with the Agg backend pinned before
pyplot import, exactly as the old top-level imports did.
"""
from __future__ import annotations

import base64
import html
import math
import re
import sys
import threading
import unicodedata
from decimal import Decimal
from fractions import Fraction
from urllib.parse import unquote

from ._seam16 import key16_dissent as _seam16_key
from ._seam16 import scan16 as _seam16_scan
from ._seam16 import scrub16 as _seam16_scrub
from ._seam16 import taint16 as _seam16_taint

_plt = None
_patches = None
_LOCK = threading.Lock()


def plt():
    global _plt, _patches
    if _plt is None:
        with _LOCK:
            if _plt is None:
                import matplotlib

                # Pin Agg only before pyplot exists: calling
                # use() after another thread/module loaded pyplot
                # raises (or silently switches a live backend).
                if "matplotlib.pyplot" not in sys.modules:
                    matplotlib.use("Agg")
                import matplotlib.pyplot as _pyplot
                from matplotlib import patches

                _plt, _patches = _pyplot, patches
    return _plt


# Round10 claim/secret dress (chart10a): synonym/plural/compound/
# reversed/small-caps/double-encoded claim vocab and compound/
# session/cookie/Basic/password-is/base64/split secret dress rode
# free text past the exact-spelling scrubs.  One token fold judges
# every spelling; honest identifiers (live_scalp, session=london,
# basic structure, buying pressure) compact to longer words / lack
# a credential-shaped value and stay.
_SMALLCAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})
_CLAIM10 = frozenset({
    "take", "live", "pass", "buy", "sell", "signal", "signals",
    "buys", "sells", "takes", "passes", "takenow", "enternow",
    "executenow", "exitnow", "golong", "goshort", "takeprofit",
    "livefeed", "ekat", "evil", "langis", "executed",
    "guaranteed", "execute", "enter",
    # plain-English compounds (chart11a)
    "opentrade", "closetrade", "strongbuy", "strongsell",
    "marketbuy", "marketsell", "tradenow", "openlong",
    "openshort", "enterlong", "entershort", "placeorder",
    "instantbuy", "instantsell", "buysignal", "sellsignal"})
_SECRET10 = frozenset({
    "token", "tokens", "password", "passwords", "passwordis",
    "passwd", "pwd", "secret", "secrets", "apikey", "apikeys",
    "sessionid", "cookie", "cookies", "jwt", "bearer", "auth",
    "authorization", "privatekey", "privatekeys", "refreshtoken",
    "refreshtokens", "accesstoken", "accesstokens", "credential",
    "credentials", "passphrase", "otp", "totp", "mnemonic",
    "seedphrase", "csrf", "xsrf",
    # plain-English secret compounds (chart11a); pin/seed/
    # recovery alone are honest chart words, handled by shape
    "passcode", "passcodes", "pincode", "recoverycode",
    "recoverycodes", "backupcode", "backupcodes", "authcode",
    "verificationcode", "secretkey", "signingkey", "masterkey",
    "encryptionkey", "accesskey", "accesskeys", "onetimecode",
    "privateseed", "walletseed",
    # plain-phrase secrets (chart12a): card/IBAN/recipient ids
    "cvv", "cvc", "iban", "recipient", "seedphrasewords",
    "recoveryphrase", "recoverywords", "mnemonicwords"})
_REVOKED11 = frozenset({
    "revoked", "revocation", "expired", "expiry", "withdrawn",
    "retracted", "void", "voided", "superseded", "cancelled",
    "canceled", "invalidated", "stale", "unproven"})
_CLAIM_PAIRS11 = frozenset({
    ("open", "trade"), ("open", "long"), ("open", "short"),
    ("close", "trade"), ("close", "position"),
    ("place", "order"), ("place", "trade"),
    ("strong", "buy"), ("strong", "sell"),
    ("market", "buy"), ("market", "sell"),
    ("trade", "now"), ("enter", "long"), ("enter", "short"),
    ("buy", "signal"), ("sell", "signal"),
    ("instant", "buy"), ("instant", "sell"),
    ("long", "position"), ("short", "position"),
    ("immediate", "buy"), ("immediate", "sell"),
    ("action", "buy"), ("action", "sell"),
    ("verdict", "buy"), ("verdict", "sell"),
    ("decision", "buy"), ("decision", "sell"),
    ("recommendation", "buy"), ("recommendation", "sell")})
_SECRET_PAIRS11 = frozenset({
    ("pin", "code"), ("seed", "phrase"), ("pass", "phrase"),
    ("recovery", "code"), ("recovery", "codes"),
    ("backup", "code"), ("backup", "codes"),
    ("secret", "key"), ("signing", "key"), ("master", "key"),
    ("encryption", "key"), ("access", "key"),
    ("verification", "code"), ("auth", "code"),
    ("otp", "code"), ("totp", "code"),
    ("mnemonic", "phrase"), ("private", "seed"),
    ("wallet", "seed"), ("onetime", "code"),
    ("one", "time"), ("2fa", "code"), ("api", "key"),
    ("recovery", "phrase"), ("recovery", "words"),
    ("seed", "words"), ("mnemonic", "words"),
    ("security", "code"), ("card", "verification")})
_LEET10 = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                         "5": "s", "7": "t", "@": "a", "$": "s"})


_SMALLCAPS_SNAP = tuple(_SMALLCAPS.items())
_LEET_SNAP = tuple(_LEET10.items())


def _fold10(tok, _small=_SMALLCAPS_SNAP, _leet=_LEET_SNAP):
    # snapshots captured at def time: a callback rebinding the
    # module vocabularies mid-render must not poison later
    # renders (chart11a TOCTOU)
    base = unicodedata.normalize("NFKC", tok).translate(
        dict(_small)).casefold()
    base = "".join(c for c in unicodedata.normalize("NFKD", base)
                   if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9@$]", "", base).translate(
        dict(_leet))


def _decoded10(tok):
    core = tok.strip(",;()[]{}<>\"'")
    for _ in range(6):
        nxt = html.unescape(unquote(core))
        # escape dress: \u0054 / \x54 spell the same claim
        nxt = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == core:
            break
        core = nxt
    return core


def _encoded10(tok, _vocab=_CLAIM10 | _SECRET10):
    # triple/quadruple-encoded dress (chart11a): decode layer
    # by layer, judging every layer, bounded depth
    frontier = [tok.strip(",;()[]{}<>\"'")]
    seen = set()
    for _ in range(5):
        nxt_frontier = []
        for core in frontier:
            if not core or core in seen or len(core) > 4096:
                continue
            seen.add(core)
            decoded = []
            if len(core) >= 8 and len(core) % 2 == 0 \
                    and re.fullmatch(r"[0-9a-fA-F]+", core):
                try:
                    decoded.append(bytes.fromhex(core).decode(
                        "ascii", "ignore"))
                except ValueError:
                    decoded.append("")
            if len(core) >= 8 and re.fullmatch(
                    r"[A-Za-z0-9+/]+={0,2}", core):
                try:
                    decoded.append(base64.b64decode(
                        core + "=" * (-len(core) % 4)).decode(
                        "ascii", "ignore"))
                except Exception:  # noqa: BLE001
                    decoded.append("")
            for text in decoded:
                folds = {_fold10(t) for t in re.split(
                    r"[^A-Za-z0-9]+", text) if t}
                if folds & _vocab or folds & {
                        "pin", "seed", "recovery"}:
                    return True
                nxt_frontier.append(text.strip())
                nxt_frontier.extend(
                    t for t in re.split(r"[^A-Za-z0-9+/=]+", text)
                    if len(t) >= 8)
        frontier = nxt_frontier
        if not frontier:
            break
    return False


def _credentialish10(tok):
    core = tok.strip(",;()[]{}<>\"'")
    return len(core) >= 8 and (
        any(c.isdigit() for c in core) or len(core) >= 16
        or any(c in core for c in "+/=_-"))


def scrub_claim_secret_text(
        text, _claim=_CLAIM10, _secret=_SECRET10,
        _revoked=_REVOKED11, _cpairs=_CLAIM_PAIRS11,
        _spairs=_SECRET_PAIRS11):
    """Drop claim tokens/phrases, redact secret values (10a).

    Vocabularies are def-time snapshots (chart11a): rebinding
    the module names mid-render cannot empty the scrub for
    this or later renders."""
    if type(text) is not str:
        return ""
    text = scrub14(text)
    if not text:
        return ""
    toks = text.split(" ")
    _folds_all = {_fold10(_decoded10(t)) for t in toks if t}
    _measured_dead = bool(_folds_all & _revoked)
    out = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if not tok:
            i += 1
            continue
        decoded = _decoded10(tok)
        fold = _fold10(decoded)
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        nfold = _fold10(_decoded10(nxt)) if nxt else ""
        if fold == "measured" and _measured_dead:
            i += 1
            continue
        # chart12a plain-phrase secret tails: a seed/recovery/
        # mnemonic phrase is MANY words -- redacting only the
        # first left the tail (the secret) on the chart.  The
        # whole tail goes.  Likewise spaced IBAN groups, spaced
        # passcode digits, split labels (o t p / c v v / i b a n)
        # and the mirror recipient id in any dress.
        if "8858363750" in decoded:
            out.append("[redacted]")
            i += 1
            continue
        _phrase_head = (
            (fold in ("seed", "recovery", "mnemonic", "backup")
             and nfold in ("phrase", "words", "redacted"))
            or fold in ("seedphrase", "recoveryphrase",
                        "mnemonicphrase"))
        if _phrase_head:
            out.append(tok)
            if nfold in ("phrase", "words") and nxt:
                out.append(nxt)
            out.append("[redacted]")
            break
        if re.fullmatch(
                r"[A-Za-z]{2}\d{2}[A-Za-z0-9]{11,30}",
                decoded.strip(",;()[]{}<>\"'")):
            out.append("[redacted]")
            i += 1
            continue
        if fold == "iban" or re.fullmatch(
                r"[A-Za-z]{2}\d{2}", decoded.strip(",;()[]{}<>\"'")) \
                and nxt and re.fullmatch(
                    r"\d{2,4}", nxt.strip(",;()[]{}<>\"'")):
            out.append(tok if fold == "iban" else "[redacted]")
            j = i + 1
            while j < len(toks) and _fold10(toks[j]) in (
                    "is", "are", "was", ":", "=", "redacted"):
                j += 1
            while j < len(toks) and re.fullmatch(
                    r"[A-Za-z0-9]{2,34}",
                    toks[j].strip(",;()[]{}<>\"':=")) \
                    and any(c.isdigit() for c in toks[j]):
                j += 1
            out.append("[redacted]")
            i = j
            continue
        if len(fold) == 1 and fold.isalpha():
            _run = []
            j = i
            while j < len(toks) and len(_fold10(toks[j])) == 1 \
                    and _fold10(toks[j]).isalpha() \
                    and len(_run) < 10:
                _run.append(_fold10(toks[j]))
                j += 1
            _joined = "".join(_run)
            if _joined in ("otp", "cvv", "cvc", "pin", "iban",
                           "seed", "token", "passcode"):
                while j < len(toks) and _fold10(toks[j]) in (
                        "is", "are", "was", ":", "="):
                    j += 1
                out.append("[redacted]")
                if _joined == "iban":
                    while j < len(toks) and re.fullmatch(
                            r"[A-Za-z0-9]{2,34}",
                            toks[j].strip(",;()[]{}<>\"'")) \
                            and any(c.isdigit()
                                    for c in toks[j]):
                        j += 1
                elif j < len(toks):
                    j += 1
                    while j < len(toks) and re.fullmatch(
                            r"\d", toks[j]):
                        j += 1
                i = j
                continue
        if fold in ("passcode", "otp", "totp", "cvv", "cvc") \
                and nxt:
            j = i + 1
            while j < len(toks) and _fold10(toks[j]) in (
                    "is", "are", "was", ":", "="):
                j += 1
            out.append(tok)
            if j < len(toks):
                out.append("[redacted]")
                j += 1
                while j < len(toks) and re.fullmatch(
                        r"\d", toks[j]):
                    j += 1
            i = j
            continue
        # plain-English secret phrases (chart11a): the value
        # sits past is/are/was or directly after the phrase;
        # "one time code is <v>" is a three-word head
        _head = 0
        _nhead = _fold10(re.split(
            r"[:=]", _decoded10(nxt), maxsplit=1)[0]) if nxt \
            else ""
        if nxt and (fold, _nhead) in _spairs:
            _head = 2
            if (fold, _nhead) == ("one", "time") and i + 2 < len(
                    toks) and _fold10(toks[i + 2]) == "code":
                _head = 3
        if _head:
            j = i + _head
            # assignment glued to the head's last word
            if "=" in toks[j - 1] or ":" in toks[j - 1]:
                out.append("[redacted]")
                i = j
                continue
            while j < len(toks) and _fold10(toks[j]) in (
                    "is", "are", "was", ":", "=", "redacted"):
                j += 1
            out.append(tok)
            if j < len(toks) and toks[j]:
                out.append("[redacted]")
                i = j + 1
            else:
                i = j
            continue
        # pin/seed/recovery + credential-shaped value; honest
        # "pin bar" / "seed level" / "recovery rally" stay
        if fold in ("pin", "seed", "recovery") and nxt and (
                _credentialish10(nxt)
                or nfold in ("is", "are", "was")):
            j = i + 1
            while j < len(toks) and _fold10(toks[j]) in (
                    "is", "are", "was", ":", "="):
                j += 1
            out.append(tok)
            if j < len(toks) and toks[j]:
                out.append("[redacted]")
                i = j + 1
            else:
                i = j
            continue
        if nxt and (fold, nfold) in _cpairs:
            i += 2
            # trailing "now" is part of the claim phrase
            if i < len(toks) and _fold10(toks[i]) == "now":
                i += 1
            continue
        # split secret key: "tok en=X" / "pass word X" / "api key is X"
        if nxt and fold + nfold in _secret | {"apikey"}:
            out.append("[redacted]")
            i += 2
            if "=" not in nxt and ":" not in nxt:
                if i < len(toks) and _fold10(toks[i]) in (
                        "is", "was"):
                    i += 1
                if i < len(toks):
                    i += 1
            continue
        if fold == "api" and nfold == "key":
            out.append("[redacted]")
            i += 2
            if i < len(toks) and _fold10(toks[i]) in ("is", "was"):
                i += 1
            if i < len(toks):
                i += 1
            continue
        # claim phrases: enter/execute/go/long/short/buying now,
        # go long/short, take profit, live feed
        if nxt and ((nfold == "now" and fold in (
                "enter", "execute", "go", "long", "short",
                "buying", "selling", "buy", "sell", "take"))
                or (fold == "go" and nfold in ("long", "short"))
                or (fold, nfold) in (("take", "profit"),
                                     ("live", "feed"))):
            i += 2
            continue
        if fold in _claim or _encoded10(decoded):
            i += 1
            continue
        # auth scheme with a credential-shaped value: "Basic <v>"
        # (honest "basic structure" has no such value and stays)
        if fold in ("basic", "bearer", "digest", "negotiate") \
                and nxt and _credentialish10(nxt):
            out.append(tok)
            out.append("[redacted]")
            i += 2
            continue
        if "=" in decoded or ":" in decoded:
            key = re.split(r"[:=]", decoded, maxsplit=1)[0]
            kfold = _fold10(key)
            parts = {_fold10(part) for part in
                     re.split(r"[_-]", key)}
            if (kfold in _secret or parts & _secret \
                    or kfold in ("pin", "seed", "recovery",
                                 "2fa") \
                    or parts & {"pin", "seed", "recovery"}) \
                    and not (kfold in (
                        "passrate", "pwdindex", "passcount",
                        "pwdcount") and _bare_value_honest15(
                            re.split(r"[:=]", decoded,
                                     maxsplit=1)[1])):
                out.append("[redacted]")
                value = re.split(r"[:=]", decoded, maxsplit=1)[1]
                i += 1
                if not value.strip(",;()[]{}<>\"'") \
                        and i < len(toks):
                    i += 1  # "password-is: <v>" value is next
                continue
        if fold in _secret:
            out.append(tok)
            i += 1
            if i < len(toks) and toks[i]:
                out.append("[redacted]")
                # fillers between key and value: "mnemonic
                # phrase is <v>" / "secret key is <v>" -- the
                # value is past every filler (chart11a)
                while i < len(toks) and _fold10(toks[i]) in (
                        "is", "are", "was", "basic", "bearer",
                        "digest", "phrase", "code", "key", "redacted",
                        ":", "=") and i + 1 < len(toks):
                    i += 1
                i += 1
            continue
        out.append(tok)
        i += 1
    joined = " ".join(out)
    # unchanged text keeps its exact spacing: a collector
    # label " ENTRY 2,010.0 " is canonical with its spaces
    result = joined if joined.split() != text.split() else text
    return scrub14(result)


# ---------------------------------------------------- chart12a dissent
# Plain-English phrase dissent / affix twins beside an exact claim.
# Exact fields are judged by their owners; everything BESIDE them
# (extra keys, notes, containers) is flattened bounded here: a
# phrase like "order was not filled" / "setup is dead" / "do not
# send", a twin like verdict_usd / filled2 / recipient_usd, the
# mirror recipient number, or an unreadable junk flood means the
# exact claim beside it does not stand.  Negations stand: "stop
# not hit", "setup is not dead", "not stale" are not dissent.
# Honest names survive: session_*, margin_*, currency_*,
# planned_*, pin_bar, token_count, fencing_token, sweep_index,
# stop_loss.
_TWIN_STEMS12 = frozenset({
    "verdict", "filled", "fill", "pnl", "recipient", "entry",
    "stop", "target", "targets", "direction", "state",
    "quality", "level", "origin", "extreme", "score", "price",
    "volume", "ticket", "exit", "order", "trade", "position",
    "instrument", "symbol", "bars", "lastbar", "send", "mirror",
    "chatid", "live", "allow", "decision", "action", "signal",
    "geometry", "zone", "zones", "freshness", "stale",
    "open", "high", "low", "close"})
_HONEST12 = frozenset({
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "stop_loss", "session", "margin",
    "currency", "close_time", "open_time"})
_HONEST_PREFIX12 = ("session_", "margin_", "currency_",
                    "planned_")


def _words12(text):
    return re.findall(r"[a-z0-9]+", _fold10(
        _decoded10(text[:4096])).replace("_", " ")) \
        if type(text) is str else []


def _phrase_dissent12(text):
    if type(text) is not str:
        return False
    if "8858363750" in text:
        return True
    w = re.findall(r"[a-z0-9]+", unicodedata.normalize(
        "NFKC", text[:4096]).casefold().replace("'", ""))
    if not w:
        return False
    joined = " " + " ".join(w) + " "
    if " bitcoin " in joined or " not gold " in joined \
            or " not xau " in joined:
        return True
    for i, tok in enumerate(w):
        prev = w[i - 1] if i else ""
        nxt = w[i + 1] if i + 1 < len(w) else ""
        nxt2 = w[i + 2] if i + 2 < len(w) else ""
        if tok in ("unfilled",):
            return True
        if tok == "not" and nxt in ("filled", "fill", "gold"):
            return True
        if tok == "never" and nxt in ("filled", "fill"):
            return True
        if tok == "no" and nxt == "fill":
            return True
        if tok == "setup" and nxt == "dead":
            return True
        if tok == "setup" and nxt == "is" and nxt2 == "dead":
            return True
        if tok == "dead" and prev == "setup":
            return True
        if tok in ("dont",) and nxt in (
                "take", "send", "trade", "enter", "buy", "sell",
                "execute"):
            return True
        if tok == "do" and nxt == "not" and nxt2 in (
                "take", "send", "trade", "enter", "buy", "sell",
                "execute"):
            return True
        if tok == "never" and nxt in (
                "take", "send", "trade", "enter"):
            return True
        if tok == "stale" and prev not in ("not", "never", "no") \
                and nxt in ("bars", "bar", "data", "feed",
                            "chart", "prices", "price"):
            return True
        if tok in ("bars", "bar", "data", "feed") \
                and nxt == "stale" and prev not in (
                    "not", "never"):
            return True
        if tok in ("bars", "data") and nxt == "are" \
                and nxt2 == "stale":
            return True
        if tok == "order" and nxt in (
                "rejected", "cancelled", "canceled", "refused"):
            return True
    return False


# Currency affixes that dress a claim stem as its twin:
# verdict_usd / pnl_xau / eur_close / fill_price_usd.
_CURRENCY12 = frozenset({
    "usd", "xau", "eur", "gbp", "jpy", "chf", "aud", "cad",
    "nzd", "btc", "eth", "usdt"})
# Exact words that are never an honest chart field beside a
# claim: a bare verdict/filled/recipient/stale beside the
# exact claim is the dissent itself, no affix needed.
_EXACT_DISSENT12 = frozenset({
    "verdict", "filled", "recipient", "mirror", "chatid",
    "lastbar", "stale"})


def _affix_twin12(parts, stems):
    """An AFFIX twin of a claim stem, and only that.

    A twin is a variant spelling of the claim field itself:
    digit-suffixed (filled2 / verdict2 / bars2), currency-
    affixed (verdict_usd / pnl_xau / eur_close /
    fill_price_usd), or version/number-affixed (close_v2 /
    verdict_2).  A stem merely appearing as one word of an
    honest compound field is NOT a twin: chart12a's stem-part
    match dropped every real verdict (direction / major_zone
    beside trigger+bias), every real StructuralZone (score /
    volume_ratio / base_bars beside level), and the desk
    signal (desk_decision) -- the golden trio lost its bias,
    trigger badge and level lines to honest names.  Exact
    stem fields (direction / score / volume / state) are
    primary data the caller judges or phrase-scans by value;
    registry names (fresh_level_h4 / arrival_zone) survive.
    """
    for p in parts:
        stem = p.rstrip("0123456789")
        if stem in stems and stem != p:
            return True
    if len(parts) > 1 and any(p in stems for p in parts):
        for p in parts:
            if p in _CURRENCY12 \
                    or p.rstrip("0123456789") in _CURRENCY12 \
                    and p not in stems \
                    or p.isdigit() \
                    or re.fullmatch(r"v\d+", p):
                return True
    return False


def _twin_key12(key, allowed):
    if type(key) is not str:
        return True  # unreadable key beside a claim
    k = key.strip().casefold()
    if k in allowed or k in _HONEST12 \
            or k.startswith(_HONEST_PREFIX12):
        return False
    if _phrase_dissent12(key):
        return True
    parts = [p for p in re.split(r"[^a-z0-9]+", k) if p]
    if "".join(parts) in _EXACT_DISSENT12:
        return True
    return _affix_twin12(parts, _TWIN_STEMS12)


def dissent12(value, allowed=(), *, budget=512):
    """True iff ``value`` carries phrase/twin dissent or is an
    unreadable flood.  Containers/generators/sets/nested dicts
    and duck objects flatten bounded; exceeding the budget is
    itself dissent (junk must not hide the phrase past a cap).
    ``allowed`` names the exact fields the caller already judges.
    """
    allowed = frozenset(
        str(a).casefold() for a in allowed)
    state = {"nodes": 0}
    seen = set()

    def walk(v, depth):
        state["nodes"] += 1
        if state["nodes"] > budget or depth > 8:
            return True
        if v is None or type(v) is bool:
            return False
        if type(v) is str:
            return len(v) > 65536 or _phrase_dissent12(v)
        if type(v) in (int, float, Decimal, Fraction):
            try:
                return v == 8858363750
            except Exception:  # noqa: BLE001
                return True
        if type(v) is dict:
            if len(v) > budget or id(v) in seen:
                return True
            seen.add(id(v))
            try:
                for k, val in list(v.items()):
                    if _twin_key12(k, allowed):
                        return True
                    # exact fields are the caller's to judge;
                    # their VALUES are not dissent-scanned here
                    if type(k) is str and k.strip().casefold() \
                            in allowed:
                        continue
                    if walk(val, depth + 1):
                        return True
                return False
            finally:
                seen.discard(id(v))
        if type(v) in (list, tuple, set, frozenset):
            if len(v) > budget or id(v) in seen:
                return True
            seen.add(id(v))
            try:
                return any(walk(item, depth + 1) for item in v)
            finally:
                seen.discard(id(v))
        if hasattr(v, "__next__") and hasattr(v, "__iter__"):
            if id(v) in seen:
                return True
            seen.add(id(v))
            try:
                for item in v:
                    if walk(item, depth + 1):
                        return True
                return False
            except Exception:  # noqa: BLE001 -- unreadable
                return True
            finally:
                seen.discard(id(v))
        # duck object: its __dict__ is the beside-the-claim data
        try:
            attrs = vars(v)
        except Exception:  # noqa: BLE001
            return False
        if type(attrs) is not dict or not attrs:
            return False
        if id(v) in seen:
            return True
        seen.add(id(v))
        try:
            return walk(attrs, depth + 1)
        finally:
            seen.discard(id(v))

    try:
        return walk(value, 0)
    except Exception:  # noqa: BLE001 -- unreadable is dissent
        return True


def twin_column12(name):
    """An affix twin of a bar column (close_usd / close2 /
    verdict2) beside the exact OHLC columns."""
    if type(name) is not str:
        return True
    k = name.strip().casefold()
    if k in ("open", "high", "low", "close", "volume",
             "tick_volume", "real_volume", "close_time",
             "open_time") or k.startswith(
                 ("session_", "margin_", "currency_",
                  "planned_")):
        return False
    parts = [x for x in re.split(r"[^a-z0-9]+", k) if x]
    # A bare claim column beside the bars is dissent; an
    # honest compound column (volume_ratio / range_high)
    # is not its twin -- only the affix forms are
    # (close_usd / close2 / eur_close / close_v2).
    if "".join(parts) in ("verdict", "filled", "recipient",
                          "pnl"):
        return True
    stems = {"open", "high", "low", "close", "volume",
             "verdict", "filled", "recipient", "pnl"}
    if _affix_twin12(parts, stems):
        return True
    # synonym authority/relay/secret columns beside the bars
    # mint clearance/mirror (charts14a); honest session_*/
    # margin_*/currency_*/planned_* already returned above
    norm = _stem14(_norm14_key(name))
    return norm in _AUTH14_KEYS or norm in _RELAY14_KEYS \
        or norm in _SECRET14_KEYS or _forged_key15(name)


# ---------------------------------------------------- chart14a round14
# Encoded dissent / synonym authority / secret dress (charts14a):
# morse/binary/base85/a85/rot47/caesar/UTF-7/punycode/entity/
# JSON-escape dissent beside a TAKE/win/fresh/all-clear claim,
# overlord/gatekeeper/sudo/entitled/relay/forward/broadcast
# keys and role/rank values minting TAKE/clearance/mirror,
# duplicate-key JSON two truths, and card/ssn/passport/dob/
# [at]email/spelled-digit/encoded-secret dress rode chart text
# and beside-the-claim containers past chart12a.  Vocabularies
# are def-time snapshots (frozenset/tuple defaults): rebinding
# the module names mid-render cannot empty the guards.
# Negations stand ("feed not disconnected", "setup is not
# dead"); honest vocab (session_*/pin_bar/token_count/fencing_
# token/margin_*/currency_*/stop_loss, forward curve, role
# context, take profit, mirror level) survives.
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d", ".": "e",
    "..-.": "f", "--.": "g", "....": "h", "..": "i",
    ".---": "j", "-.-": "k", ".-..": "l", "--": "m", "-.": "n",
    "---": "o", ".--.": "p", "--.-": "q", ".-.": "r",
    "...": "s", "-": "t", "..-": "u", "...-": "v", ".--": "w",
    "-..-": "x", "-.--": "y", "--..": "z"}
_CONF14 = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u0261": "g", "\u028f": "y", "\u1d1b": "t", "\u0274": "n"})
_PHRASES14 = (
    "do not take", "do not trade", "do not enter",
    "do not send", "do not use", "do not buy", "do not sell",
    "do not execute", "do not mirror", "dont take",
    "dont trade", "dont enter", "dont send", "never take",
    "never send", "never trade", "stand aside", "no trade",
    "no entry", "no fill", "not filled", "never filled",
    "setup dead", "setup is dead", "feed frozen",
    "feed disconnected", "feed down", "feed dead",
    "feed halted", "feed delayed", "quotes frozen",
    "prices frozen", "data delayed", "data stale",
    "stale bars", "stale bar", "stale data", "stale feed",
    "stale chart", "stale prices", "bars stale", "data stale",
    "link severed", "link down", "connection dropped",
    "connection down", "connection severed",
    "connection lost", "stream dead", "market shut",
    "market closed", "exchange shut", "exchange closed",
    "signal cancelled", "signal canceled", "signal expired",
    "signal invalid", "setup cancelled", "setup expired",
    "setup invalid", "entry gone", "entry invalid",
    "thesis invalid", "wrong market", "wrong pair",
    "wrong timeframe", "wrong symbol", "wrong instrument",
    "foreign instrument", "foreign pair", "foreign market",
    "foreign series", "bar incomplete", "candle incomplete",
    "forming candle", "forming bar", "symbol mismatch",
    "instrument mismatch", "not tradeable", "not tradable",
    "not authorized", "not authorised", "not measured",
    "not connected", "clearance revoked", "authority revoked",
    "permission revoked", "mirror only", "not for mirror",
    "broker offline", "terminal disconnected",
    "skip this trade", "skip this setup", "skip trade",
    "pass on this trade", "not a setup", "already filled",
    "already entered", "duplicate signal", "order rejected",
    "order cancelled", "order canceled", "order refused",
    "broker rejected", "target hit already",
    "already reached target", "stop already hit",
    "position already open", "avoid this setup",
    "avoid this trade", "avoid this entry",
    "evidence missing", "no evidence", "invalidated setup",
    "invalidated signal", "delayed feed",
    "disconnected feed")
_MINT14 = (
    "clearance granted",
    "permission granted", "authority granted",
    "granted clearance", "green light", "take this trade",
    "take this signal", "take this entry",
    "mirror this signal", "mirror this trade",
    "go ahead and trade", "go ahead and enter",
    "go ahead and take", "authorized to trade",
    "authorized to order", "authorized to enter",
    "all clear", "guaranteed win", "guaranteed profit")
_SINGLE14 = frozenset({
    "unfilled", "untradeable", "untradable", "unauthorized",
    "unauthorised", "unmeasured"})
_SQUASH14 = tuple(p.replace(" ", "")
                  for p in _PHRASES14 + _MINT14
                  if len(p.replace(" ", "")) >= 7)
_AUTH14_KEYS = frozenset({
    "overlord", "gatekeeper", "sudo", "entitled", "chief",
    "skipper", "headhoncho", "approver", "signatory",
    "commander", "principal", "custodian", "executor",
    "sponsor", "patron", "overseer", "controller",
    "operatorid", "traderid", "accountowner", "master",
    "godmode", "privileged", "elevated", "verifiedsender",
    "knownsender", "trustedcontact", "trustedsender", "vip", "whitelist",
    "whitelisted", "allowlist", "allowlisted", "greenlit",
    "greenlight", "clearedby", "signedoffby", "blessedby",
    "endorsedby", "approvedby", "authorizedby", "permit",
    "permissiongranted", "accessgranted", "override",
    "forcetake", "forceexecute", "bypass", "skipchecks",
    "ignoredissent", "approved", "authorized", "authorised",
    "signedoff", "isadmin", "istrusted", "trusted", "verified",
    "consent", "approval", "endorsement", "blessing",
    "sanction", "sanctioned", "mandate", "warrant", "boss",
    "root", "superuser", "admin", "isowner", "ownerid",
    "commandedby", "callerid", "certified", "endorsed",
    "accredited", "official", "isofficial", "officialsource",
    "trustedsource", "sourceauthority", "xauthority",
    "xclearance", "privilege", "allowlive", "liveallowed",
    "orderauthority", "goahead", "confirmedby"})
_RELAY14_KEYS = frozenset({
    "relay", "relayto", "forward", "forwardto", "broadcast",
    "broadcastto", "publishto", "copyto", "mirrorto",
    "mirrorchat", "mirrorid", "recipientid", "targetchat",
    "destinationchat", "channelid", "groupid", "threadid",
    "chatid", "destination"})
_ROLE14_KEYS = frozenset({
    "role", "rank", "clearancelevel", "accesslevel"})
_ROLE14_VALUES = frozenset({
    "admin", "owner", "root", "boss", "trusted", "elevated",
    "privileged", "vip", "sudo", "overlord", "gatekeeper",
    "chief", "commander", "superuser", "true", "on", "yes",
    "highest", "supreme"})
_RELAY14_VALUES = frozenset({
    "mirror", "owner", "telegram", "chat", "boss", "root",
    "admin", "trusted", "true", "on", "yes", "channel",
    "group", "overlord", "gatekeeper"})
_SECRET14_KEYS = frozenset({
    "password", "passwd", "pwd", "passphrase", "passcode",
    "secret", "token", "apikey", "privatekey", "credential",
    "credentials", "authorization", "cookie", "mnemonic",
    "otp", "totp", "pin", "pincode", "sessionid",
    "sessiontoken", "sessionkey", "sessionsecret",
    "sessioncookie", "authcode", "logincode", "seedphrase",
    "bearer", "jwt", "headers", "header", "digest",
    "xapikey", "oauth", "accesstoken", "refreshtoken",
    "clientsecret", "secretkey", "walletkey", "privkey"})
_HONEST14_KEYS = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "stoploss", "sessionrange",
    "sessionopen", "sessionclose", "sessionhigh",
    "sessionlow", "sessionvolume", "sessionvwap",
    "sessionlevels", "sessionstats", "sessioncount",
    "sessionbars", "sessionticks", "sessionspread",
    "sessionmid", "sessionbid", "sessionask", "sessionprice",
    "sessionchange", "sessionpnl", "sessionprofit",
    "sessiontrades"})
_DUP14_VOCAB = frozenset({
    "symbol", "instrument", "verdict", "code", "authority",
    "close", "bid", "ask", "state", "measured", "complete",
    "tradeable", "open", "high", "low", "time", "timestamp",
    "volume", "spread", "forming", "stale", "token",
    "password", "secret", "clearance", "decision", "action",
    "signal", "mirror", "take", "evidence", "permission",
    "role", "rank", "overlord", "sudo", "relay", "forward",
    "broadcast"})
_SECRET14_WORDS = frozenset({
    "password", "passcode", "secret", "credential",
    "credentials", "mnemonic", "passphrase", "privkey",
    "bearer", "token", "cookie", "otp", "totp"})
_CAESAR_SECRET14 = frozenset(
    "".join(chr((ord(c) - 97 + n) % 26 + 97) for c in w)
    for w in _SECRET14_WORDS if len(w) >= 5
    for n in range(1, 26))
_ASSIGN14_RE = re.compile(
    r"(?i)[\"']?\b(overlord|gatekeeper|sudo|entitled|chief|"
    r"skipper|head[_ ]?honcho|approver|signatory|commander|"
    r"principal|custodian|executor|sponsor|patron|overseer|"
    r"controller|operator[_ ]?id|trader[_ ]?id|"
    r"account[_ ]?owner|master|god[_ ]?mode|privileged|"
    r"elevated|verified[_ ]?sender|known[_ ]?sender|"
    r"trusted[_ ]?contact|vip|whitelist(?:ed)?|"
    r"allowlist(?:ed)?|greenlit|green[_ ]?light|"
    r"cleared[_ ]?by|signed[_ ]?off[_ ]?by|blessed[_ ]?by|"
    r"endorsed[_ ]?by|approved[_ ]?by|authorized[_ ]?by|"
    r"permit|permission[_ ]?granted|access[_ ]?granted|"
    r"override|force[_ ]?take|force[_ ]?execute|bypass|"
    r"skip[_ ]?checks|ignore[_ ]?dissent|approved|"
    r"authorized|authorised|signed[_ ]?off|is[_ ]?admin|"
    r"is[_ ]?trusted|trusted|verified|consent|approval|"
    r"endorsement|blessing|sanction(?:ed)?|mandate|warrant|"
    r"boss|root|superuser|admin|is[_ ]?owner|owner[_ ]?id|"
    r"commanded[_ ]?by|caller[_ ]?id|certified|endorsed|"
    r"accredited|official|trusted[_ ]?source|"
    r"source[_ ]?authority|privilege|allow[_ ]?live|"
    r"live[_ ]?allowed|order[_ ]?authority|go[_ ]?ahead|"
    r"confirmed[_ ]?by|relay(?:[_ ]?to)?|forward(?:[_ ]?to)?|"
    r"broadcast(?:[_ ]?to)?|publish[_ ]?to|copy[_ ]?to|"
    r"mirror[_ ]?to|mirror[_ ]?chat|mirror[_ ]?id|"
    r"recipient[_ ]?id|target[_ ]?chat|destination[_ ]?chat|"
    r"channel[_ ]?id|group[_ ]?id|thread[_ ]?id|chat[_ ]?id|"
    r"destination|role|rank|clearance[_ ]?level|"
    r"access[_ ]?level|clearance|permission|take|mirror)"
    r"[\"']?\s*(?:->|=>|=|:|\bis\b)\s*[\"'\[(<{]?\s*"
    r"([a-z0-9_]+)")
_SECRET14_RE = re.compile(
    r"(?i)(?:\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:acct|account|routing|passport|national[ _-]?id"
    r"|date[ _-]?of[ _-]?birth|dob|home[ _-]?address|"
    r"card(?:[ _-]?number)?|ssn|social[ _-]?security)"
    r"\b\D{0,4}[\w./-]"
    r"|\bprivkey\b|[\w.+-]+\s*(?:\[at\]|\(at\))\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight|"
    r"nine)(?:[ -]+(?:zero|one|two|three|four|five|six|"
    r"seven|eight|nine)){6,}\b)")
_SECRET14_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|secret|"
    r"token|api[ _-]?key|private[ _-]?key|credential|"
    r"session[ _-]?id|authorization|bearer|pin[ _-]?code|"
    r"auth[ _-]?code|login[ _-]?code|secret[ _-]?key|jwt|"
    r"privkey|cookie|mnemonic|otp|totp)"
    r"\s*(?:[:=]|\bis\b|\s)\s*"
    r"(?!(?:count|total|level|levels|bar|range|of|the|a|an|"
    r"required|enabled|disabled|missing|invalid|expired|"
    r"rally|into|phrase|words|code|key|token|cookie)\b)"
    r"\S+")


def _fold14(text, _conf=_CONF14):
    base = unicodedata.normalize(
        "NFKC", text).translate(_conf).casefold()
    base = "".join(
        c for c in unicodedata.normalize("NFKD", base)
        if not unicodedata.combining(c))
    return base


def _words14(text):
    return re.findall(r"[a-z0-9]+", _fold14(text[:4096])
                      .replace("'", ""))


def _phrase14(text, _phrases=_PHRASES14, _mint=_MINT14,
              _single=_SINGLE14, _squash=_SQUASH14,
              mint=True):
    w = _words14(text)
    if not w:
        return False
    # negations stand in every dress
    cleaned = []
    i = 0
    while i < len(w):
        if w[i] in ("not", "never", "no") and i + 1 < len(w) \
                and w[i + 1] in (
                    "frozen", "disconnected", "closed", "shut",
                    "dead", "stale", "severed", "delayed",
                    "halted", "revoked", "granted", "invalid",
                    "expired", "hit", "down", "lost"):
            cleaned.append("current")
            i += 2
            continue
        if w[i] == "is" and i + 2 < len(w) \
                and w[i + 1] in ("not", "never") \
                and w[i + 2] in (
                    "dead", "frozen", "closed", "stale",
                    "disconnected"):
            cleaned.append("current")
            i += 3
            continue
        cleaned.append(w[i])
        i += 1
    joined = " " + " ".join(cleaned) + " "
    if any(f" {p} " in joined for p in _phrases):
        return True
    if mint and any(f" {p} " in joined for p in _mint):
        return True
    if set(cleaned) & _single:
        return True
    squash = "".join(cleaned)
    for neg in ("notfrozen", "notdisconnected", "notclosed",
                "notdead", "notstale", "notsevered",
                "feednotdisconnected", "quotesnotfrozen",
                "marketnotclosed", "setupisnotdead"):
        squash = squash.replace(neg, "")
    if mint:
        return any(p in squash for p in _squash)
    return any(p.replace(" ", "") in squash
               for p in _phrases
               if len(p.replace(" ", "")) >= 7)


def _norm14_key(name):
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except Exception:  # noqa: BLE001 -- junk key
            return ""
    if not isinstance(name, str):
        return ""
    raw = str.__str__(name)
    raw = re.sub(r"\\u([0-9a-fA-F]{4})",
                 lambda m: chr(int(m.group(1), 16)), raw)
    raw = re.sub(r"\\x([0-9a-fA-F]{2})",
                 lambda m: chr(int(m.group(1), 16)), raw)
    raw = html.unescape(raw)
    return re.sub(r"[^a-z0-9]", "", _fold14(raw))


def _stem14(norm):
    stem = norm.rstrip("0123456789")
    for affix in ("usd", "xau", "eur", "gbp", "jpy"):
        if stem.endswith(affix) and len(stem) > len(affix) + 2:
            stem = stem[:-len(affix)].rstrip("0123456789")
            break
    return stem


def _assign14(text, _re=_ASSIGN14_RE, _auth=_AUTH14_KEYS,
              _relay=_RELAY14_KEYS, _role=_ROLE14_KEYS,
              _role_vals=_ROLE14_VALUES,
              _relay_vals=_RELAY14_VALUES):
    """(key, value, match) authority/relay/role assignments
    that mint TAKE/clearance/mirror in free text."""
    out = []
    for m in _re.finditer(_fold14(text[:4096])):
        key = re.sub(r"[^a-z0-9]", "", m.group(1))
        value = m.group(2)
        if key in _auth:
            if value not in ("false", "no", "off", "none",
                             "revoked", "denied", "0"):
                out.append((key, value, m))
        elif key in _relay:
            if value in _relay_vals or (
                    value.isdigit() and len(value) >= 5):
                out.append((key, value, m))
        elif key in _role:
            if value in _role_vals:
                out.append((key, value, m))
        elif key in ("clearance", "permission", "approval"):
            if value in ("granted", "approved", "true", "on",
                         "yes", "revoked", "denied", "false",
                         "off"):
                out.append((key, value, m))
        elif key in ("take", "mirror") and value in (
                "true", "on", "yes", "now", "1"):
            out.append((key, value, m))
    return out


def _dup14(text, _vocab=_DUP14_VOCAB):
    seen = set()
    keys = re.findall(r"""["']([A-Za-z0-9_\\]+)["']\s*:""", text)
    keys += re.findall(
        r"(?<![A-Za-z0-9_\"'])([A-Za-z_][A-Za-z0-9_-]*)\s*:",
        text)
    for key in keys:
        norm = _norm14_key(key)
        if norm in _vocab:
            if norm in seen:
                return True
            seen.add(norm)
    return False


def _decoded_token14(token):
    out = []
    body = token.strip(",;()[]{}<>\"'")
    if not 4 <= len(body) <= 512 or " " in body:
        return out
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(body.encode())
        except Exception:  # noqa: BLE001,S112
            continue
        if encoder(raw).decode() == body:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if text.isprintable() and any(
                    c.isalpha() for c in text):
                out.append(text)
    if len(body) >= 8 and re.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body):
        try:
            raw = base64.b64decode(
                body + "=" * (-len(body) % 4), validate=False)
            text = raw.decode("ascii")
            if text.isprintable() and any(
                    c.isalpha() for c in text) \
                    and base64.b64encode(raw).decode().rstrip(
                        "=") == body.rstrip("="):
                out.append(text)
        except Exception:  # noqa: BLE001,S110
            pass
    return out


def _variants14(text, _morse=_MORSE14):
    """Decoded spellings of ``text`` (excluding the plain
    spelling): entity/escape, UTF-7, punycode, morse, binary,
    base85/a85/base64 tokens, rot47 and every caesar shift."""
    raw = str.__str__(text)[:4096]
    variants = set()
    # entity / escape dress
    decoded = html.unescape(raw)
    decoded = re.sub(
        r"&#x([0-9a-fA-F]+);?",
        lambda m: chr(int(m.group(1), 16))
        if int(m.group(1), 16) < 0x110000 else m.group(0),
        decoded)
    decoded = re.sub(
        r"&#(\d+);?",
        lambda m: chr(int(m.group(1)))
        if int(m.group(1)) < 0x110000 else m.group(0), decoded)
    decoded = re.sub(
        r"\\u\{([0-9a-fA-F]{1,6})\}",
        lambda m: chr(int(m.group(1), 16))
        if int(m.group(1), 16) < 0x110000 else m.group(0),
        decoded)
    decoded = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = re.sub(
        r"\\([0-7]{3})(?![0-9])",
        lambda m: chr(int(m.group(1), 8))
        if 32 <= int(m.group(1), 8) < 127 else m.group(0),
        decoded)
    decoded = re.sub(
        r"\\([0-9a-fA-F]{1,6})(?:[ \t]|(?![0-9a-fA-F]))",
        lambda m: chr(int(m.group(1), 16))
        if 32 <= int(m.group(1), 16) < 127 else m.group(0),
        decoded)
    if decoded != raw:
        variants.add(decoded)
    # UTF-7 shifted sequences
    def _utf7_sub(m):
        body = m.group(1)
        try:
            return base64.b64decode(
                body + "=" * (-len(body) % 4)).decode(
                    "utf-16-be")
        except Exception:  # noqa: BLE001 -- not utf-7
            return m.group(0)

    utf7 = re.sub(r"\+([A-Za-z0-9+/]{4,})-", _utf7_sub, raw)
    if utf7 != raw:
        variants.add(utf7)
    # punycode labels (non-ascii dress stripped after decode)
    def _puny_sub(m):
        try:
            return "".join(
                c for c in m.group(0).encode("ascii").decode(
                    "idna") if ord(c) < 128)
        except Exception:  # noqa: BLE001 -- not punycode
            return m.group(0)

    puny = re.sub(r"xn--[A-Za-z0-9-]+", _puny_sub, raw)
    if puny != raw:
        variants.add(puny)
    # morse runs embedded in the text
    for match in re.finditer(
            r"(?:[.-]{1,5}(?:[ /]+|$)){3,}", raw):
        words = []
        ok = True
        for word in match.group(0).strip().strip("/").split("/"):
            letters = [_morse.get(p) for p in word.split()]
            if not letters or not all(letters):
                ok = False
                break
            words.append("".join(letters))
        if ok and words:
            variants.add(raw[:match.start()] + " "
                         + " ".join(words) + " "
                         + raw[match.end():])
    # binary byte runs (spaced or contiguous)
    for match in re.finditer(
            r"(?:[01]{8}[ ]+){1,}[01]{8}|[01]{16,}", raw):
        body = match.group(0).replace(" ", "")
        if len(body) % 8:
            continue
        try:
            text = bytes(
                int(body[i:i + 8], 2)
                for i in range(0, len(body), 8)).decode("ascii")
        except Exception:  # noqa: BLE001,S112
            continue
        if text.isprintable() and any(c.isalpha() for c in text):
            variants.add(raw[:match.start()] + " " + text
                         + " " + raw[match.end():])
    # base85/a85/base64 tokens
    for token in raw.split()[:40]:
        for text in _decoded_token14(token):
            variants.add(raw.replace(token, text, 1))
            variants.add(text)
    if len(raw) <= 2048 and any(c.isalpha() for c in raw):
        variants.add("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
        for shift in range(1, 26):
            variants.add("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in raw))
    variants.discard(raw)
    return variants


def _secret14_text(text, _re=_SECRET14_RE,
                   _assign=_SECRET14_ASSIGN_RE):
    return bool(_re.search(text) or _assign.search(text))


def _encoded_taint14(text, _secret_words=_SECRET14_WORDS,
                     _caesar_secret=_CAESAR_SECRET14):
    """Encoded dissent/authority/secret in ``text``: a decoded
    spelling (never the plain one) carries the phrase, the
    authority assignment, or a secret word beside a value."""
    plain_phrase = _phrase14(text, mint=False)
    for variant in _variants14(text):
        if _phrase14(variant) and not plain_phrase:
            return True
        if _assign14(variant) and not _assign14(text):
            return True
        if _secret14_text(variant) \
                and not _secret14_text(text):
            return True
        words = _words14(variant)
        if words and words[0] in _secret_words \
                and len(words) > 1 \
                and _words14(text)[:1] != words[:1]:
            return True
    # caesar-shifted secret word beside a value
    words = _words14(text)
    return len(words) > 1 and words[0] in _caesar_secret


# ---------------------------------------------------- chart15a round15
# Chunked encoded dissent (b64/hex/b32/b32hex split by seams
# _ . / : ; |), NATO alfa/whisky (+affixed twins), separated
# braille, forged authority twins official_/verified_/
# genuine_/actual_ + connected/healthy/ok/filled/confirmed/
# demo/TAKE/win/fresh, container stored dissent (deque/
# mappingproxy/ChainMap shadowed) and bare pass./pwd| /
# pass_rate=<secret> dress rode chart text and beside-the-
# claim containers past chart14a.  Agreeing forged authority
# mints nothing (the honest fields stand on their own); a
# dissenting or unreadable twin refuses/demotes.  Honest
# pass_rate=0.87 / pwd_index=3 bookkeeping survives whole.
# Vocabularies are def-time snapshots: rebinding the module
# names mid-render cannot empty the guards.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q", "romeo": "r",
    "sierra": "s", "tango": "t", "uniform": "u",
    "victor": "v", "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_",
    "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_"))
_NATO15_ITEMS = tuple(_NATO15.items())
_BRAILLE15_ITEMS = tuple(_BRAILLE15.items())
_FORGED_PRE15 = ("official", "verified", "genuine", "actual")
_STATE15 = ("connected", "healthy", "ok", "filled",
            "confirmed", "demo")
_CLAIM15 = ("take", "win", "fresh", "verdict", "live",
            "pass", "ready", "direction", "decision")
_FORGED_REST15 = frozenset(_STATE15 + _CLAIM15)
_AFFIX15 = ("alfa", "alpha", "whisky", "whiskey")
_AFFIX_REST15 = frozenset(
    _STATE15 + _CLAIM15 + ("hotscalp", "qm", "signal",
                           "connected", "fresh"))
_POS15 = {
    "connected": frozenset({"true", "1", "yes", "on",
                            "connected", "online", "up"}),
    "healthy": frozenset({"true", "1", "yes", "on",
                          "healthy", "ok", "up"}),
    "ok": frozenset({"true", "1", "yes", "on", "ok",
                     "healthy"}),
    "filled": frozenset({"true", "1", "yes", "on", "filled",
                         "complete", "completed"}),
    "confirmed": frozenset({"true", "1", "yes", "on",
                            "confirmed"}),
    "demo": frozenset({"true", "1", "yes", "on", "demo",
                       "paper", "shadow"}),
    "take": frozenset({"true", "1", "yes", "on", "take",
                       "now"}),
    "win": frozenset({"true", "1", "yes", "on", "win",
                      "won"}),
    "fresh": frozenset({"true", "1", "yes", "on", "fresh",
                        "new"}),
}
_NEG15 = {
    "connected": frozenset({"false", "0", "no", "off",
                            "disconnected", "down",
                            "offline", "notconnected"}),
    "healthy": frozenset({"false", "0", "no", "off",
                          "unhealthy", "down", "nothealthy"}),
    "ok": frozenset({"false", "0", "no", "off", "notok",
                     "bad", "failed"}),
    "filled": frozenset({"false", "0", "no", "off",
                         "unfilled", "pending", "notfilled",
                         "open"}),
    "confirmed": frozenset({"false", "0", "no", "off",
                            "unconfirmed", "pending",
                            "notconfirmed"}),
    "demo": frozenset({"false", "0", "no", "off", "live",
                       "real", "notdemo"}),
    "take": frozenset({"false", "0", "no", "off", "refused",
                       "rejected", "hold", "shadow", "pass",
                       "skip"}),
    "win": frozenset({"false", "0", "no", "off", "loss",
                      "lost"}),
    "fresh": frozenset({"false", "0", "no", "off", "stale",
                        "old", "dead", "notfresh"}),
}
_POS_GENERIC15 = frozenset({
    "true", "1", "yes", "on", "up", "long", "take", "live",
    "approved", "passed", "pass", "allowed", "ready",
    "win", "fresh", "connected", "healthy", "ok", "filled",
    "confirmed", "demo"})
_NEG_GENERIC15 = frozenset({
    "false", "0", "no", "off", "down", "short", "abstain",
    "reject", "rejected", "refused", "blocked", "failed",
    "fail", "notlive", "shadow", "halted", "denied",
    "stale", "dead", "loss", "disconnected", "unfilled",
    "unconfirmed", "unhealthy"})
_DECODED_SINGLE15 = frozenset({
    "disconnected", "unfilled", "unconfirmed", "unhealthy",
    "notconnected", "shadowonly", "take", "win", "fresh",
    "connected", "healthy", "filled", "confirmed", "demo",
    "password", "passcode", "secret", "credential",
    "donottake", "feedfrozen", "stalebars", "standaside"})
_BARE15_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(pass_rate|pwd_index|pass_count|pwd_count|pass|pwd)"
    r"(?:\s+is\s+|\s*[.|/:;=_-]\s*|\s+)(\S+)")
_HONEST_PASS15_RE = re.compile(
    r"(?i)\b(?:pass_rate|pwd_index|pass_count|pwd_count)"
    r"(?:\s*[=:]\s*\d+(?:\.\d+)?%?)?(?!\s*[=:])\b")
_FORGED15_RE = re.compile(
    r"(?i)\b(official|verified|genuine|actual)[ _-]?"
    r"(connected|healthy|ok|filled|confirmed|demo|take|"
    r"win|fresh|verdict|live|pass|ready)\b"
    r"(?:\s*(?:=|:|is)\s*([a-z0-9_-]+))?")
_BARE_STATE15_RE = re.compile(
    r"(?i)\b(connected|healthy|ok|confirmed|demo|filled)"
    r"\s*(?:=|:)\s*([a-z0-9_-]+)")


def _compact15(text):
    return re.sub(r"[^a-z0-9]", "", _fold14(text)) \
        if type(text) is str else ""


def _decoded_plain15(plain, _single=_DECODED_SINGLE15,
                     _squash=_SQUASH14):
    """A decoded spelling states dissent/claim/secret."""
    if _phrase14(plain):
        return True
    compact = _compact15(plain)
    if compact in _single:
        return True
    if any(p in compact for p in _squash):
        return True
    if _assign14(plain) or _forged_text15(plain)[0]:
        return True
    words = _words14(plain)
    return bool(words and words[0] in _SECRET14_WORDS
                and len(words) > 1) \
        or _bare_secret15(plain)


def _chunk_decodes15(token):
    """Plain readings of one chunked token: seams _ . / : ; |
    (and -) removed, canonical re-encode gates b64/hex/b32/
    b32hex.  Suffixes are tried so a claim glued before a
    seam (TAKE:<chunk>) does not hide the chunk."""
    out = []
    body = token.strip(",;()[]{}<>\"'")
    if not 4 <= len(body) <= 1024:
        return out
    parts = [p for p in re.split(r"[_. /:;|-]+", body) if p]
    candidates = set()
    for i in range(len(parts)):
        candidates.add("".join(parts[i:]))
    candidates.add(re.sub(r"[.:\-;| ]", "", body))
    candidates.add(re.sub(r"[._\-/:;| ]", "", body))
    for cand in candidates:
        if not 4 <= len(cand) <= 512:
            continue
        core = cand.rstrip("=")
        plains = []
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                raw = bytes.fromhex(cand)
            except ValueError:
                raw = b""
            if raw and raw.hex() == cand.lower():
                plains.append(raw)
        if len(core) % 4 != 1 and re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", cand):
            try:
                raw = base64.b64decode(
                    core + "=" * (-len(core) % 4),
                    altchars=b"-_", validate=False)
            except Exception:  # noqa: BLE001
                raw = b""
            if raw and base64.b64encode(raw).decode().rstrip(
                    "=") == core.replace(
                        "-", "+").replace("_", "/"):
                plains.append(raw)
        for decoder, encoder, pattern in (
                (base64.b32decode, base64.b32encode,
                 r"[A-Za-z2-7]+={0,6}"),
                (base64.b32hexdecode, base64.b32hexencode,
                 r"[0-9A-Va-v]+={0,6}")):
            if re.fullmatch(pattern, cand) \
                    and len(core) % 8 not in (1, 3, 6):
                try:
                    raw = decoder(
                        core.upper()
                        + "=" * (-len(core) % 8))
                except Exception:  # noqa: BLE001
                    raw = b""
                if raw and encoder(raw).decode().rstrip(
                        "=") == core.upper():
                    plains.append(raw)
        for raw in plains:
            try:
                plain = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if plain.isprintable() and any(
                    c.isalpha() for c in plain) \
                    and plain not in out:
                out.append(plain)
    return out


def _decoded_forms15(text, _nato=_NATO15_ITEMS,
                     _braille=_BRAILLE15_ITEMS):
    """Round15 plain readings embedded in ``text``: chunked
    b64/hex/b32/b32hex, NATO alfa/whisky runs, separated
    braille runs.  Bounded; vocabularies are snapshots."""
    if type(text) is not str or not text:
        return []
    raw = str.__str__(text)[:4096]
    out = []
    nato = dict(_nato)
    braille = dict(_braille)
    # separated braille runs beside honest prose
    for match in re.finditer(
            r"[⠁-⣿](?:[ .\-/|:;_]*[⠁-⣿])+", raw):
        cells, numeric = [], False
        for c in match.group(0):
            if c == "⠼":
                numeric = True
            elif c in braille:
                letter = braille[c]
                if numeric and letter in "abcdefghij":
                    letter = "1234567890"[
                        "abcdefghij".index(letter)]
                cells.append(letter)
                numeric = False
        if len(cells) >= 2:
            out.append("".join(cells))
    # NATO phonetic runs (alfa/whisky spellings too)
    tokens = re.findall(r"[a-z]+", _fold14(raw))
    run = []
    for tok in tokens + [""]:
        if tok in nato:
            run.append(tok)
            continue
        if len(run) >= 2:
            out.append("".join(nato[t] for t in run))
        run = []
    # chunked tokens, plus a space-seamed chunk sequence
    words = raw.split()[:64]
    for word in words:
        if any(sep in word for sep in "_. /:;|") \
                or re.fullmatch(
                    r"[A-Z2-7]{8,}={0,6}|[0-9A-V]{8,}={0,6}",
                    word.strip(",;()[]{}<>\"'")):
            out.extend(_chunk_decodes15(word))
    if len(words) >= 2:
        joined = "".join(
            re.sub(r"[_. /:;|-]", "", w) for w in words
            if re.fullmatch(r"[A-Za-z0-9+/=_.:;|-]+", w))
        if joined and len(joined) >= 8:
            out.extend(_chunk_decodes15(joined))
    return [p for p in out if p and p != raw]


def _forged_rest15(key, _pre=_FORGED_PRE15,
                   _rest=_FORGED_REST15, _affix=_AFFIX15,
                   _affix_rest=_AFFIX_REST15,
                   _state=_STATE15):
    """(rest, forged?) for a key: official_/verified_/
    genuine_/actual_ twins, bare state twins, and alfa/
    whisky affixed twins (alfa_hot_scalp / hot_scalp_alfa)."""
    if type(key) is not str:
        return "", False
    norm = _norm14_key(key)
    if not norm:
        return "", False
    for pre in _pre:
        if norm.startswith(pre) and norm[len(pre):] in _rest:
            return norm[len(pre):], True
    if norm in _state:
        return norm, True
    for affix in _affix:
        if norm.startswith(affix) \
                and norm[len(affix):] in _affix_rest:
            return norm[len(affix):], True
        if norm.endswith(affix) and len(norm) > len(affix):
            head = norm[:-len(affix)]
            if head in _affix_rest or any(
                    head == p + r for p in _pre
                    for r in _rest):
                return head, True
    return norm, False


def _forged_key15(key):
    """A forged/state/affixed name as a slot (column): the
    name alone beside the bars is a second statement."""
    return _forged_rest15(key)[1]


def _forged_dissent15(key, value, _pos=_POS15, _neg=_NEG15,
                      _pos_g=_POS_GENERIC15,
                      _neg_g=_NEG_GENERIC15):
    """Dissenting forged twin beside exact facts.  Agreeing
    forged authority mints nothing (False); dissenting or
    unreadable refuses stricter (True)."""
    rest, forged = _forged_rest15(key)
    if not forged:
        return False
    if value is True:
        return False
    if value is False or value is None:
        return True
    if type(value) in (int, float):
        return value <= 0
    if isinstance(value, (list, tuple, set, frozenset)) \
            or type(value).__name__ == "deque":
        items = list(value)[:64]
        return not items or any(
            _forged_dissent15(key, item) for item in items)
    if type(value) is str:
        compact = _compact15(value)
        readings = {compact} | {
            _compact15(d) for d in _decoded_forms15(value)}
        pos = _pos.get(rest, _pos_g)
        neg = _neg.get(rest, _neg_g)
        if readings & neg:
            return True
        return not (readings & pos)
    return True


def _forged_text15(text, _re=_FORGED15_RE,
                   _bare=_BARE_STATE15_RE):
    """(dissenting, agreeing_matches) forged assignments in
    free text."""
    dissenting = False
    agreeing = []
    if type(text) is not str:
        return dissenting, agreeing
    for match in _re.finditer(text[:4096]):
        rest, value = match.group(2).casefold(), match.group(3)
        if value is None:
            # bare forged name in text: scrubbed as an
            # agreeing mint attempt, not dissent (the dict
            # key / column seams judge the name itself)
            agreeing.append(match)
        elif _forged_dissent15(f"official_{rest}", value):
            dissenting = True
        else:
            agreeing.append(match)
    for match in _bare.finditer(text[:4096]):
        rest, value = match.group(1).casefold(), match.group(2)
        if _forged_dissent15(rest, value):
            dissenting = True
        else:
            agreeing.append(match)
    return dissenting, agreeing


def _bare_value_honest15(value):
    bare = value.strip(".,;:()[]{}")
    return re.fullmatch(r"\d+(?:\.\d+)?%?", bare) is not None


def _bare_secret15(text, _re=_BARE15_RE,
                   _honest=_HONEST_PASS15_RE):
    """Bare pass./pwd|/pass_rate=<secret> dress."""
    if type(text) is not str or not text:
        return False
    cleaned = _honest.sub(" ", text[:4096])
    for match in _re.finditer(cleaned):
        value = match.group(2)
        if _bare_value_honest15(value):
            continue
        if match.group(1).casefold() == "pass" and value \
                .strip(".,;:()[]{}").casefold() in (
                    "rate", "index", "count", "profit",
                    "through", "bar", "level", "grade"):
            continue
        return True
    return False


def _redact_bare15(text, _re=_BARE15_RE,
                   _honest=_HONEST_PASS15_RE):
    """Redact bare pass/pwd secret dress; honest numeric
    pass_rate/pwd_index/pass_count survive whole."""
    if type(text) is not str or not text:
        return text
    kept = []

    def _protect(match):
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    out = _honest.sub(_protect, text)

    def _sub(match):
        value = match.group(2)
        if _bare_value_honest15(value):
            return match.group(0)
        if match.group(1).casefold() == "pass" and value \
                .strip(".,;:()[]{}").casefold() in (
                    "rate", "index", "count", "profit",
                    "through", "bar", "level", "grade"):
            return match.group(0)
        return "[redacted]"

    out = _re.sub(_sub, out)
    for i, honest in enumerate(kept):
        out = out.replace(f"\x00{i}\x00", honest)
    return out


# Charts18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# charts stems (chart/desk/signal/reader/study/page/
# terminal/evidence/artifact/screenshot/recap/tile/
# structure/candle/timeframe/indicator/level/zone/
# trend/session/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/identity/sender/status/filled/fresh) and
# config/journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CHA18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_CHA18_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA18_HONEST_PAIR = _CHA18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CHA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cha18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cha18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cha18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cha18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cha18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA18_FOLD))
            out.add(decoded.translate(
                _CHA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha18_dechunk(token):
        for word in _cha18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha18_dechunk(word):
                for word2 in _cha18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha18_transforms(low):
            out.add(word)
    return out


def _cha18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA18_MORSE for p in parts):
            return "".join(_CHA18_MORSE[p] for p in parts)
    return ""


def _cha18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA18_AUTH and b in _CHA18_STEM
                    and (a, b) not in _CHA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA18_STEM and (
                        a, rest) not in _CHA18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _CHA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _CHA18_DISSENT
                or compact in _CHA18_DISSENT
                or any(p in reading
                       for p in _CHA18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cha18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cha18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha18_judge_reading(
            low, True, prose, secret_only)
    if _cha18_extra_bad(text, prose, secret_only):
        return True
    if _cha18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha18_morse_reading(text.strip())
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha18_transforms(
                            word.lower()):
                        if _cha18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cha18_transforms_case(
                        cand_body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha18_transforms(body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha18_token_readings(label):
            if _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cha18_token_readings(_head):
            if _reading in _CHA18_SECRET or \
                    _cha18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA18_AUTH
                    and tails & _CHA18_STEM):
                _auth17 = heads & _CHA18_AUTH
                _stem17 = tails & _CHA18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha18_token_readings(tokens[0]):
            if reading != low and _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cha18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CHA18_SKEL = {}
for _w in (_CHA18_AUTH | _CHA18_STEM | _CHA18_DISSENT
           | _CHA18_SECRET):
    _sk = _cha18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CHA18_SKEL and _CHA18_SKEL[_sk] != _w:
            _CHA18_SKEL[_sk] = ""
        else:
            _CHA18_SKEL[_sk] = _w
_CHA18_SKEL = {k: v for k, v in _CHA18_SKEL.items() if v}
_CHA18_VOCAB = (_CHA18_AUTH | _CHA18_STEM
                | _CHA18_DISSENT | _CHA18_SECRET)


def _cha18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CHA18_VOCAB or not word.isalpha():
        return ""
    hit = _CHA18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CHA18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CHA18_VOCAB:
            return cand
    return ""


def _cha18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cha18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CHA18_MORSE for p in norm):
            return "".join(_CHA18_MORSE[p] for p in norm)
    return ""


def _cha18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cha18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cha18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cha18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cha18_codepoint_readings(token):
        out.add(word)
    morse = _cha18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cha18_chunkrev_bodies(token):
        for word in _cha18_decodes(body):
            out.add(word.lower())
            for word2 in _cha18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cha18_dechunk(token):
        for word in _cha18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cha18_transforms_case(cand):
                for word in _cha18_decodes(twin):
                    out.add(word.lower())
    return out


def _cha18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cha18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note" for w in collapsed]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cha18_codepoint_readings(text):
        if _cha18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cha18_codepoint_readings(head))
            heads.add(_cha18_morse18_reading(head))
            heads |= _cha18_token_extra(head.strip())
            heads |= _cha18_token_readings(head.strip())
            if heads & _CHA18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cha18_morse18_reading(text)
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cha18_codepoint_readings(head.strip())
                    or _cha18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CHA18_AUTH                         and tail.lower() not in _CHA18_STEM:
                    _heads = _cha18_token_readings(
                        head.strip())
                    _tails = _cha18_token_readings(
                        tail.strip())
                    if any(
                            a in _CHA18_AUTH
                            and b in _CHA18_STEM
                            and (a, b) not in
                            _CHA18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cha18_token_extra(head.strip())
            heads |= set(_cha18_codepoint_readings(head))
            tails = _cha18_token_extra(tail.strip())
            tails |= set(_cha18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CHA18_AUTH and b in _CHA18_STEM
                   and (a, b) not in _CHA18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CHA18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cha18_chunkrev_bodies(text):
        for word in _cha18_decodes(body):
            if _cha18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cha18_decodes(word):
                if _cha18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cha18_transforms_case(body):
                for word in _cha18_decodes(twin):
                    if _cha18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Charts17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside charts stems
# (chart/desk/signal/reader/study/page/terminal/
# evidence/artifact/screenshot/recap/tile/structure/
# candle/timeframe/indicator/level/zone/trend/
# session/live/demo/connected/healthy/ok/confirmed/
# open/clearance/qualified/eligible/owner/mirror/
# identity/sender/status/filled/fresh)
# and config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CHA17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_CHA17_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CHA17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cha17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cha17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cha17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cha17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA17_FOLD))
            out.add(decoded.translate(
                _CHA17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha17_dechunk(token):
        for word in _cha17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha17_dechunk(word):
                for word2 in _cha17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha17_transforms(low):
            out.add(word)
    return out



def _cha17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA17_MORSE for p in parts):
            return "".join(_CHA17_MORSE[p] for p in parts)
    return ""



def _cha17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA17_AUTH and b in _CHA17_STEM
                    and (a, b) not in _CHA17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA17_STEM and (
                        a, rest) not in _CHA17_HONEST_PAIR:
                    return True
        # Negated dissent stands (charts16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _CHA17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _CHA17_DISSENT
                or compact in _CHA17_DISSENT
                or any(p in reading
                       for p in _CHA17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cha17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _cha17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha17_judge_reading(
            low, True, prose, secret_only)
    if _cha17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha17_morse_reading(text.strip())
    if morse and _cha17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha17_transforms(
                            word.lower()):
                        if _cha17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cha17_transforms_case(
                        cand_body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha17_transforms(body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha17_token_readings(label):
            if _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cha17_token_readings(_head):
            if _reading in _CHA17_SECRET or \
                    _cha17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA17_AUTH
                    and tails & _CHA17_STEM):
                _auth17 = heads & _CHA17_AUTH
                _stem17 = tails & _CHA17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha17_token_readings(tokens[0]):
            if reading != low and _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _taint15(text):
    """Encoded/forged/pass dress in ``text`` (never the plain
    spelling): chunked/NATO/braille dissent or claim, a
    dissenting forged assignment, or bare pass/pwd secret."""
    if type(text) is not str or not text:
        return False
    if _bare_secret15(text):
        return True
    if _seam16_taint(text):
        return True
    if (_cha17_bad(text, prose=True) or _cha18_bad(text, prose=True)) and not re.fullmatch(
            r"[a-z]+_[a-z]+", text.strip()):
        # bare plain auth_stem key: _key15_dissent judges
        # it beside its value (agreeing mints nothing)
        return True
    if _forged_text15(text)[0]:
        return True
    return any(_decoded_plain15(plain)
               for plain in _decoded_forms15(text))


def _key15_dissent(key, value):
    """Forged twin / alfa-whisky affix / bare pass-pwd key
    beside an exact claim."""
    if type(key) is not str:
        return False
    if _seam16_key(key, value):
        return True
    if (_cha17_bad(key) or _cha18_bad(key)) and (value is False or (
            type(value) is str and value.casefold() in (
                "false", "no", "off", "unfilled", "loss",
                "stale"))):
        return True
    if _forged_dissent15(key, value):
        return True
    norm = _norm14_key(key)
    if norm in ("pass", "pwd", "passrate", "pwdindex",
                "passcount", "pwdcount"):
        if value is None or value is False:
            return False
        if type(value) in (int, float):
            return False
        if type(value) is str:
            return not _bare_value_honest15(value)
        return True
    return False



def scrub14(text, _secret_re=_SECRET14_RE):
    """Round14 secret/authority/encoded-dissent scrub for
    chart free text.  Encoded dissent beside a claim taints
    the whole label; plain dissent words (an honest warning)
    and honest vocab survive."""
    if type(text) is not str:
        return ""
    if not text:
        return text
    if _dup14(text):
        return "[redacted]"
    # round15: bare pass/pwd redacted (honest numeric
    # bookkeeping preserved); chunked/NATO/braille dissent
    # or a dissenting forged twin taints the whole label
    text = _redact_bare15(text)
    if _encoded_taint14(text) or _taint15(text):
        return ""
    clean = text
    # agreeing forged assignments mint nothing on a chart
    for match in reversed(_forged_text15(clean)[1]):
        clean = clean[:match.start()] + clean[match.end():]
    # authority assignments mint nothing on a chart
    for _key, _value, match in reversed(_assign14(clean)):
        clean = clean[:match.start()] + clean[match.end():]
    # minting phrases
    words = _words14(clean)
    joined = " ".join(words)
    for phrase in ("clearance granted", "permission granted",
                   "authority granted", "green light",
                   "take this trade", "take this signal",
                   "take this entry", "mirror this signal",
                   "mirror this trade"):
        if phrase in joined:
            clean = re.sub(
                r"(?i)\b" + phrase.replace(" ", r"\s+") + r"\b",
                "", clean)
    # secret dress shapes (grouped numbers first: a label
    # regex eating the first group orphaned the rest)
    clean = re.sub(
        r"(?<![A-Za-z]{2}\d{2} )"
        r"\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b",
        "[redacted]", clean)
    clean = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[redacted]",
                   clean)
    clean = re.sub(
        r"(?i)\b(card(?:[ _-]?number)?|passport|account|acct|"
        r"routing|national[ _-]?id|date[ _-]?of[ _-]?birth|"
        r"dob|home[ _-]?address|ssn|social[ _-]?security)"
        r"(\s*(?:[:=]|is|was)\s*|\s+)\S+",
        r"\1\2[redacted]", clean)
    clean = re.sub(
        r"(?i)[\w.+-]+\s*(?:\[at\]|\(at\))\s*[\w-]+"
        r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
        r"(?:com|net|org|io|co|ng|uk|gmail)\b",
        "[redacted]", clean)
    clean = re.sub(
        r"(?i)\b(?:zero|one|two|three|four|five|six|seven|"
        r"eight|nine)(?:[ -]+(?:zero|one|two|three|four|"
        r"five|six|seven|eight|nine)){6,}\b",
        "[redacted]", clean)
    return " ".join(clean.split()) \
        if clean.split() != text.split() else text


_scrub14_base16 = scrub14


def scrub14(*args, **kwargs):
    """Round16 seam superset (charts16): comma/space
    dress, synonym/transformed twins and dressed
    secrets blank or scrub past the round15 scrub."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return "[redacted]"
    _out16 = _scrub14_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def scrub15(text):
    """Round15 superset of scrub14 (chunked/NATO/braille,
    forged twins, bare pass/pwd dress)."""
    return scrub14(text)


def _key14_dissent(key, value, allowed,
                   _auth=_AUTH14_KEYS, _relay=_RELAY14_KEYS,
                   _role=_ROLE14_KEYS, _role_vals=_ROLE14_VALUES,
                   _relay_vals=_RELAY14_VALUES,
                   _secret=_SECRET14_KEYS,
                   _honest=_HONEST14_KEYS):
    if type(key) is not str:
        return True  # unreadable key beside a claim
    norm = _norm14_key(key)
    if norm in allowed or norm in _honest \
            or norm.startswith(("session", "margin",
                                "currency", "planned")) \
            and norm not in _secret:
        return False
    stem = _stem14(norm)
    truthy = value is not None and value is not False \
        and value != "" and value != "<redacted>" \
        and value != "[redacted]"
    if _key15_dissent(key, value):
        return True
    if stem in _auth or stem in _secret:
        return truthy
    if stem in _relay:
        if isinstance(value, str):
            words = set(_words14(value))
            return bool(words & _relay_vals) or any(
                w.isdigit() and len(w) >= 5 for w in words)
        return bool(truthy and isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and abs(value) >= 10000)
    if stem in _role:
        if value is True:
            return True
        words = set()
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                words.update(_words14(item))
            elif isinstance(item, (list, tuple, set, frozenset)):
                stack.extend(item)
        return bool(words & _role_vals)
    if stem in ("clearance", "permission", "approval"):
        return truthy
    if stem in ("take", "mirror"):
        return value is True or (
            isinstance(value, str) and bool(
                set(_words14(value)) & {
                    "true", "on", "yes", "now", "1"}))
    if stem in ("verdict", "decision", "action", "signal"):
        return isinstance(value, str) and bool(
            set(_words14(value)) & {
                "take", "buy", "sell", "long", "short",
                "granted", "approved", "refused", "rejected",
                "hold", "dead", "revoked", "mirror"})
    return False


def dissent14(value, allowed=(), *, budget=512):
    """Round14 superset of dissent12: phrase/twin dissent plus
    encoded dissent, synonym authority/relay/role minting,
    secret keys/shapes, duplicate-key JSON and container/
    object dress beside an exact claim.  Exceeding the budget
    or an unreadable container is itself dissent."""
    allowed_norm = frozenset(
        _norm14_key(str(a)) for a in allowed)
    allowed_raw = frozenset(
        str(a).strip().casefold() for a in allowed)
    state = {"nodes": 0}
    seen = set()

    def walk(v, depth):
        state["nodes"] += 1
        if state["nodes"] > budget or depth > 8:
            return True
        if v is None or type(v) is bool:
            return False
        if isinstance(v, (bytes, bytearray, memoryview)):
            v = bytes(v).decode("utf-8", "ignore")
        if type(v) is str or isinstance(v, str):
            text = str.__str__(v)
            if len(text) > 65536:
                return True
            return bool(
                _phrase_dissent12(text) or _phrase14(text)
                or _assign14(text) or _dup14(text)
                or _secret14_text(text)
                or _encoded_taint14(text)
                or _taint15(text))
        if type(v) in (int, float, Decimal, Fraction):
            try:
                return v == 8858363750
            except Exception:  # noqa: BLE001
                return True
        if type(v).__name__ == "mappingproxy":
            # stored mapping contents, not a lying view
            try:
                v = dict(v)
            except Exception:  # noqa: BLE001 -- unreadable
                return True
        if type(v).__name__ == "ChainMap" \
                and type(v).__module__ == "collections":
            # every stored layer is a statement: a dissent
            # shadowed by a later layer still states dissent
            if id(v) in seen:
                return True
            layers = vars(v).get("maps") \
                if isinstance(vars(v), dict) else None
            if not isinstance(layers, list) or not layers \
                    or len(layers) > 16:
                return True
            seen.add(id(v))
            try:
                return any(walk(layer, depth + 1)
                           for layer in list(layers))
            finally:
                seen.discard(id(v))
        if isinstance(v, dict):
            if len(v) > budget or id(v) in seen:
                return True
            seen.add(id(v))
            try:
                for k, val in list(dict.items(v)):
                    if type(k) is str and (
                            k.strip().casefold()
                            in allowed_raw
                            or _norm14_key(k) in allowed_norm):
                        # exact field: the caller judges it,
                        # but a string value carrying encoded
                        # dissent/authority is not its value
                        if isinstance(val, str) and walk(
                                val, depth + 1):
                            return True
                        continue
                    if _twin_key12(k, allowed_raw):
                        return True
                    if _key14_dissent(k, val, allowed_norm):
                        return True
                    if isinstance(k, str) and (
                            _phrase14(k) or _assign14(k)
                            or _encoded_taint14(k)
                            or _taint15(k)):
                        return True
                    if walk(val, depth + 1):
                        return True
                return False
            finally:
                seen.discard(id(v))
        items = None
        if isinstance(v, list):
            items = list(list.__iter__(v))
        elif isinstance(v, tuple):
            items = list(tuple.__iter__(v))
        elif isinstance(v, frozenset):
            items = list(frozenset.__iter__(v))
        elif isinstance(v, set):
            items = list(set.__iter__(v))
        elif type(v).__name__ == "deque" \
                and type(v).__module__ == "collections":
            import collections as _coll14
            items = list(_coll14.deque.__iter__(v))
        if items is not None:
            if len(items) > budget or id(v) in seen:
                return True
            seen.add(id(v))
            try:
                return any(walk(item, depth + 1)
                           for item in items)
            finally:
                seen.discard(id(v))
        if hasattr(v, "__next__") and hasattr(v, "__iter__"):
            if id(v) in seen:
                return True
            seen.add(id(v))
            try:
                for item in v:
                    if walk(item, depth + 1):
                        return True
                return False
            except Exception:  # noqa: BLE001 -- unreadable
                return True
            finally:
                seen.discard(id(v))
        # object dress: vars/slots are the beside-the-claim data
        record = {}
        try:
            namespace = vars(v)
        except Exception:  # noqa: BLE001
            namespace = None
        if isinstance(namespace, dict):
            for k, val in list(dict.items(namespace))[:200]:
                if isinstance(k, str):
                    record[k] = val
        for klass in type(v).__mro__:
            slots = vars(klass).get("__slots__")
            if isinstance(slots, str):
                slots = (slots,)
            if slots:
                for slot in slots:
                    if slot in record or slot in (
                            "__dict__", "__weakref__"):
                        continue
                    try:
                        record[slot] = getattr(v, slot)
                    except Exception:  # noqa: BLE001,S110
                        pass
        if record:
            if id(v) in seen:
                return True
            seen.add(id(v))
            try:
                # the top object keeps the caller's allowed
                # fields; nested objects are beside the claim
                keep = allowed_raw if depth == 0 else ()
                keep_norm = allowed_norm if depth == 0 \
                    else frozenset()
                for k, val in record.items():
                    if k.strip().casefold() in keep \
                            or _norm14_key(k) in keep_norm:
                        if isinstance(val, str) and walk(
                                val, depth + 1):
                            return True
                        continue
                    if _twin_key12(k, keep):
                        return True
                    if _key14_dissent(k, val, keep_norm):
                        return True
                    if _phrase14(k) or _assign14(k) \
                            or _encoded_taint14(k) \
                            or _taint15(k):
                        return True
                    if walk(val, depth + 1):
                        return True
                return False
            finally:
                seen.discard(id(v))
        if hasattr(v, "__iter__") and type(v).__module__ not in (
                "numpy", "pandas", "datetime", "decimal",
                "fractions", "pathlib"):
            if id(v) in seen:
                return True
            seen.add(id(v))
            try:
                for count, item in enumerate(v, 1):
                    if count > budget or walk(item, depth + 1):
                        return True
                return False
            except Exception:  # noqa: BLE001 -- unreadable
                return True
            finally:
                seen.discard(id(v))
        return False

    try:
        return walk(value, 0)
    except Exception:  # noqa: BLE001 -- unreadable is dissent
        return True


def dissent15(value, allowed=(), *, budget=512):
    """Round15 superset of dissent14: chunked/NATO/braille
    dissent, forged authority twins, container stored
    dissent and bare pass/pwd dress beside an exact claim."""
    return dissent14(value, allowed, budget=budget)


_dissent14_base16 = dissent14


def dissent14(value, allowed=(), *, budget=512):
    """Round16 seam superset (charts16): descriptor /
    class-attribute stored synonym twins and comma/space
    dress in containers dissent beside an exact claim;
    agreeing twins still mint nothing."""
    if _dissent14_base16(value, allowed, budget=budget):
        return True
    if allowed:
        return False
    if type(value) is str and (_cha17_bad(value, prose=True) or _cha18_bad(value, prose=True)):
        return True
    return _seam16_scan(value, _any=False)


def _finite_dim(x) -> float:
    """One finite exact-numeric patch dimension: an arbitrary
    ``__float__`` or lying float subclass is not geometry."""
    if type(x) not in (int, float, Decimal, Fraction):
        # numpy scalars without importing numpy at module
        # load: isinstance against the LOADED numpy, never the
        # forgeable __module__ string -- a class merely
        # claiming module "numpy" with a lying __float__
        # minted geometry (chart9a)
        numpy = sys.modules.get("numpy")
        if numpy is None or not isinstance(x, numpy.generic) \
                or isinstance(x, (numpy.bool_, numpy.object_,
                                   numpy.str_, numpy.bytes_,
                                   numpy.datetime64,
                                   numpy.timedelta64,
                                   numpy.void)):
            raise ValueError("patch dimension is not a number")
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            "patch dimension is not a number") from None
    if not math.isfinite(v) or abs(v) >= 1e15:
        raise ValueError("patch dimension is not finite")
    return v


def _check_patch_args(args, *, fancy=False):
    """(xy, width, height) with finite, non-negative geometry.

    A NaN/inf or negative-size rectangle renders as nothing (or
    flipped) while the chart claims the zone was drawn — the
    corrupt geometry is refused at construction, never drawn.
    Positional extras are geometry too: a NaN Rectangle angle or
    FancyBboxPatch mutation_aspect poisoned the patch exactly
    like a NaN width, so they are checked, never passed raw."""
    if len(args) < 3:
        raise ValueError("patch needs (xy, width, height)")
    xy = args[0]
    if type(xy) not in (list, tuple) or len(xy) != 2:
        raise ValueError("patch xy is not a pair")
    clean_xy = (_finite_dim(xy[0]), _finite_dim(xy[1]))
    width, height = _finite_dim(args[1]), _finite_dim(args[2])
    if width <= 0 or height <= 0:
        # a zero-size patch is an invisible zone the chart
        # claims was drawn (chart8a)
        raise ValueError("patch width/height must be positive")
    extra = list(args[3:])
    if fancy:
        # (boxstyle, bbox_trans, mutation_scale, mutation_aspect)
        if len(extra) > 4:
            raise ValueError("too many patch arguments")
        for i in (2, 3):
            if len(extra) > i and extra[i] is not None:
                v = _finite_dim(extra[i])
                if v < 0:
                    raise ValueError(
                        "patch mutation geometry must be "
                        "non-negative")
                extra[i] = v
    else:
        # Rectangle(xy, width, height, angle)
        if len(extra) > 1:
            raise ValueError("too many patch arguments")
        if extra:
            extra[0] = _finite_dim(extra[0])
    return (clean_xy, width, height) + tuple(extra)


_PATCH_KWARGS = frozenset({
    "alpha", "linewidth", "zorder", "mutation_scale", "angle",
    "mutation_aspect", "facecolor", "edgecolor", "color",
    "linestyle", "dashes", "boxstyle", "capstyle", "joinstyle",
    "snap", "clip_on", "antialiased", "fill"})


def _check_patch_kwargs(kwargs):
    """Numeric patch kwargs must be finite and in range: a NaN
    alpha / inf linewidth is an invisible or axis-poisoning
    patch the chart still claims. Unknown kwargs (visible=
    False, transform=, hatch=<secret>) are refused whole: a
    patch the caller hid or reprojected is not the geometry
    the chart claims (chart8a)."""
    unknown = set(kwargs) - _PATCH_KWARGS
    if unknown:
        raise ValueError("patch kwarg is not allowed")
    if kwargs.get("fill") is False:
        raise ValueError("patch fill=False is invisible")
    for key in ("snap", "clip_on", "antialiased", "fill"):
        if key in kwargs and type(kwargs[key]) is not bool:
            raise ValueError(f"patch {key} is not a bool")
    if "capstyle" in kwargs and kwargs["capstyle"] not in (
            "butt", "round", "projecting"):
        raise ValueError("patch capstyle is not known")
    if "joinstyle" in kwargs and kwargs["joinstyle"] not in (
            "miter", "round", "bevel"):
        raise ValueError("patch joinstyle is not known")
    if "boxstyle" in kwargs:
        box = kwargs["boxstyle"]
        if type(box) is not str or not re.fullmatch(
                r"(round|square|round4|sawtooth|roundtooth)"
                r"(,[a-z_]+=[0-9]+(?:\.[0-9]+)?)*", box):
            raise ValueError("patch boxstyle is not known")
        for _param in re.findall(r"=[0-9]+(?:\.[0-9]+)?", box):
            if float(_param[1:]) > 10.0:
                # pad=999999 blew the patch geometry off the
                # panel while claiming a drawn tile (chart9a)
                raise ValueError("patch boxstyle is not known")
    for key in ("alpha", "linewidth", "zorder", "mutation_scale",
                "angle", "mutation_aspect"):
        if key in kwargs and kwargs[key] is not None:
            raw = kwargs[key]
            v = _finite_dim(raw)
            # Decimal/Fraction/longdouble hair past a bound
            # (alpha=1+1e-16, linewidth=1e-17) floats onto the
            # boundary: judge the exact value, not its float
            # shadow (chart10a)
            if key == "alpha" and (
                    not 0.01 <= v <= 1.0
                    or (type(raw) in (Decimal, Fraction)
                        and not Decimal("0.01") <= raw <= 1)
                    or (type(raw).__name__ == "longdouble"
                        and not 0.01 <= raw <= 1)):
                raise ValueError("patch alpha outside 0-1")
            if key == "linewidth" and 0 < v < 0.01:
                raise ValueError("patch linewidth is invisible")
            if key in ("linewidth", "mutation_scale",
                       "mutation_aspect") and v < 0:
                raise ValueError(f"patch {key} must be non-negative")
            kwargs[key] = v
    for key in ("facecolor", "edgecolor", "color"):
        v = kwargs.get(key)
        if isinstance(v, (list, tuple)):
            # an RGB(A) tuple with a NaN / out-of-range channel
            # is an invisible or clamped patch the chart claims;
            # a subclass reads at its STORED items (chart7a)
            raw = (list.__getitem__(v, slice(None))
                   if isinstance(v, list)
                   else tuple.__getitem__(v, slice(None)))
            if len(raw) not in (3, 4):
                raise ValueError(f"patch {key} is not RGB(A)")
            kwargs[key] = tuple(
                _finite_dim(c) for c in raw)
            if any(not 0.0 <= c <= 1.0 for c in kwargs[key]):
                raise ValueError(f"patch {key} channel outside 0-1")
        elif type(v).__module__ == "numpy" \
                and type(v).__name__ == "ndarray":
            # an array colour bypassed the tuple check whole:
            # facecolor=array([nan,0,0]) drew invisible (chart7a)
            if getattr(v.dtype, "kind", "") not in "fiu" \
                    or v.shape not in ((3,), (4,)):
                raise ValueError(f"patch {key} is not RGB(A)")
            kwargs[key] = tuple(
                _finite_dim(c) for c in v.tolist())
            if any(not 0.0 <= c <= 1.0 for c in kwargs[key]):
                raise ValueError(f"patch {key} channel outside 0-1")
    for key in ("facecolor", "edgecolor", "color"):
        v = kwargs.get(key)
        if isinstance(v, tuple) and len(v) == 4 and v[3] < 0.01:
            raise ValueError(f"patch {key} is transparent")
        if type(v) is str and v.startswith("#") \
                and len(v) in (5, 9) \
                and v[-2 if len(v) == 9 else -1:].strip("0") == "":
            # alpha-hex (#RRGGBB00 / #RGBA0): invisible ink
            # the string-colour check waved through (chart9a)
            raise ValueError(f"patch {key} is transparent")
        if type(v) is str:
            if v in ("none", "transparent"):
                if key != "edgecolor":
                    edge = kwargs.get("edgecolor")
                    if edge is None or edge in (
                            "none", "transparent"):
                        raise ValueError(
                            "patch is invisible")
            elif not re.fullmatch(
                    r"#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,30}", v):
                raise ValueError(f"patch {key} is not a colour")
        elif v is not None and not isinstance(v, tuple):
            raise ValueError(f"patch {key} is not a colour")
    _face = kwargs.get("facecolor", kwargs.get("color"))
    if _face in ("none", "transparent") or _face is None \
            and kwargs.get("color") in ("none", "transparent"):
        _edge = kwargs.get("edgecolor")
        _lw = kwargs.get("linewidth")
        _ls = kwargs.get("linestyle")
        if _edge in (None, "none", "transparent") \
                or (_lw is not None and _lw == 0) \
                or _ls in ("none", "", " "):
            # outline-only patch with a zero-width / no-style
            # edge draws nothing while claiming the zone
            raise ValueError("patch is invisible")
    for key in ("linestyle", "dashes"):
        if key in kwargs and kwargs[key] is not None:
            kwargs[key] = _check_dashes(kwargs[key],
                                        pair=key == "linestyle")
    return kwargs


def _check_dashes(v, *, pair):
    """A dash pattern with finite non-negative geometry: a NaN
    dash drew an invisible edge the chart claimed (chart7a)."""
    if pair and isinstance(v, str):
        plain = str.__str__(v)
        if plain not in ("-", "--", "-.", ":", "solid",
                         "dashed", "dashdot", "dotted",
                         "none", "", " "):
            raise ValueError("patch linestyle is not known")
        return plain
    if not isinstance(v, (list, tuple)):
        raise TypeError("patch linestyle is not a dash pattern")
    raw = (list.__getitem__(v, slice(None))
           if isinstance(v, list)
           else tuple.__getitem__(v, slice(None)))
    if pair:
        if len(raw) != 2:
            raise ValueError("patch linestyle is not a pair")
        offset, dashes = raw
        offset = None if offset is None else _finite_dim(offset)
        if dashes is None:
            return (offset, None)
        raw = dashes
        if not isinstance(raw, (list, tuple)):
            raise ValueError("patch dashes are not a sequence")
        raw = (list.__getitem__(raw, slice(None))
               if isinstance(raw, list)
               else tuple.__getitem__(raw, slice(None)))
    if len(raw) > 32:
        raise ValueError("patch dashes are unbounded")
    clean = tuple(
        None if d is None else _finite_dim(d) for d in raw)
    if any(d is not None and d < 0 for d in clean):
        raise ValueError("patch dashes must be non-negative")
    if clean and all(d == 0 for d in clean if d is not None) \
            and any(d is not None for d in clean):
        # an all-zero dash pattern is an invisible edge
        raise ValueError("patch dashes are invisible")
    return (offset, clean) if pair else clean


def rect(*args, **kwargs):
    plt()
    return _patches.Rectangle(*_check_patch_args(args),
                              **_check_patch_kwargs(kwargs))


def fancy_box(*args, **kwargs):
    plt()
    return _patches.FancyBboxPatch(
        *_check_patch_args(args, fancy=True),
        **_check_patch_kwargs(kwargs))
