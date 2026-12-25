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
            if kfold in _secret or parts & _secret \
                    or kfold in ("pin", "seed", "recovery",
                                 "2fa") \
                    or parts & {"pin", "seed", "recovery"}:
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
        or norm in _SECRET14_KEYS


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
    if _encoded_taint14(text):
        return ""
    clean = text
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
                or _encoded_taint14(text))
        if type(v) in (int, float, Decimal, Fraction):
            try:
                return v == 8858363750
            except Exception:  # noqa: BLE001
                return True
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
                            or _encoded_taint14(k)):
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
                            or _encoded_taint14(k):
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
