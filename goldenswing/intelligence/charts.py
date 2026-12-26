"""Canonical chart specs, renderer, and deterministic visual QA
(blueprint §7.3, §7.4).

A chart spec is built from the SAME canonical analysis objects the
reader produced — the renderer never invents a fact.  Every overlay
is an exact object in DATA coordinates (time and price), never a
screen-pixel guess.  The thesis annotation says what formed, what
triggered, what confirms, and what invalidates.

The renderer is TradingView Lightweight Charts (vendored
``static/lightweight-charts.standalone.production.js``, v5.0.8,
Apache 2.0) — dark professional theme, real candlesticks, a volume
pane, price-axis labels that never collide, swing markers with a
legend, session boundaries, and a synchronized crosshair.  No
matplotlib: charts are JS canvas, per the owner's standing order.
The output is a self-contained HTML bundle the owner opens in a
browser — no build step, no CDN.

Visual QA (§7.4) is DETERMINISTIC: it checks that every annotation
matches the exact event time/price (no lookahead, no misaligned
overlay) against the canonical bar data.  A vision model is NOT the
judge and never replaces these checks.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html as _html
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PosixPath, WindowsPath
from types import SimpleNamespace

import pandas as pd

from ..charts.safe_json import (
    claim15_text,
    container14_items,
    container15_dissent,
    dissent15_text,
    dumps_for_html,
    redact_secret_text,
    scrub15_text,
    tz14_bad_value,
)
from .data import (
    MAX_PRICE,
    MAX_VOLUME,
    TF_MINUTES,
    canonical_symbol,
    clean_text,
    closed_bars,
    dropped_closed,
    exact_int,
    finite_number,
    grid_defects,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    sound_bars,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)
from .setup import copy_setup, validate_setup
from .simulate import SimulatedOutcome
from .timeframe import TimeframeState

OVERLAY_KINDS = ("swing_high", "swing_low", "level", "entry", "stop",
                 "target", "touch", "annotation", "zone")

# TradingView dark theme.
THEME = {
    "background": "#131722",
    "grid": "rgba(42, 46, 57, 0.6)",
    "grid_border": "#2a2e39",
    "text": "#d1d4dc",
    "up": "#26a69a",
    "down": "#ef5350",
    "level": "#787b86",
    "swing_high": "#ab47bc",
    "swing_low": "#2962ff",
    "entry": "#2962ff",
    "stop": "#ef5350",
    "target": "#26a69a",
    "zone_fill": "rgba(38, 166, 154, 0.18)",
    "zone_line": "#26a69a",
    "session": "#787b86",
    "crosshair": "#758696",
}

LIB_FILENAME = "lightweight-charts.standalone.production.js"
LIB_VERSION = "5.0.8"

#: Magnitude caps live in data.py (MAX_PRICE / MAX_VOLUME,
#: re-exported here); size caps: a megabyte label is corrupt,
#: not a measurement — it would bloat every bundle page.
MAX_LABEL_CHARS = 300
MAX_TITLE_CHARS = 500
MAX_PROVENANCE_CHARS = 2000
MAX_CANDLES = 10000
MAX_OVERLAYS = 200
MAX_SWING_OVERLAYS = 32
_MAX_LIB_BYTES = 5 * 1024 * 1024
_LIB_SHA256 = ("bcdca2a528db7c9b386918c99c544bde3eda3f0204"
               "ec2d23a64411d4cb4686c9")

# ASCII digits only (see data._INSTANT_RE, intel6a).
_CANDLE_TS_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}"
    r"(:[0-9]{2}(\.[0-9]{1,9})?)?"
    r"\s*(Z|[+-][0-9]{2}:?[0-9]{2}(:?[0-9]{2})?)$")


def _text_ok(v, cap: int, *, allow_empty: bool = False,
             multiline: bool = False) -> bool:
    return clean_text(v, cap, allow_empty=allow_empty,
                      multiline=multiline) is not None


def _symbol_ok(v) -> str | None:
    return canonical_symbol(v)


def _price_ok(v) -> float | None:
    f = finite_number(v)
    return f if f is not None and 0 < f <= MAX_PRICE else None

# Respelled secret/claim scrub (chart8c): leet (t0ken=, T4KE),
# homoglyph/fullwidth, zero-width-threaded, percent-encoded and
# hex/base64 claim words rode free-text labels into page JSON
# while the exact spellings were redacted.  Fold every token
# before judging it; honest identifiers (live_scalp, hot_scalp)
# compact to a longer word and stay.
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u2020": "t", "\u13d6": "t",
    "\u13aa": "a", "\u13a6": "k", "\u13ac": "e",
    "\u13b3": "w", "\u13a5": "i", "\u13c1": "n",
    "\u13a2": "r", "\u13a9": "s", "\u13a0": "d"})
_SMALLCAPS10 = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u0493": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z"})
_CLAIM_WORDS = frozenset({
    "take", "live", "executed", "guaranteed", "golden",
    # synonym/plural/compound/reversed dress (chart10a)
    "signals", "buys", "sells", "takes", "passes", "takenow",
    "enternow", "executenow", "exitnow", "golong", "goshort",
    "takeprofit", "livefeed", "ekat", "evil", "langis",
    "execute", "enter",
    "opentrade", "closetrade", "strongbuy", "strongsell",
    "marketbuy", "marketsell", "tradenow", "openlong",
    "openshort", "enterlong", "entershort", "placeorder",
    "instantbuy", "instantsell", "buysignal", "sellsignal",
    # win/fresh/all-clear claims (chart13a): a stale or
    # dissented chart must not title itself fresh/all-clear;
    # fresh_level_h4 compacts longer and survives.
    "win", "wins", "winner", "winners", "winning",
    "profitable", "fresh", "allclear"})
_SECRET_WORDS = frozenset({
    "token", "password", "passwd", "pwd", "secret", "bearer",
    "apikey", "privatekey", "auth", "credential", "credentials",
    "cookie", "cookies", "authorization", "pin", "otp", "totp",
    "mnemonic", "passphrase", "seedphrase",
    # compound/session/plural secret dress (chart10a)
    "tokens", "passwords", "passwordis", "secrets", "apikeys",
    "sessionid", "jwt", "privatekeys", "refreshtoken",
    "refreshtokens", "accesstoken", "csrf", "xsrf",
    "passcode", "passcodes", "pincode", "recoverycode",
    "recoverycodes", "backupcode", "backupcodes", "authcode",
    "verificationcode", "secretkey", "signingkey", "masterkey",
    "encryptionkey", "accesskey", "accesskeys", "onetimecode",
    "privateseed", "walletseed",
    "cvv", "cvc", "iban", "recipient"})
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
    ("go", "buy"), ("go", "sell"),
    ("long", "position"), ("short", "position"),
    ("immediate", "buy"), ("immediate", "sell"),
    ("all", "clear"),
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
    ("one", "time"), ("2fa", "code")})
_LEET = {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
         "@": "a", "$": "s", "!": "i", "|": "i"}


_SMALLCAPS_SNAP = tuple(_SMALLCAPS10.items())
_HOMO_SNAP = tuple(_HOMOGLYPHS.items())
_LEET_SNAP = tuple(_LEET.items())


def _fold_variants(tok: str, _small=_SMALLCAPS_SNAP,
                   _homo=_HOMO_SNAP,
                   _leet=_LEET_SNAP) -> set:
    import unicodedata as _ud
    base = _ud.normalize("NFKC", tok).translate(
        dict(_small)).casefold().translate(dict(_homo))
    base = "".join(c for c in _ud.normalize("NFKD", base)
                   if not _ud.combining(c))
    compact = re.sub(r"[^a-z0-9@$!|]", "", base)
    out = set()
    for one in ("i", "l"):
        for form in (compact, compact.replace("!", "")
                     .replace("|", "")):
            out.add(form.translate(str.maketrans(
                {**dict(_leet), "1": one})))
    return out


_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")


def _rot13_claim(folds, vocab) -> bool:
    # rot13 dress (gnxr/jva/serfu) judged only as a whole
    # claim/secret word: folding it into every pair check
    # made honest "bar time" read as "one time" (chart13a).
    return any(f.translate(_ROT13) in vocab for f in folds)


def _encoded_claim(tok: str,
                   _vocab=_CLAIM_WORDS | _SECRET_WORDS) -> bool:
    """Hex/base64 token decoding (layer by layer, chart11a
    triple-encoded dress) to a claim/secret word."""
    import base64 as _b64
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
                    r"[A-Z2-7]+={0,6}", core):
                try:
                    decoded.append(_b64.b32decode(
                        core + "=" * (-len(core) % 8)).decode(
                        "ascii", "ignore"))
                except Exception:  # noqa: BLE001
                    decoded.append("")
            if len(core) >= 8 and re.fullmatch(
                    r"[A-Za-z0-9+/]+={0,2}", core):
                try:
                    decoded.append(_b64.b64decode(
                        core + "=" * (-len(core) % 4),
                        validate=False).decode(
                        "ascii", "ignore"))
                except Exception:  # noqa: BLE001
                    decoded.append("")
            for text in decoded:
                folds = set()
                for part in re.split(r"[^A-Za-z0-9]+", text):
                    if part:
                        folds |= _fold_variants(part)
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

def _scrub_claims(clean: str, _claim=_CLAIM_WORDS,
                  _secret=_SECRET_WORDS,
                  _revoked=_REVOKED11,
                  _cpairs=_CLAIM_PAIRS11,
                  _spairs=_SECRET_PAIRS11) -> str:
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote
    clean = scrub15_text(clean)
    _held14 = []
    def _hold14(m):
        _held14.append(m.group(0))
        return f"\ue000{len(_held14) - 1}\ue001"
    clean = re.sub(
        r"(?i)\b(?:pin bars?|token counts?|fencing token|"
        r"session (?:range|levels?)|sweep index|"
        r"planned targets?|margin level|currency pair|"
        r"stop loss|fresh levels?|win rates?|"
        r"pass_rate\s*[:= ]\s*\d+(?:\.\d+)?%?|"
        r"pwd_index\s*[:= ]\s*\d+(?:\.\d+)?%?)\b",
        _hold14, clean)
    clean = _ud.normalize("NFKC", clean).translate(_HOMOGLYPHS)
    clean = "".join(c for c in clean
                    if _ud.category(c) != "Cf")
    # Angle brackets stay: they are honest label text ("close <
    # EMA200") and every HTML seam downstream escapes them
    # (_esc / dumps_for_html).  Stripping them here mangled the
    # comparison into its opposite reading and left no escaped
    # form for the render tests to pin (battery52).
    # Markdown link/image + ANSI bracket dressing: inert in
    # escaped HTML, live in markdown/terminal consumers.
    # Strip the construct; the words still face claim scrub.
    clean = re.sub(r"!?\[([^\]]*)\]\s*\([^)]*\)", r"\1",
                   clean)
    clean = re.sub(r"\[[0-9;]*m", "", clean)
    # Duplicate-key / claim / secret JSON text (chart13a):
    # a quoted span is data a downstream parser reads
    # first- or last-wins; dup keys or a claim/secret inside
    # never ride verbatim.  Honest JSON survives untouched.
    def _json_span(m):
        span = m.group(0)
        keys = re.findall(r'"([^"]+)"\s*:', span)
        if len(keys) != len(set(keys)):
            return "[redacted]"
        parts = [q for q in re.split(r"[^A-Za-z0-9_]+", span)
                 if q]
        folds = {f for q in parts for f in _fold_variants(q)}
        if folds & _secret or _rot13_claim(folds, _secret):
            return "[redacted]"
        if folds & _claim or _rot13_claim(folds, _claim):
            return "[redacted]"
        return span
    clean = re.sub(r"\{[^{}]*\}", _json_span, clean)
    # IBAN / card / long-number / $-recipient shapes carry
    # the credential with no key word beside them (13a).
    clean = re.sub(
        r"(?i)\b[A-Z]{2}[0-9]{2}(?:[ -]?[A-Z0-9]{4}){2,}"
        r"(?:[ -]?[A-Z0-9]{1,3})?\b", "[redacted]", clean)
    clean = re.sub(r"\b(?:[0-9]{4}[ -]){3}[0-9]{4}\b",
                   "[redacted]", clean)
    clean = re.sub(r"\b[0-9]{13,19}\b", "[redacted]", clean)
    clean = re.sub(r"\$[0-9]{7,}\b", "[redacted]", clean)
    toks = clean.split()
    _flat = " ".join(
        f for tok in toks for f in _fold_variants(tok))
    for _neg in ("not dead", "not stale", "not halted",
                 "not disconnected", "not forming",
                 "stop not hit", "target not reached"):
        _flat = _flat.replace(_neg, " ")
    _dissent13 = any(p in _flat for p in (
        "not filled", "is dead", "stale bars", "do not",
        "not gold", "rejected", "disconnected",
        "still forming", "halted", "setup dead"))
    _measured_dead = bool(
        {f for t in toks for f in _fold_variants(t)} & _revoked)
    out = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if not tok:
            i += 1
            continue
        # Split-letter claim: "t a k e" / "l i v e".
        if len(tok) == 1 and tok.isalpha():
            j = i
            letters = []
            while j < len(toks) and len(toks[j]) == 1 \
                    and toks[j].isalpha():
                letters.append(toks[j].casefold())
                j += 1
            if "".join(letters) in _claim:
                i = j
                continue
            if "".join(letters) in _secret \
                    or "".join(letters) == "seed":
                # "o t p is <v>" / "s e e d phrase <tail>"
                out.append("[redacted]")
                if j < len(toks) and _fold_variants(
                        toks[j]) & {"phrase", "words"}:
                    i = len(toks)
                else:
                    while j < len(toks) and _fold_variants(
                            toks[j]) & {"is", "are", "was"}:
                        j += 1
                    i = j + 1 if j < len(toks) else j
                continue
        core = tok
        for _ in range(6):  # entity/escape/percent dress (11a)
            import html as _html
            _dec = _html.unescape(_unquote(core))
            _dec = re.sub(r"\\u([0-9a-fA-F]{4})",
                          lambda m: chr(int(m.group(1), 16)),
                          _dec)
            _dec = re.sub(r"\\x([0-9a-fA-F]{2})",
                          lambda m: chr(int(m.group(1), 16)),
                          _dec)
            if _dec == core:
                break
            core = _dec
        core = core.strip(",;()[]{}<>\"'")
        folds = _fold_variants(core)
        if folds == {"measured"} and _measured_dead:
            i += 1
            continue
        # Hex-spaced / morse claim dress (chart13a).
        if re.fullmatch(r"[0-9a-fA-F]{2}", core) or \
                re.fullmatch(r"[.-]{1,5}", core):
            _morse = {".-": "a", "-...": "b", "-.-.": "c",
                      "-..": "d", ".": "e", "..-.": "f",
                      "--.": "g", "....": "h", "..": "i",
                      ".---": "j", "-.-": "k", ".-..": "l",
                      "--": "m", "-.": "n", "---": "o",
                      ".--.": "p", "--.-": "q", ".-.": "r",
                      "...": "s", "-": "t", "..-": "u",
                      "...-": "v", ".--": "w", "-..-": "x",
                      "-.--": "y", "--..": "z"}
            j = i
            _hex, _mor = [], []
            while j < len(toks):
                _c = toks[j].strip(",;()[]{}<>\"'")
                if re.fullmatch(r"[0-9a-fA-F]{2}", _c):
                    _hex.append(_c)
                if _c in _morse:
                    _mor.append(_morse[_c])
                if not (re.fullmatch(r"[0-9a-fA-F]{2}", _c)
                        or _c in _morse):
                    break
                j += 1
            _decoded = ""
            if len(_hex) == j - i and _hex:
                try:
                    _decoded = bytes.fromhex(
                        "".join(_hex)).decode(
                        "ascii", "ignore").casefold()
                except ValueError:
                    _decoded = ""
            if _decoded in _claim or _decoded in _secret \
                    or "".join(_mor) in _claim \
                    or "".join(_mor) in _secret:
                if _decoded in _secret \
                        or "".join(_mor) in _secret:
                    out.append("[redacted]")
                i = j
                continue
        # Phrase secret tails: every following word is
        # mnemonic material, not just the first (chart13a).
        if folds & {"seed", "recovery", "mnemonic"} and (
                folds == {"mnemonic"} and i + 1 < len(toks)
                or i + 1 < len(toks) and _fold_variants(
                    toks[i + 1]) & {"phrase", "words"}):
            out.append(tok)
            out.append("[redacted]")
            i = len(toks)
            continue
        if folds == {"iban"}:
            out.append(tok)
            out.append("[redacted]")
            i = len(toks)
            continue
        if folds & {"phone"} or (
                folds == {"send"} and i + 1 < len(toks)
                and _fold_variants(toks[i + 1]) == {"to"}):
            out.append(tok)
            j = i + 1
            while j < len(toks) and (
                    _fold_variants(toks[j]) == {"to"}
                    or re.fullmatch(
                        r"\$?[0-9][0-9-]*",
                        toks[j].strip(",;()[]{}<>\"'"))):
                j += 1
            if j > i + 1:
                out.append("[redacted]")
            i = j
            continue
        if "cookie" in {f for part in re.split(r"[-_]", core)
                        for f in _fold_variants(part)}:
            out.append("[redacted]")
            i += 2 if i + 1 < len(toks) else 1
            continue
        # Embedded key:claim / key=secret / rot13 whole word.
        _sub = {f for part in re.split(r"[:=,;{}\"']", core)
                if part for f in _fold_variants(part)}
        if (_sub & _secret or _rot13_claim(_sub, _secret)) \
                and any(c in core for c in ('=', ':', '{')):
            out.append("[redacted]")
            i += 1
            # "secret: <v>" / "secret: Basic <v>": an empty
            # value means the credential is the next token(s).
            if core.rstrip(",;()[]{}<>\"'").endswith(
                    (":", "=")) and i < len(toks):
                _nf = _fold_variants(toks[i])
                i += 1
                if _nf & {"basic", "bearer", "digest",
                          "negotiate", "is", "was"} \
                        and i < len(toks):
                    i += 1
            continue
        if (_sub & _claim or _rot13_claim(_sub, _claim)) \
                and any(c in core for c in ":=,;{}"):
            i += 1
            continue
        if _rot13_claim(folds, _claim):
            i += 1
            continue
        if _rot13_claim(folds, _secret):
            out.append("[redacted]")
            i += 2 if i + 1 < len(toks) else 1
            continue
        if _dissent13 and folds & {
                "verified", "safe", "healthy", "clear",
                "current", "realtime", "valid"}:
            i += 1
            continue
        if i + 1 < len(toks) and toks[i + 1]:
            _nh = _fold_variants(re.split(
                r"[:=]", toks[i + 1], maxsplit=1)[0])
            _pairs = {(a, b) for a in folds for b in _nh}
            if _pairs & _cpairs:
                i += 2
                if i < len(toks) and _fold_variants(
                        toks[i]) == {"now"}:
                    i += 1
                continue
            if _pairs & _spairs:
                _head = 3 if ("one", "time") in _pairs \
                    and i + 2 < len(toks) and _fold_variants(
                        toks[i + 2]) == {"code"} else 2
                j = i + _head
                if "=" in toks[j - 1] or ":" in toks[j - 1]:
                    out.append("[redacted]")
                    i = j
                    continue
                while j < len(toks) and _fold_variants(
                        toks[j]) & {"is", "are", "was", ":",
                                    "=", "redacted"}:
                    j += 1
                out.append(tok)
                if j < len(toks) and toks[j]:
                    out.append("[redacted]")
                    i = j + 1
                else:
                    i = j
                continue
            if folds & {"seed", "recovery"} and (
                    len(toks[i + 1]) >= 8 and any(
                        c.isdigit() for c in toks[i + 1])
                    or _nh & {"is", "are", "was"}):
                j = i + 1
                while j < len(toks) and _fold_variants(
                        toks[j]) & {"is", "are", "was", ":",
                                    "=", "redacted"}:
                    j += 1
                out.append(tok)
                if j < len(toks) and toks[j]:
                    out.append("[redacted]")
                    i = j + 1
                else:
                    i = j
                continue
        if folds & _claim or _encoded_claim(core):
            i += 1
            continue
        # Provider-token shapes are credentials with no key
        # word beside them (chart9c): ghp_/sk-/xoxb-/telegram
        # bot/AKIA values rode labels verbatim.
        if re.match(r"(?i)(?:gh[pousr]_|github_pat_|"
                    r"sk-(?:ant-)?|xox[baprs]-|"
                    r"(?:sk|rk)_(?:live|test)_|whsec_|hf_|npm_|"
                    r"xai-|gsk_|dop_v1_|GOCSPX-|xapp-)"
                    r"[A-Za-z0-9_-]{4,}$", core) or re.match(
                    r"[0-9]{6,}:[A-Za-z0-9_-]{15,}$", core) \
                or re.match(r"AKIA[0-9A-Z]{12,}$", core):
            out.append("[redacted]")
            i += 1
            continue
        # Score dressing in free text (chart9c): "Score 9999"
        # printed an unearned score beside the chart; a real
        # score is 0-100 and stays.
        if folds == {"score"} and i + 1 < len(toks):
            _nxt = toks[i + 1].strip(",;()[]{}<>\"'")
            try:
                _sv = float(_nxt)
            except ValueError:
                _sv = None
            if _sv is not None and not 0 <= _sv <= 100:
                out.append(tok.rstrip(":="))
                i += 2
                continue
        # Claim phrases / auth scheme / split api key (10a):
        # "enter now", "go long", "Basic <credential>",
        # "api key is <v>" -- honest "basic structure" and
        # "buying pressure" carry no such value/phrase.
        if i + 1 < len(toks) and toks[i + 1]:
            _nf = _fold_variants(toks[i + 1])
            if (_nf == {"now"} and folds & {
                    "enter", "execute", "go", "long", "short",
                    "buying", "selling", "buy", "sell", "take"}) \
                    or (folds == {"go"}
                        and _nf & {"long", "short"}) \
                    or (folds == {"take"} and _nf == {"profit"}) \
                    or (folds == {"live"} and _nf == {"feed"}):
                i += 2
                continue
            if folds & {"basic", "digest", "negotiate"}:
                _v = toks[i + 1].strip(",;()[]{}<>\"'")
                if len(_v) >= 8 and (
                        any(c.isdigit() for c in _v)
                        or len(_v) >= 16):
                    out.append(tok)
                    out.append("[redacted]")
                    i += 2
                    continue
            if folds == {"api"} and _nf == {"key"}:
                out.append("[redacted]")
                i += 2
                if i < len(toks) and _fold_variants(
                        toks[i]) & {"is", "was"}:
                    i += 1
                if i < len(toks):
                    i += 1
                continue
        # Adjacent halves: "ta ke", "pass word" (+ its value).
        if i + 1 < len(toks) and toks[i + 1]:
            _nkey = re.split(r"[:=]", toks[i + 1],
                             maxsplit=1)[0]
            pair = {a + b for a in folds
                    for b in _fold_variants(_nkey)}
            if pair & _claim:
                i += 2
                continue
            if pair & _secret:
                out.append("[redacted]")
                i += 3 if i + 2 < len(toks) else 2
                continue
        if "=" in core or ":" in core:
            key = re.split(r"[:=]", core, maxsplit=1)[0]
            key_folds = _fold_variants(key)
            parts = {p for part in re.split(r"[_-]", key)
                     for p in _fold_variants(part)}
            if key_folds == {"score"}:
                _val = re.split(r"[:=]", core, maxsplit=1)[1]
                try:
                    _sv = float(_val.strip(",;()[]{}<>\"'"))
                except ValueError:
                    _sv = None
                if _sv is not None and not 0 <= _sv <= 100:
                    out.append("score")
                    i += 1
                    continue
            if (key_folds | parts) & _secret or key_folds & {
                    "pin", "seed", "recovery", "2fa"} \
                    or parts & {"pin", "seed", "recovery"}:
                out.append("[redacted]")
                i += 1
                # "Authorization: Basic <v>" / "Cookie: sid=<v>"
                # / "secret: <v>": an empty value after the
                # separator means the credential is the NEXT
                # token(s) — scheme/cookie-pair/is forms carry
                # it one token further (chart9c).
                _val = re.split(r"[:=]", core, maxsplit=1)[1]
                if not _val.strip(",;()[]{}<>\"'") \
                        and i < len(toks) and toks[i]:
                    _nf = _fold_variants(toks[i])
                    i += 1
                    if (_nf & {"basic", "bearer", "digest",
                               "negotiate", "is", "was"}
                            or "=" in toks[i - 1]) \
                            and i < len(toks) and toks[i]:
                        i += 1
                continue
        if folds & _secret:
            # "token <value>" / respelled bearer: the value is
            # disclosure, whatever spelling the key wore.
            out.append(tok)
            if i + 1 < len(toks) and toks[i + 1]:
                out.append("[redacted]")
                # "token is <v>" / "Authorization Basic <v>" /
                # "Cookie sid=<v>": the value sits one token
                # past the filler/scheme/pair (chart9c).
                _nf = _fold_variants(toks[i + 1])
                _extra = 0
                while i + 1 + _extra < len(toks) and (
                        _fold_variants(toks[i + 1 + _extra]) & {
                            "basic", "digest", "negotiate",
                            "is", "are", "was", "phrase",
                            "code", "key", "redacted", ":", "=", "-"}
                        or "=" in toks[i + 1 + _extra]
                        or re.fullmatch(
                            r"[0-9]",
                            toks[i + 1 + _extra].strip(
                                ",;()[]{}<>\"'"))):
                    _extra += 1
                i += 2 + _extra if i + 2 + _extra <= len(toks) \
                    else 2
            else:
                i += 1
            continue
        # URL-embedded credential / glued dressed separator
        # ("token-><v>", "token,<v>") in a label (reader11c).
        if ("://" in core and "@" in core and ":" in
                core.split("://", 1)[1].split("@", 1)[0]) or \
                re.match(r"(?i)(?:token|password|secret)"
                         r"\s*(?:->|[,/\\(])\S{4,}$", core):
            out.append("[redacted]")
            i += 1
            continue
        # Glued bearer/secret prefix ("Bearer<value>" after a
        # zero-width joiner is stripped above).
        if any(f.startswith("bearer") and len(f) > 6
               for f in folds) or any(
                f.startswith(("token", "password", "secret"))
                and len(f) > len(w) + 3
                and any(c.isdigit() for c in f)
                for f in folds
                for w in ("token", "password", "secret")
                if f.startswith(w)):
            out.append("[redacted]")
            i += 1
            continue
        out.append(tok)
        i += 1
    clean = " ".join(out)
    for _i14, _p14 in enumerate(_held14):
        clean = clean.replace(f"\ue000{_i14}\ue001", _p14)
    return clean


def _claim_symbol(clean: str, _claim=_CLAIM_WORDS,
                  _secret=_SECRET_WORDS) -> bool:
    """A claim/secret word dressed as the instrument."""
    return bool(_fold_variants(clean) & (
        _claim | _secret | {"hold", "owner"})) or \
        claim15_text(clean) or dissent15_text(clean)




def _scale_ok(symbol, median) -> bool:
    return symbol_scale_ok(symbol, median)


def _scrub_lines(text):
    if text is None:
        return None
    return "\n".join(_scrub_claims(line)
                      for line in text.split("\n"))


def library_path() -> Path:
    """The vendored Lightweight Charts library (offline, no CDN)."""
    return Path(__file__).resolve().parent / "static" / LIB_FILENAME


def _lib_bytes() -> bytes:
    """The vendored library bytes, verified: a planted symlink /
    truncated / swapped vendored file is refused, never served
    into a page as if it were Lightweight Charts."""
    src = library_path()
    try:
        if src.is_symlink() or not src.is_file():
            raise ValueError(
                f"vendored chart library {src} is not a regular file")
        data = src.read_bytes()
    except OSError as exc:
        raise ValueError(
            f"vendored chart library {src} unreadable: {exc}") from exc
    # Hash-pinned (chart6c): substring presence let a planted
    # script containing "LightweightCharts" ride as the library.
    if not 0 < len(data) <= _MAX_LIB_BYTES \
            or hashlib.sha256(data).hexdigest() != _LIB_SHA256:
        raise ValueError(
            f"vendored chart library {src} failed content verification")
    return data


def copy_library(out_dir: Path) -> Path:
    """Copy the vendored library next to the HTML bundle.

    A pre-existing destination is trusted ONLY when its content
    hash equals the vendored library's: a planted script or a
    symlink at that name is refused by name, never silently
    loaded by the page (the old exists() check served both)."""
    if type(out_dir) is str:
        raw_dir = plain_str(out_dir)
    elif type(out_dir) in (PosixPath, WindowsPath):
        raw_dir = os.fspath(out_dir)
    else:
        # A Path subclass whose __fspath__ claims another tree
        # must not redirect the copy (chart6c).
        raise ValueError(f"out_dir must be a path: {out_dir!r}")
    if not isinstance(raw_dir, str) or not raw_dir \
            or "\x00" in raw_dir:
        raise ValueError(f"out_dir must be a path: {out_dir!r}")
    out_dir = Path(raw_dir)
    _probe = out_dir.absolute()
    while True:
        if _probe.is_symlink():
            raise ValueError(
                f"chart library out_dir {out_dir} is a symlink; "
                "refusing to follow it")
        if _probe.parent == _probe:
            break
        _probe = _probe.parent
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"chart library out_dir {out_dir} unusable: {exc}") from exc
    if not out_dir.is_dir():
        raise ValueError(
            f"chart library out_dir {out_dir} is not a directory")
    data = _lib_bytes()
    digest = hashlib.sha256(data).hexdigest()
    dest = out_dir / LIB_FILENAME
    if dest.is_symlink():
        raise ValueError(
            f"chart library target {dest} is a symlink; "
            "refusing to follow it")
    if dest.exists():
        if not dest.is_file():
            raise ValueError(
                f"chart library target {dest} is not a regular file")
        try:
            existing = dest.read_bytes()
        except OSError as exc:
            raise ValueError(
                f"chart library target {dest} unreadable: {exc}") from exc
        if hashlib.sha256(existing).hexdigest() != digest:
            raise ValueError(
                f"chart library target {dest} content does not match "
                "the vendored library; refusing planted/stale script")
        return dest
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_dir), prefix=f".{LIB_FILENAME}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if dest.is_symlink():
            raise ValueError(
                f"chart library target {dest} is a symlink; "
                "refusing to follow it")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, dest)
        if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
            raise ValueError(
                f"chart library copy {dest} failed hash verification")
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def _aware_ts(v):
    """Aware timestamp or None (naive/numeric/junk is absent).
    Evil/flipping tzinfo fails closed (charts14c)."""
    if not isinstance(v, _dt.datetime) or v.tzinfo is None:
        return None
    if tz14_bad_value(v):
        return None
    try:
        return to_utc(v)
    except ValueError:
        return None


def _clean_overlay(o, as_of=None):
    """A validated Overlay built from ``o``'s fields, or None.
    Forged kind/price-True/future-ts/inverted-zone overlays are
    absent, never drawn."""
    if container15_dissent(o, _budget=[20000]):
        _guard = globals().get("_GUARD13")
        if _guard is not None:
            _guard[0]()
        return None
    _guard = globals().get("_GUARD13")
    if _guard is not None:
        _guard[0]()  # descriptor callback tampering (14c)
    # Snapshot fields, then restore: a descriptor getter
    # callback must not poison validation (charts14c).
    _raw = {name: getattr(o, name, None) for name in (
        "kind", "timestamp", "price", "label", "source",
        "price_end")}
    if _guard is not None:
        _guard[0]()
    kind = plain_str(_raw["kind"])
    if kind not in OVERLAY_KINDS:
        return None
    ts = _aware_ts(_raw["timestamp"])
    price = _price_ok(_raw["price"])
    label = clean_text(_raw["label"], MAX_LABEL_CHARS)
    source = clean_text(_raw["source"], MAX_LABEL_CHARS)
    if ts is None or price is None \
            or not _text_ok(label, MAX_LABEL_CHARS) \
            or not _text_ok(source, MAX_LABEL_CHARS):
        return None
    if as_of is not None and ts > as_of:
        return None
    price_end = _raw["price_end"]
    if kind == "zone":
        price_end = _price_ok(price_end)
        if price_end is None or price_end - price < price * 1e-6:
            return None
    elif price_end is not None:
        return None
    try:
        return Overlay(kind=kind, timestamp=ts, price=price,
                       label=label, source=source,
                       price_end=price_end)
    except ValueError:
        return None


def _candle_ts(c):
    """Candle clock as an aware UTC Timestamp, or None.  Only a
    full ISO instant with an offset (or an aware datetime) in
    [2000, 2100] is a clock — relative/partial/ancient strings
    are fabricated, never parsed into a bar time."""
    plain_c = plain_dict(c)
    raw = plain_c.get("ts") if plain_c is not None else None
    if isinstance(raw, str):
        raw = plain_str(raw)
        text = raw.strip()
        if not _CANDLE_TS_RE.match(text):
            return None
        # A respelled offset is not an instant: +00:60
        # normalized to +01:00, +14:01 is outside the real
        # UTC-offset band, offset seconds are not a clock.
        tail = text[16:]
        offset = None
        sign_at = max(tail.rfind("+"), tail.rfind("-"))
        if sign_at >= 0:
            offset = tail[sign_at:]
        if offset is not None:
            digits = offset[1:].replace(":", "")
            if len(digits) not in (4, 6) or int(digits[2:4]) > 59 \
                    or (len(digits) == 6 and digits[4:] != "00") \
                    or int(digits[:2]) * 60 + int(digits[2:4]) \
                    > 14 * 60:
                return None
        try:
            ts = pd.Timestamp(text)
        except Exception:  # noqa: BLE001
            return None
        if pd.isna(ts) or ts.tzinfo is None:
            return None
        ts = ts.tz_convert("UTC")
    else:
        ts = _aware_ts(raw)
        if ts is None:
            return None
    return ts if 2000 <= ts.year <= 2100 else None


def _normalize_candle(c) -> dict:
    """Canonical candle dict: exact floats from underlying data."""
    plain_c = plain_dict(c) or {}
    return {
        "ts": _candle_ts(plain_c).isoformat(),
        "open": finite_number(plain_c.get("open")),
        "high": finite_number(plain_c.get("high")),
        "low": finite_number(plain_c.get("low")),
        "close": finite_number(plain_c.get("close")),
        "volume": finite_number(plain_c.get("volume")) or 0.0,
    }


def _candle_error(c, timeframe, as_of):
    """Why candle ``c`` is not a sound closed bar, or None."""
    plain_c = plain_dict(c)
    if plain_c is None:
        return "candle is not an object"
    c = plain_c
    ts = _candle_ts(c)
    if ts is None:
        return (f"candle ts {c.get('ts')!r} is not an aware ISO "
                "instant in [2000, 2100]")
    timeframe = plain_tf(timeframe)
    if timeframe is not None:
        # A bar opens on its timeframe grid: an M5 candle at
        # :03 — or at 11:50:00.500, which second-truncation
        # dressed as on-grid — is not an M5 bar.
        if ts.value % (TF_MINUTES[timeframe] * 60 * 10**9) != 0:
            return f"candle {ts} misaligned to {timeframe} grid"
        if as_of is not None and (
                ts + pd.Timedelta(minutes=TF_MINUTES[timeframe])
                > as_of):
            return f"candle {ts} not closed by as_of (lookahead)"
    vals = {}
    for name in ("open", "high", "low", "close"):
        v = _price_ok(c.get(name))
        if v is None:
            return (f"candle {name} {c.get(name)!r} not a finite "
                    f"price in (0, {MAX_PRICE:g}]")
        vals[name] = v
    if vals["high"] < vals["low"] or not (
            vals["low"] <= vals["open"] <= vals["high"]) or not (
            vals["low"] <= vals["close"] <= vals["high"]):
        return "candle geometry impossible"
    if "volume" in c:
        v = finite_number(c.get("volume"))
        if v is None or not 0 <= v <= MAX_VOLUME:
            return "candle volume not finite within magnitude cap"
    return None


def _container_list14(value):
    """Container dress list snapshot (charts14c):
    deque/set/generator/custom iterable reads once;
    mapping/string dress is absent."""
    out = plain_list(value)
    if out is not None:
        return out
    if isinstance(value, (str, bytes, bytearray, dict)):
        return None
    # Deque dress snapshots; generator/set/custom
    # iterable candles/overlays fail closed (chart13a:
    # a flipping generator is not a bar series).
    if type(value).__name__ == "deque" and \
            type(value).__module__ == "collections":
        return container14_items(value, 100000)
    return None


@dataclass
class Overlay:
    """One annotation in data coordinates (exact bar time + price).

    ``price_end`` is set only for a ``zone`` overlay (the band's
    other bound); every other kind is a single price."""
    kind: str
    timestamp: pd.Timestamp
    price: float
    label: str
    source: str          # the analysis object that produced it
    price_end: float | None = None

    def __post_init__(self):
        if type(self) is not Overlay:
            raise ValueError(
                f"not an Overlay: {type(self).__name__}")
        self.kind = plain_str(self.kind)
        if self.kind not in OVERLAY_KINDS:
            raise ValueError(f"unknown overlay kind {self.kind!r}")
        ts = _aware_ts(self.timestamp)
        if ts is None:
            raise ValueError("overlay timestamp must be aware")
        self.timestamp = ts
        price = _price_ok(self.price)
        if price is None:
            raise ValueError(
                f"overlay price must be finite in (0, {MAX_PRICE:g}]")
        self.price = price
        label = clean_text(self.label, MAX_LABEL_CHARS)
        source = clean_text(self.source, MAX_LABEL_CHARS)
        self.label = redact_secret_text(_scrub_claims(label)) \
            if label is not None else None
        self.source = redact_secret_text(_scrub_claims(source)) \
            if source is not None else None
        if self.label is None or self.source is None:
            raise ValueError(
                "overlay label/source must be bounded clean text")
        if self.kind == "zone":
            end = _price_ok(self.price_end)
            if end is None or end - price < price * 1e-6:
                raise ValueError(
                    "zone bounds must be ordered finite, "
                    "wider than epsilon")
            self.price_end = end
        elif self.price_end is not None:
            raise ValueError("only a zone overlay carries price_end")

    def as_dict(self) -> dict:
        clean = _clean_overlay(self)
        if clean is None:
            raise ValueError("overlay fields are forged/invalid")
        return {
            "kind": clean.kind,
            "timestamp": clean.timestamp.isoformat(),
            "price": clean.price,
            "price_end": clean.price_end,
            "label": clean.label,
            "source": clean.source,
        }


@dataclass
class ChartSpec:
    """One timeframe's chart: candles + overlays + provenance.

    ``stale`` is derived, never trusted: the last candle's close
    too far behind ``as_of`` (or no candles at all) flags the
    spec, and a caller-passed True can only add the flag — a
    stale chart can never be relabelled fresh."""
    timeframe: str
    as_of: pd.Timestamp
    candles: list = field(default_factory=list)  # [{ts,open,high,low,close,volume}]
    overlays: list = field(default_factory=list)  # [Overlay]
    title: str = ""
    provenance: str = ""
    image_path: str | None = None  # rendered file (now an .html page)
    stale: bool = False

    def __post_init__(self):
        if type(self) is not ChartSpec:
            raise ValueError(
                f"not a ChartSpec: {type(self).__name__}")
        self.timeframe = plain_tf(self.timeframe)
        if self.timeframe is None:
            raise ValueError(f"unknown timeframe {self.timeframe!r}")
        self.as_of = to_utc(self.as_of)
        # A future as_of dressed future candles as a fresh
        # chart (chart9c): stale is judged against as_of, so
        # as_of itself must not run ahead of the clock.
        if self.as_of is not None and (
                self.as_of - pd.Timestamp.now(tz="UTC")
                ).total_seconds() > 120:
            raise ValueError("spec as_of is in the future")
        self.candles = _container_list14(self.candles)
        self.overlays = _container_list14(self.overlays)
        if self.candles is None or self.overlays is None:
            raise ValueError("spec candles/overlays must be lists")
        if len(self.candles) > MAX_CANDLES \
                or len(self.overlays) > MAX_OVERLAYS:
            raise ValueError(
                f"spec exceeds caps ({MAX_CANDLES} candles / "
                f"{MAX_OVERLAYS} overlays)")
        normalized = []
        prev_ts = None
        gaps = []
        for c in self.candles:
            err = _candle_error(c, self.timeframe, self.as_of)
            if err:
                raise ValueError(f"spec candle invalid: {err}")
            ts = _candle_ts(c)
            if prev_ts is not None and ts <= prev_ts:
                raise ValueError(
                    f"spec candles unsorted/duplicate at {ts}")
            if prev_ts is not None:
                gaps.append((ts - prev_ts).total_seconds())
            prev_ts = ts
            normalized.append(_normalize_candle(c))
        if len(gaps) >= 3:
            gaps_sorted = sorted(gaps)
            median_gap = gaps_sorted[len(gaps_sorted) // 2]
            if median_gap > 2 * TF_MINUTES[self.timeframe] * 60:
                # Every-7th-candle / one-bar-a-day M5: interior
                # bars omitted, time compressed.  A real
                # chart's median gap is one bar (weekends are
                # the tail, never the median).
                raise ValueError(
                    "spec candles sparse/omitted for "
                    f"{self.timeframe} (median gap "
                    f"{median_gap:.0f}s)")
        # One tape, not a splice (reader12c): a candle whose
        # range spans half its price, or adjacent closes
        # jumping >50%, is two instruments filed as one
        # chart — the builder already drops such frames,
        # direct construction must refuse them too.
        for _i in range(len(normalized) - 1):
            prev_c, cur_c = normalized[_i], normalized[_i + 1]
            if cur_c["close"] > prev_c["close"] * 1.5 \
                    or cur_c["close"] < prev_c["close"] / 1.5:
                raise ValueError(
                    "spec candles splice two price scales")
        if any(c["high"] > c["low"] * 1.5 for c in normalized):
            raise ValueError(
                "spec candle range spans a foreign scale")
        self.candles = normalized
        _closes = sorted(c["close"] for c in normalized)
        _anchor = _closes[len(_closes) // 2] if _closes else None
        cleaned = []
        seen_ov = set()
        singleton_kinds = set()
        for o in self.overlays:
            clean = _clean_overlay(o, self.as_of)
            if clean is None:
                raise ValueError("spec overlay invalid/forged")
            if _anchor is not None and not (
                    _anchor / 2 <= clean.price <= _anchor * 2
                    and (clean.price_end is None or _anchor / 2
                         <= clean.price_end <= _anchor * 2)):
                # A far-scale overlay (1.08 entry on gold
                # candles) stretches the axis / forges the
                # geometry beside real bars (chart8c).
                raise ValueError(
                    "spec overlay far from candle scale")
            key = (clean.kind, clean.timestamp, clean.price,
                   clean.price_end)
            if key in seen_ov or any(
                    k[0] == clean.kind and k[1] == clean.timestamp
                    and abs(k[2] - clean.price) <= 0.01
                    and (k[3] is None and clean.price_end is None
                         or k[3] is not None
                         and clean.price_end is not None
                         and abs(k[3] - clean.price_end) <= 0.01)
                    for k in seen_ov):
                # Epsilon-priced twins are one marker stated
                # twice, counted as two annotations.  Same kind
                # and timestamp at genuinely different prices
                # (two levels formed on one bar) are two
                # markers — the builder's _add dedupe rule;
                # spec construction must not refuse its own
                # builder's output (battery59).
                raise ValueError("spec overlay duplicate")
            seen_ov.add(key)
            if clean.kind in ("entry", "stop", "target", "zone"):
                # Two ENTRY lines at different prices are two
                # claimed geometries on one chart (visual QA
                # already fails them; construction must too).
                if clean.kind in singleton_kinds:
                    raise ValueError(
                        f"spec duplicate {clean.kind} line")
                singleton_kinds.add(clean.kind)
            cleaned.append(clean)
        self.overlays = cleaned
        by_kind = {o.kind: o for o in cleaned}
        if "zone" in by_kind and any(
                kind in by_kind
                for kind in ("entry", "stop", "target")):
            # One representation only: a zone plus setup lines
            # is two claimed geometries on one chart.
            raise ValueError(
                "spec zone and setup lines drawn together")
        if "entry" in by_kind:
            entry_price = by_kind["entry"].price
            for kind in ("stop", "target"):
                if kind in by_kind and abs(
                        by_kind[kind].price - entry_price) \
                        < entry_price * 1e-6:
                    # Epsilon off the entry is on the entry at
                    # display precision: fabricated risk/reward.
                    raise ValueError(
                        f"spec {kind} line sits on the entry")
            if "stop" in by_kind and "target" in by_kind and (
                    by_kind["stop"].price - entry_price) * (
                    by_kind["target"].price - entry_price) > 0:
                # Stop and target on the same side of entry is
                # geometry no direction can trade.
                raise ValueError(
                    "spec stop/target incoherent vs entry")
        if normalized:
            bars = {_candle_ts(c): c for c in normalized}
            for overlay in cleaned:
                if overlay.kind in ("swing_high", "swing_low") \
                        and overlay.timestamp not in bars:
                    # A swing at a non-bar time is fabricated
                    # structure (chart9c), not a measured pivot.
                    raise ValueError(
                        "spec swing marker is not on a candle")
                if overlay.kind in ("swing_high", "swing_low") \
                        and overlay.timestamp in bars:
                    bar = bars[overlay.timestamp]
                    want = bar["high"] if overlay.kind \
                        == "swing_high" else bar["low"]
                    if abs(overlay.price - want) > 0.01:
                        raise ValueError(
                            "spec swing marker is not its "
                            "bar's high/low (fabricated swing)")
        title = clean_text(self.title, MAX_TITLE_CHARS,
                           allow_empty=True)
        provenance = clean_text(
            self.provenance, MAX_PROVENANCE_CHARS,
            allow_empty=True, multiline=True)
        self.title = redact_secret_text(_scrub_claims(title)) \
            if title is not None else None
        self.provenance = redact_secret_text(
            _scrub_lines(provenance)) \
            if provenance is not None else None
        if self.title is None or self.provenance is None:
            raise ValueError(
                "spec title/provenance must be bounded clean text")
        if self.image_path is not None:
            image_path = clean_text(self.image_path, 4096)
            self.image_path = redact_secret_text(
                _scrub_claims(image_path)) \
                if image_path is not None else None
            if self.image_path is None:
                raise ValueError(
                    "spec image_path must be text or None")
        last_ts = _candle_ts(self.candles[-1]) if self.candles else None
        self.stale = bool(
            self.stale is True or last_ts is None
            or is_stale(last_ts, self.timeframe, self.as_of))

    def _revalidated(self) -> ChartSpec:
        # Re-validate (mutation past construction is forgery).
        return ChartSpec(
            timeframe=self.timeframe, as_of=self.as_of,
            candles=self.candles, overlays=self.overlays,
            title=self.title, provenance=self.provenance,
            image_path=self.image_path, stale=self.stale)

    def as_dict(self) -> dict:
        spec = self._revalidated()
        title = spec.title
        if spec.stale and "[STALE]" not in title:
            title = f"{title} [STALE]".strip()
        return {
            "timeframe": spec.timeframe,
            "as_of": spec.as_of.isoformat(),
            "candles": [dict(c) for c in spec.candles],
            "overlays": [o.as_dict() for o in spec.overlays],
            "title": title,
            "provenance": spec.provenance,
            "image_path": spec.image_path,
            "stale": spec.stale,
        }


def _seq13(v, cap: int = 257):
    """Bounded sequence snapshot: list/tuple/set/frozenset
    underlying items, or a generator/iterator consumed to
    the cap — never silently empty (chart13a).  Junk is
    None; a raising iterator is absent, not a crash."""
    out = plain_list(v)
    if out is not None:
        return out
    if isinstance(v, (set, frozenset)):
        if len(v) > 100_000:
            return None
        return list(v)
    if hasattr(v, "__next__") and hasattr(v, "__iter__"):
        out = []
        try:
            for item in v:
                out.append(item)
                if len(out) >= cap:
                    break
        except Exception:  # noqa: BLE001
            return None
        return out
    return None


def build_chart_spec(symbol: str, timeframe: str, as_of: pd.Timestamp,
                     frame: pd.DataFrame, state: TimeframeState,
                     overlays: list[Overlay] | None = None,
                     n_candles: int = 60) -> ChartSpec:
    """Build a chart spec from the canonical frame + snapshot.
    Overlays default to the timeframe's own swings and levels
    (exact bar time + price, sourced from the reader).

    Unknown timeframe is an error, never an unfiltered frame
    (W1/m5 used to include future candles); forged overlays /
    swings are absent; a missing state is a named error."""
    as_of = to_utc(as_of)
    symbol = _symbol_ok(symbol)
    if symbol is None:
        raise ValueError("symbol must be a canonical instrument")
    timeframe = plain_tf(timeframe)
    if timeframe is None:
        raise ValueError(f"unknown timeframe {timeframe!r}")
    if not isinstance(state, TimeframeState):
        raise ValueError("chart spec needs a TimeframeState state")  # noqa: TRY004
    if plain_tf(state.timeframe) != timeframe:
        raise ValueError(
            f"state timeframe {state.timeframe!r} != chart "
            f"timeframe {timeframe!r}")
    n = exact_int(n_candles, 1, MAX_CANDLES)
    if n is None:
        n = 60
    overlays = _seq13(overlays) if overlays is not None else []
    if overlays is None:
        raise ValueError("overlays must be a list")
    raw_frame = frame
    frame = closed_bars(frame, timeframe, as_of)
    if len(frame) and grid_defects(frame.tail(max(n, 30)),
                                    timeframe):
        # Off-grid/overlapping/sparse clock: no honest candles
        # to draw (the spec is stale-flagged below), never a
        # compressed subset dressed as the timeframe.
        frame = frame.iloc[0:0]
    view = frame.tail(n)
    try:
        _closes0 = sorted(
            v for v in (finite_number(float(c)) for c in
                        view["close"].iloc[-5000:])
            if v is not None)
    except Exception:  # noqa: BLE001 — junk frame, no scale
        _closes0 = []
    if _closes0 and (not _scale_ok(
            symbol, _closes0[len(_closes0) // 2])
            or any(not symbol_scale_ok(symbol, v)
                   for c in ("open", "high", "low", "close")
                   for v in view[c].tolist())
            or not tape_coherent(view, symbol)):
        # Foreign-scale frame under this symbol: no honest
        # candles to draw, overlays dropped with them, spec
        # stale-flagged below (chart8c).
        frame = frame.iloc[0:0]
        view = frame
        overlays = []
    candles = []
    for idx, r in view.iterrows():
        # An off-grid or magnitude-corrupt bar is absent, never
        # drawn and never a construction crash for the spec.
        if idx.value % (TF_MINUTES[timeframe] * 60 * 10**9) != 0:
            continue
        vals = [_price_ok(float(r[c]))
                for c in ("open", "high", "low", "close")]
        vol = finite_number(float(r["volume"])) \
            if "volume" in r else 0.0
        if None in vals or vol is None or not 0 <= vol <= MAX_VOLUME:
            continue
        candles.append({
            "ts": idx.isoformat(), "open": vals[0], "high": vals[1],
            "low": vals[2], "close": vals[3], "volume": vol})
    candle_ts = {_candle_ts(c) for c in candles}
    _candle_by_ts = {_candle_ts(c): c for c in candles}
    vis_lo = min((c["low"] for c in candles), default=None)
    vis_hi = max((c["high"] for c in candles), default=None)
    ovs: list[Overlay] = []
    seen_ov: set = set()
    singleton_kinds: set = set()

    _closes1 = sorted(c["close"] for c in candles)
    _anchor1 = _closes1[len(_closes1) // 2] if _closes1 else None

    def _add(clean) -> bool:
        if clean is None or len(ovs) >= MAX_OVERLAYS:
            return False
        if _anchor1 is not None and not (
                _anchor1 / 2 <= clean.price <= _anchor1 * 2
                and (clean.price_end is None or _anchor1 / 2
                     <= clean.price_end <= _anchor1 * 2)):
            return False  # far-scale overlay: absent (chart8c)
        key = (clean.kind, clean.timestamp, clean.price,
               clean.price_end)
        if key in seen_ov or any(
                k[0] == clean.kind and k[1] == clean.timestamp
                and abs(k[2] - clean.price) <= 0.01
                for k in seen_ov):
            return False  # epsilon twin: absent
        if clean.kind in ("entry", "stop", "target", "zone") \
                and clean.kind in singleton_kinds:
            return False  # second claimed geometry: absent
        if (clean.kind == "zone" and singleton_kinds & {
                "entry", "stop", "target"}) or (
                clean.kind in ("entry", "stop", "target")
                and "zone" in singleton_kinds):
            # Zone plus setup lines is two geometries; the
            # second representation is absent, never a crash.
            return False
        seen_ov.add(key)
        singleton_kinds.add(clean.kind)
        ovs.append(clean)
        return True

    swings = _seq13(state.swings) or []
    kept_swings = 0
    for raw_sw in swings[:256]:
        if kept_swings >= MAX_SWING_OVERLAYS:
            break
        sw = plain_dict(raw_sw)
        if sw is None or plain_str(sw.get("kind")) not in (
                "high", "low"):
            continue
        sw = {**sw, "kind": plain_str(sw["kind"])}
        price = _price_ok(sw.get("price"))
        ts = _aware_ts(sw.get("ts"))
        # A swing marker outside the visible candles is invisible
        # on the chart — absent, never a QA-failing phantom.
        if price is None or ts is None or ts not in candle_ts:
            continue
        # A swing price that is not its bar's high/low is a
        # fabricated marker, however plausible the timestamp.
        _bar = _candle_by_ts[ts]
        _want = _bar["high"] if sw["kind"] == "high" else _bar["low"]
        if abs(price - _want) > 0.01:
            continue
        kind = "swing_high" if sw["kind"] == "high" else "swing_low"
        if _add(_clean_overlay(Overlay(
                kind=kind, timestamp=ts, price=price,
                label=f"{timeframe} swing {sw['kind']} {price:.2f}",
                source=f"{timeframe} reader pivot-window 3"), as_of)):
            kept_swings += 1
    levels = _seq13(state.levels) or []
    for raw_lv in levels[:4]:
        lv = plain_dict(raw_lv)
        if lv is None or plain_str(lv.get("kind")) not in (
                "support", "resistance"):
            continue
        lv = {**lv, "kind": plain_str(lv["kind"])}
        price = _price_ok(lv.get("price"))
        if price is None or _aware_ts(lv.get("ts")) is None:
            continue
        if vis_lo is None or not vis_lo - 1.0 <= price <= vis_hi + 1.0:
            continue  # off-chart level line is invisible
        _add(_clean_overlay(Overlay(
            kind="level", timestamp=lv["ts"], price=price,
            label=f"{timeframe} {lv['kind']} {price:.2f}",
            source=f"{timeframe} reader swing levels"), as_of))
    for o in overlays[:MAX_OVERLAYS]:
        clean = _clean_overlay(o, as_of)
        # A marker outside the visible candle window cannot be
        # drawn on this timeframe (a touch inside the
        # still-forming M30 bar): absent here, present on the
        # clocks whose bars contain it.
        if clean is not None and clean.kind in (
                "swing_high", "swing_low", "touch", "annotation") \
                and (not candle_ts or not (
                    min(candle_ts) <= clean.timestamp
                    < max(candle_ts) + pd.Timedelta(
                        minutes=TF_MINUTES[timeframe]))):
            continue
        _add(clean)
    structure = plain_str(state.structure)
    if structure not in ("uptrend", "downtrend", "range",
                         "unclear"):
        structure = "unclear"
    regime = plain_str(state.regime)
    if regime not in ("trend", "range", "compression",
                      "transition", "unclear"):
        regime = "unclear"
    # Another symbol's state never titles this chart with its
    # read: the read is absent (unclear) and the spec stale.
    symbol_match = plain_str(state.symbol) == symbol
    if not symbol_match:
        structure = regime = "unclear"
    # Stale is flagged in the title itself: a spec built from an
    # old frame / stale state / mismatched state instant must
    # never read as a fresh chart "as of" now.
    try:
        state_as_of = to_utc(state.as_of)
    except ValueError:
        state_as_of = None
    _dropped, corrupt_recent = dropped_closed(
        raw_frame, frame, timeframe, as_of)
    stale = bool(
        plain_str(getattr(state, "data_quality", "ok")) != "ok"
        or not symbol_match
        or corrupt_recent > 0
        or state_as_of != as_of
        or not candles
        or is_stale(_candle_ts(candles[-1]), timeframe, as_of))
    title = (f"{symbol} {timeframe} — {structure}/{regime} "
             f"as of {as_of}" + (" [STALE]" if stale else ""))
    provenance = clean_text(
        state.provenance, MAX_PROVENANCE_CHARS,
        allow_empty=True, multiline=True) or ""
    return ChartSpec(
        timeframe=timeframe, as_of=as_of, candles=candles, overlays=ovs,
        title=title[:MAX_TITLE_CHARS], provenance=provenance,
        stale=stale)


# --- Session boundaries -------------------------------------------------
# Gold sessions (UTC): Asia opens 00:00, London 07:00, New York 12:00.
# A session-open bar is marked only on intraday charts, where the
# boundary is sparse enough to read; on H1/H4 a bar spans sessions,
# so the session is named in the header instead.
SESSION_OPENS = ((0, "ASIA"), (7, "LDN"), (12, "NY"))
SESSION_TFS = ("M30", "M15", "M5", "M3", "M1")


def _esc(v) -> str:
    """Escape any interpolated value for HTML text/attribute.
    Bounded: a megabyte thesis / huge int is capped/absent,
    never str()-rendered whole into the page."""
    if v is None:
        text = ""
    elif isinstance(v, str):
        text = redact_secret_text(
            _scrub_claims(str.__str__(v)[:2000]))
    elif isinstance(v, bool) or not isinstance(v, (int, float)):
        text = ""
    elif isinstance(v, int):
        plain = int.__int__(v)
        text = str(plain) if abs(plain) <= 10 ** 15 else ""
    else:
        plain_f = float.__float__(v)
        text = repr(plain_f) if plain_f - plain_f == 0 else ""
    return _html.escape(text, quote=True)


def _fmt(v) -> str:
    from decimal import ROUND_DOWN as _RD
    from decimal import Decimal as _Dec
    if isinstance(v, _Dec):
        if not v.is_finite():
            return "n/a"
        return str(v.quantize(_Dec("0.01"), rounding=_RD))
    f = finite_number(v)
    if f is None:
        return "n/a"
    # Hair below a boundary must not print as the boundary
    # (1.4999999 -> "1.50" was an unearned level, chart13a).
    import math as _math
    trunc = _math.trunc(f * 100 + (1e-9 if f >= 0 else -1e-9)) / 100
    return f"{trunc:.2f}"


def session_markers(spec: ChartSpec) -> list[dict]:
    """Session-open markers for an intraday chart (bar time + label)."""
    if type(spec) is not ChartSpec:
        return []
    try:
        spec = spec._revalidated()
    except (ValueError, TypeError, AttributeError):
        return []
    if spec.timeframe not in SESSION_TFS:
        return []
    candles = spec.candles
    out = []
    seen = set()
    for c in candles[:MAX_CANDLES]:
        ts = _candle_ts(c)
        if ts is None:
            continue
        for hour, label in SESSION_OPENS:
            if ts.hour == hour and ts.minute == 0 and ts.second == 0:
                key = (int(ts.timestamp()), label)
                if key not in seen:
                    seen.add(key)
                    out.append({"time": key[0], "label": label})
    out.sort(key=lambda m: m["time"])
    return out[:512]


def session_at(as_of: pd.Timestamp) -> str:
    """Which session the decision instant falls in (UTC)."""
    h = to_utc(as_of).hour
    if 0 <= h < 7:
        return "Asia session"
    if 7 <= h < 12:
        return "London session"
    if 12 <= h < 21:
        return "New York session"
    return "after New York close"


# --- Lightweight Charts rendering ---------------------------------------
# The chart data is embedded as JSON; the renderer is plain JS that
# reads it.  Nothing in the page invents a fact: candles, overlays,
# and session markers all come from the spec.

_CHART_JS = r"""
function fmtUTC(t) {
  var d = (typeof t === 'number') ? new Date(t * 1000) : new Date(t.year, t.month - 1, t.day);
  var p = function (n) { return String(n).padStart(2, '0'); };
  return p(d.getUTCMonth() + 1) + '-' + p(d.getUTCDate()) + ' ' + p(d.getUTCHours()) + ':' + p(d.getUTCMinutes());
}

// Shaded price band (the setup zone on wide charts).  A custom
// series primitive: Lightweight Charts has no built-in band, so the
// band is drawn from the series' own price-to-coordinate mapping.
class ZoneBand {
  constructor(top, bottom, color) { this._top = top; this._bottom = bottom; this._color = color; }
  attached(params) { this._series = params.series; }
  detached() {}
  updateAllViews() {}
  updateNewViews() {}
  hitTest() { return null; }
  paneViews() { return [this]; }
  priceAxisViews() { return []; }
  timeAxisViews() { return []; }
  renderer() {
    var self = this;
    return {
      draw: function (target) {
        target.useMediaCoordinateSpace(function (params) {
          var top = self._series.priceToCoordinate(self._top);
          var bottom = self._series.priceToCoordinate(self._bottom);
          if (top === null || bottom === null) return;
          var ctx = params.context;
          ctx.save();
          ctx.fillStyle = self._color;
          ctx.fillRect(0, Math.min(top, bottom), params.mediaSize.width, Math.abs(bottom - top));
          ctx.restore();
        });
      }
    };
  }
}

function buildChart(el, data) {
  var LW = window.LightweightCharts;
  var hasVolume = data.candles.some(function (c) { return c.volume > 0; });
  var chart = LW.createChart(el, {
    width: el.clientWidth,
    height: 420,
    layout: {
      background: { type: LW.ColorType.Solid, color: '#131722' },
      textColor: '#d1d4dc',
      fontSize: 12,
      fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
    },
    grid: { vertLines: { color: 'rgba(42, 46, 57, 0.6)' }, horzLines: { color: 'rgba(42, 46, 57, 0.6)' } },
    crosshair: {
      mode: LW.CrosshairMode.Normal,
      vertLine: { color: '#758696', labelBackgroundColor: '#5d6b7a' },
      horzLine: { color: '#758696', labelBackgroundColor: '#5d6b7a' }
    },
    rightPriceScale: { borderColor: '#2a2e39' },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#2a2e39', rightOffset: 4, barSpacing: 9 },
    localization: { locale: 'en-US', timeFormatter: fmtUTC }
  });

  var candles = chart.addSeries(LW.CandlestickSeries, {
    upColor: '#26a69a', downColor: '#ef5350',
    borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350',
    priceFormat: { type: 'price', precision: 2, minMove: 0.01 }
  });
  candles.setData(data.candles.map(function (c) {
    return { time: c.time, open: c.open, high: c.high, low: c.low, close: c.close };
  }));
  candles.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: hasVolume ? 0.22 : 0.05 } });

  if (hasVolume) {
    var vol = chart.addSeries(LW.HistogramSeries, {
      priceFormat: { type: 'volume' }, priceScaleId: 'volume'
    });
    vol.setData(data.candles.map(function (c) {
      return { time: c.time, value: c.volume, color: c.close >= c.open ? 'rgba(38,166,154,0.5)' : 'rgba(239,83,80,0.5)' };
    }));
    chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  }

  // Price lines: setup levels get axis labels (they are the thesis);
  // reader S/R levels are lines only, so labels can never collide.
  var LINE_COLOR = { entry: '#2962ff', stop: '#ef5350', target: '#26a69a' };
  var LINE_LABEL = { entry: 'ENTRY', stop: 'STOP', target: 'TARGET' };
  data.overlays.forEach(function (ov) {
    if (ov.kind === 'entry' || ov.kind === 'stop' || ov.kind === 'target') {
      candles.createPriceLine({
        price: ov.price, color: LINE_COLOR[ov.kind], lineWidth: 1,
        lineStyle: ov.kind === 'entry' ? LW.LineStyle.Dashed : LW.LineStyle.Solid,
        axisLabelVisible: true, title: LINE_LABEL[ov.kind] + ' ' + ov.price.toFixed(2)
      });
    } else if (ov.kind === 'level') {
      candles.createPriceLine({
        price: ov.price, color: '#787b86', lineWidth: 1,
        lineStyle: LW.LineStyle.Dotted, axisLabelVisible: false
      });
    } else if (ov.kind === 'zone') {
      // The zone's label lives in the legend ("shaded band = M5 setup
      // zone 4320.64-4330.40"): giving the top boundary an axis label
      // too would collide with the last-price label, which sits a
      // point away on wide charts.  The band + boundary lines + legend
      // carry the zone; the axis stays clean.
      candles.createPriceLine({
        price: ov.price_end, color: '#26a69a', lineWidth: 1,
        lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false
      });
      candles.createPriceLine({
        price: ov.price, color: '#26a69a', lineWidth: 1,
        lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false
      });
      candles.attachPrimitive(new ZoneBand(ov.price_end, ov.price, 'rgba(38, 166, 154, 0.18)'));
    }
  });

  // Markers: swing highs/lows above/below the bar, the QM touch
  // (circle only, no text — its text would collide with the ENTRY
  // line's title at the same price), and session opens.  Text is
  // short; the legend explains them.
  var markers = [];
  data.overlays.forEach(function (ov) {
    if (ov.kind === 'swing_high') markers.push({ time: ov.time, position: 'aboveBar', color: '#ab47bc', shape: 'arrowDown', text: 'SH' });
    else if (ov.kind === 'swing_low') markers.push({ time: ov.time, position: 'belowBar', color: '#2962ff', shape: 'arrowUp', text: 'SL' });
    else if (ov.kind === 'touch') markers.push({ time: ov.time, position: 'inBar', color: '#26a69a', shape: 'circle', text: '' });
    else if (ov.kind === 'annotation') markers.push({ time: ov.time, position: 'inBar', color: '#f0b90b', shape: 'circle', text: 'NOTE' });
  });
  data.sessions.forEach(function (s) {
    markers.push({ time: s.time, position: 'inBar', color: '#787b86', shape: 'circle', text: s.label });
  });
  markers.sort(function (a, b) { return a.time - b.time; });
  // v5 moved markers to a plugin: createSeriesMarkers, not
  // series.setMarkers (removed in v5).
  if (markers.length) LW.createSeriesMarkers(candles, markers);

  chart.timeScale().fitContent();
  return { chart: chart, series: candles };
}
"""

_CSS = """
body { margin: 0; background: #131722; color: #d1d4dc;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
.page { max-width: 1100px; margin: 0 auto; padding: 16px; }
h1 { font-size: 20px; margin: 4px 0 2px; color: #fff; }
h2 { font-size: 16px; margin: 22px 0 4px; color: #fff; }
.sub { color: #787b86; font-size: 13px; margin: 0 0 12px; }
.meta { font-size: 13px; line-height: 1.55; background: #1e222d;
  border: 1px solid #2a2e39; border-radius: 6px; padding: 12px 14px; margin: 10px 0; }
.meta b { color: #fff; }
.chart-head { font-size: 14px; margin: 0 0 4px; }
.chart-head b { color: #fff; }
.chart-head .dim { color: #787b86; font-size: 12px; }
.legend { font-size: 12px; color: #9aa0af; margin: 4px 0 10px; line-height: 1.5; }
.legend .sw-h { color: #ab47bc; } .legend .sw-l { color: #2962ff; }
.legend .ent { color: #2962ff; } .legend .stp { color: #ef5350; }
.legend .tgt { color: #26a69a; } .legend .lvl { color: #787b86; }
.chart { width: 100%; height: 420px; border: 1px solid #2a2e39; border-radius: 6px; }
.note { font-size: 12px; color: #787b86; margin: 6px 0 0; }
"""


def _chart_data(spec: ChartSpec, symbol: str) -> dict:
    """The chart's data as JSON-able objects (candles, overlays,
    session markers, header facts) — all from the spec.  A forged
    spec is a named ValueError, never a KeyError crash or a
    silently drawn junk candle."""
    if type(spec) is not ChartSpec:
        raise ValueError("chart data needs a ChartSpec")
    symbol = _symbol_ok(symbol)
    if symbol is None:
        raise ValueError("symbol must be a canonical instrument")
    spec = spec._revalidated()
    _closes = sorted(c["close"] for c in spec.candles)
    if _closes and not _scale_ok(
            symbol, _closes[len(_closes) // 2]):
        raise ValueError(
            "chart candles are not at the symbol's scale")
    has_volume = any(c["volume"] not in (None, 0.0)
                     for c in spec.candles)
    title = spec.title
    if spec.stale and "[STALE]" not in title:
        title = f"{title} [STALE]".strip()
    return {
        "symbol": redact_secret_text(symbol),
        "timeframe": spec.timeframe,
        "title": title,
        "stale": spec.stale,
        "as_of": spec.as_of.isoformat(),
        "session": session_at(spec.as_of),
        "has_volume": has_volume,
        "candles": [{
            "time": int(_candle_ts(c).timestamp()),
            "open": c["open"], "high": c["high"],
            "low": c["low"], "close": c["close"],
            "volume": c["volume"],
        } for c in spec.candles],
        "overlays": _overlay_data(spec),
        "sessions": session_markers(spec),
    }


def _overlay_data(spec: ChartSpec) -> list[dict]:
    """Overlay JSON for the page.  Marker overlays (swing /
    touch / annotation) snap to the candle containing their
    event time — Lightweight Charts markers live on series
    times, so an 08:10 touch on an M30 chart rides the 08:00
    bar; a marker outside the visible window is not drawn."""
    candle_times = [int(_candle_ts(c).timestamp())
                    for c in spec.candles]
    step = TF_MINUTES[spec.timeframe] * 60
    out = []
    for ov in spec.overlays:
        t = int(ov.timestamp.timestamp())
        if ov.kind in ("swing_high", "swing_low", "touch",
                       "annotation"):
            containing = [ct for ct in candle_times
                          if ct <= t < ct + step]
            if not containing:
                continue
            t = containing[-1]
        out.append({
            "kind": ov.kind, "time": t, "price": ov.price,
            "price_end": ov.price_end,
            "label": ov.label, "source": ov.source})
    return out


def _legend_html(spec: ChartSpec, data: dict) -> str:
    """One legend line naming only what this chart actually shows."""
    plain_data = plain_dict(data)
    raw = plain_data.get("overlays") \
        if plain_data is not None else None
    raw_list = plain_list(raw)
    if raw_list is not None:
        overlays = [SimpleNamespace(**o) for o in
                    (plain_dict(x) for x in raw_list) if o]
    else:
        overlays = [o for o in
                    (plain_list(getattr(spec, "overlays", None))
                     or []) if _clean_overlay(o) is not None]
    kinds = {plain_str(getattr(ov, "kind", None))
             for ov in overlays}
    parts = []
    if "swing_high" in kinds or "swing_low" in kinds:
        parts.append(
            '<span class="sw-h">&#9660; SH</span> swing high &nbsp;'
            '<span class="sw-l">&#9650; SL</span> swing low')
    if "level" in kinds:
        parts.append('<span class="lvl">- - -</span> reader S/R level')
    if "touch" in kinds:
        touch = next(ov for ov in overlays
                     if plain_str(ov.kind) == "touch")
        parts.append(
            f'<span class="tgt">&#9679; TOUCH</span> '
            f'{_esc(getattr(touch, "label", ""))}')
    if {"entry", "stop", "target"} <= kinds:
        parts.append(
            '<span class="ent">ENTRY</span> &nbsp;'
            '<span class="stp">STOP</span> &nbsp;'
            '<span class="tgt">TARGET</span> (price-axis labels)')
    if "zone" in kinds:
        zone = next(ov for ov in overlays
                    if plain_str(ov.kind) == "zone")
        parts.append(
            f'<span class="tgt">shaded band</span> = '
            f'{_esc(getattr(zone, "label", ""))}')
    for note in [ov for ov in overlays
                 if plain_str(ov.kind) == "annotation"][:3]:
        parts.append(
            f'<span class="lvl">&#9679; NOTE</span> '
            f'{_esc(getattr(note, "label", ""))}')
    if plain_data is not None and plain_list(
            plain_data.get("sessions")):
        parts.append('<span class="lvl">&#9679; LDN / NY / ASIA</span> '
                     'session open')
    if not (plain_data is not None
            and plain_data.get("has_volume") is True):
        parts.append('volume: n/a (bid feed carries no volume)')
    return " &nbsp;&middot;&nbsp; ".join(parts)


def _chart_head_html(spec: ChartSpec, data: dict) -> str:
    plain_data = plain_dict(data)
    title = plain_str(plain_data.get("title")) \
        if plain_data is not None else None
    if title is None:
        title = plain_str(getattr(spec, "title", None)) or ""
    subtitle = title.split(" — ", 1)[1] if " — " in title else title
    if plain_data is not None and plain_data.get("stale") is True \
            and "[STALE]" not in subtitle:
        subtitle = f"{subtitle} [STALE]".strip()
    return (
        f'<div class="chart-head"><b>{_esc(plain_data.get("symbol") if plain_data else "")} '
        f'{_esc(plain_tf(getattr(spec, "timeframe", None)))}</b> &nbsp; '
        f'<span class="dim">{_esc(subtitle)} &middot; '
        f'{_esc(plain_data.get("session") if plain_data else "")} (UTC)</span></div>'
        f'<div class="legend">{_legend_html(spec, data)}</div>')


def _write_page(path, html: str, what: str) -> str:
    """Write a standalone chart page: the verified library is
    copied beside it (a page referencing a missing/planted
    script is not standalone), the write is atomic, a symlink
    target is refused, and every filesystem failure is a named
    ValueError — never a bare OSError/KeyError crash."""
    if type(path) is str:
        raw_path = plain_str(path)
    elif type(path) in (PosixPath, WindowsPath):
        raw_path = os.fspath(path)
    else:
        raise ValueError(
            f"{what} path must be a file path: {path!r}")
    if not isinstance(raw_path, str) or not raw_path \
            or "\x00" in raw_path:
        raise ValueError(f"{what} path must be a file path: {path!r}")
    if not isinstance(html, str):
        raise ValueError(f"{what} page must be text")  # noqa: TRY004
    html = str.__str__(html)
    target = Path(raw_path)
    parent = target.parent if str(target.parent) else Path(".")
    # Symlinked parent component: the write (and the library
    # copy beside it) would land in the link's target tree.
    _probe = parent.absolute()
    while True:
        if _probe.is_symlink():
            raise ValueError(
                f"{what} directory {parent} is a symlink; "
                "refusing to follow it")
        if _probe.parent == _probe:
            break
        _probe = _probe.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"{what} directory {parent} unusable: {exc}") from exc
    if target.is_symlink():
        raise ValueError(
            f"{what} target {target} is a symlink; refusing to "
            "follow it")
    if target.exists() and not target.is_file():
        raise ValueError(f"{what} target {target} is not a regular file")
    copy_library(parent)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html)
        if target.is_symlink():
            raise ValueError(
                f"{what} target {target} is a symlink; refusing to "
                "follow it")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, target)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise ValueError(
            f"{what} write to {target} failed: {exc}") from exc
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(target)


def render_chart_html(spec: ChartSpec, path: str, symbol: str = "XAUUSD") -> str:
    """Render one chart spec to a standalone HTML page (Lightweight
    Charts, vendored library copied beside it, no CDN).
    Sets ``spec.image_path``."""
    if not isinstance(path, (str, Path)):
        raise ValueError(  # noqa: TRY004 - named refusal
            f"path must be a file path: {path!r}")
    data = _chart_data(spec, symbol)
    _GUARD13[0]()
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(data["title"])}</title>
<style>{_CSS}</style>
<script src="{LIB_FILENAME}"></script>
</head>
<body>
<div class="page">
{_chart_head_html(spec, data)}
<div class="chart" id="chart"></div>
<p class="note">Times in UTC. Every annotation comes from the canonical
analysis objects for this timeframe (see provenance in bundle.json);
no line is drawn that the data did not produce.</p>
</div>
<script>
{_CHART_JS}
var DATA = {dumps_for_html(data)};
var BUILT = buildChart(document.getElementById('chart'), DATA);
window.addEventListener('resize', function () {{
  var el = document.getElementById('chart');
  BUILT.chart.applyOptions({{ width: el.clientWidth }});
}});
</script>
</body>
</html>
"""
    written = _write_page(path, html, "chart page")
    spec.image_path = written
    return written


def render_bundle_page(bundle, path: str) -> str:
    """Render the whole bundle as one HTML page: thesis, setup,
    relationships, and all nine charts with a synchronized crosshair
    (hovering one chart moves the crosshair on the others).
    Every interpolated value is escaped — symbol/title/labels/
    thesis/reason are data, never markup."""
    if not isinstance(path, (str, Path)):
        raise ValueError(  # noqa: TRY004 - named refusal
            f"path must be a file path: {path!r}")
    charts = plain_dict(getattr(bundle, "charts", None))
    if charts is None:
        raise ValueError("bundle charts must be a dict")
    symbol = _symbol_ok(getattr(bundle, "symbol", "")) or ""
    # A chart filed under the wrong timeframe (or an unknown
    # one, silently dropped before) is a named refusal: the
    # page must never label H1 candles as M5.
    datas = {}
    try:
        # Snapshot once: a flipping as_of must not validate
        # charts against one instant and title another.
        bundle_as_of = to_utc(getattr(bundle, "as_of", None))
    except ValueError:
        bundle_as_of = None
    if charts:
        if bundle_as_of is None:
            raise ValueError(
                "bundle as_of is unusable — cannot render charts")
        for tf, spec in charts.items():
            if plain_tf(tf) is None:
                raise ValueError(f"bundle chart timeframe {tf!r} unknown")
            if not isinstance(spec, ChartSpec):
                raise ValueError(f"bundle chart {tf} is not a ChartSpec")  # noqa: TRY004
            if spec.timeframe != tf:
                raise ValueError(
                    f"bundle chart filed as {tf} is a "
                    f"{spec.timeframe} spec")
            if to_utc(spec.as_of) != bundle_as_of:
                raise ValueError(
                    f"bundle chart {tf} as_of {spec.as_of} != bundle "
                    f"as_of {bundle_as_of} (stale/mismatched spec)")
            datas[tf] = _chart_data(spec, symbol)
    setup = getattr(bundle, "setup", None)
    if setup is not None:
        try:
            # One validated snapshot for the whole page: the
            # setup section and the outcome coherence check
            # read the same facts.
            setup = copy_setup(setup)
        except (ValueError, TypeError, AttributeError):
            # Incoherent/forged geometry (stop on the profit
            # side, target behind entry) is not rendered as a
            # LONG/SHORT fact; the setup section is absent.
            setup = None
    outcome = getattr(bundle, "outcome", None)
    outcome_text = "not recorded"
    if type(outcome) is SimulatedOutcome:
        try:
            clean_outcome = SimulatedOutcome(**{
                k: getattr(outcome, k) for k in (
                    "filled", "fill_price", "fill_ts", "exit",
                    "exit_price", "exit_ts", "r_net",
                    "bars_held")})
        except (ValueError, TypeError, AttributeError):
            clean_outcome = None
        if clean_outcome is not None and not clean_outcome.filled:
            outcome_text = "not filled"
        elif clean_outcome is not None and setup is not None:
            # The outcome must cohere with THIS setup's
            # geometry (intel8c): a fill at another price, an
            # exit short of the target/stop, or R that is not
            # the geometry's own arithmetic is a fabricated
            # fill, however plausible its sign.
            direction_o = setup.direction
            risk = abs(setup.entry - setup.stop)
            entry_tf = plain_tf(setup.role_map.entry_tf)
            step = pd.Timedelta(minutes=TF_MINUTES[entry_tf]) \
                if entry_tf is not None else None
            coherent = (
                abs(clean_outcome.fill_price - setup.entry)
                <= 1e-6
                and clean_outcome.fill_ts >= setup.formed_ts
                and step is not None
                and clean_outcome.bars_held <= 96
                # The simulation horizon is 96 entry bars from
                # formation to fill and fill to exit (bundle
                # _forward_hours): a fill/exit a month later on
                # an M5 clock is not this setup's simulation,
                # and bars_held is the fill->exit span on that
                # clock, never a fabricated count.
                and clean_outcome.fill_ts
                <= setup.formed_ts + step * 96
                and clean_outcome.fill_ts.value
                % (TF_MINUTES[entry_tf] * 60 * 10**9) == 0
                and (clean_outcome.exit_ts is None or (
                    clean_outcome.exit_ts
                    <= clean_outcome.fill_ts + step * 96
                    and (clean_outcome.exit_ts
                         - clean_outcome.fill_ts).total_seconds()
                    % (TF_MINUTES[entry_tf] * 60) == 0
                    and clean_outcome.bars_held <= (
                        clean_outcome.exit_ts
                        - clean_outcome.fill_ts).total_seconds()
                    // (TF_MINUTES[entry_tf] * 60))))
            if coherent and clean_outcome.exit == "expired":
                outcome_text = (
                    f"filled at {_fmt(clean_outcome.fill_price)}, "
                    "expired (no exit price)")
            elif coherent and clean_outcome.r_net is not None:
                want_r = round(
                    direction_o * (clean_outcome.exit_price
                                   - clean_outcome.fill_price)
                    / risk, 2)
                if clean_outcome.exit == "target":
                    coherent = bool(setup.targets) and \
                        direction_o * (clean_outcome.exit_price
                                       - setup.targets[0]) \
                        >= -1e-9
                else:  # stop / invalidated: at/beyond the stop
                    coherent = direction_o * (
                        clean_outcome.exit_price - setup.stop) \
                        <= 1e-9
                if coherent and clean_outcome.r_net == want_r:
                    outcome_text = (
                        f"filled at "
                        f"{_fmt(clean_outcome.fill_price)}, "
                        f"exit {_esc(clean_outcome.exit)} at "
                        f"{_fmt(clean_outcome.exit_price)}, "
                        f"{clean_outcome.r_net:+.2f}R")
    _GUARD13[0]()  # setup/outcome getters may rebind helpers
    bundle_as_of_text = bundle_as_of.isoformat() \
        if bundle_as_of is not None else ""
    feed_text = _esc(getattr(bundle, "feed_snapshot_id", ""))
    strategy_text = _esc(getattr(bundle, "strategy_version", ""))
    sections = []
    for tf, spec in ((tf, charts[tf]) for tf in datas):
        sections.append(
            f'<h2>{_esc(symbol)} {_esc(tf)}</h2>\n'
            f'{_chart_head_html(spec, datas[tf])}\n'
            f'<div class="chart" id="chart-{tf.lower()}"></div>')
    rel = getattr(bundle, "relationships", None)
    rel_text = _esc(getattr(rel, "plain_language", ""))
    role = getattr(setup, "role_map", None)
    targets = plain_list(getattr(setup, "targets", None))
    target_text = ", ".join(
        _fmt(t) for t in targets[:20]) if targets else ""
    thesis = getattr(bundle, "thesis", None)
    direction = exact_int(getattr(setup, "direction", None), -1, 1)
    _GUARD13[0]()  # thesis/rel getters may rebind helpers/CSS
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing signal bundle — {_esc(symbol)} as of {_esc(bundle_as_of_text)}</title>
<style>{_CSS}</style>
<script src="{LIB_FILENAME}"></script>
</head>
<body>
<div class="page">
<h1>GoldenSwing signal bundle — {_esc(symbol)}</h1>
<p class="sub">Decision instant {_esc(bundle_as_of_text)} (UTC) &middot; feed snapshot
<code>{feed_text}</code> &middot; strategy
{strategy_text}</p>
<div class="meta">
<b>Setup:</b> {_esc(getattr(setup, 'playbook', ''))} {_esc(getattr(setup, 'setup_id', ''))} &middot;
direction {'LONG' if direction == 1 else 'SHORT' if direction == -1 else 'n/a'} &middot;
entry {_fmt(getattr(setup, 'entry', None))} &middot; stop {_fmt(getattr(setup, 'stop', None))} &middot;
targets {target_text}<br>
<b>Role map:</b> context {_esc(getattr(role, 'context_tf', ''))} &middot; formation
{_esc(getattr(role, 'formation_tf', ''))} &middot; refinement
{_esc(getattr(role, 'refinement_tf', ''))} &middot; trigger
{_esc(getattr(role, 'trigger_tf', ''))} &middot; entry {_esc(getattr(role, 'entry_tf', ''))}
&middot; management {_esc(getattr(role, 'management_tf', ''))} &middot;
invalidation {_esc(getattr(role, 'invalidation_tf', ''))} &middot; horizon
{_esc(getattr(role, 'expected_horizon', ''))}<br>
<b>Simulated outcome:</b> {outcome_text}<br>
<b>Thesis:</b> {_esc(getattr(thesis, 'formed', ''))}<br>
<b>Triggered:</b> {_esc(getattr(thesis, 'triggered', ''))}<br>
<b>Confirms:</b> {_esc(getattr(thesis, 'confirms', ''))}<br>
<b>Invalidates:</b> {_esc(getattr(thesis, 'invalidates', ''))}
</div>
<div class="meta"><b>How the timeframes relate:</b><br>{rel_text}</div>
<p class="note">Hover any chart — the crosshair follows on all nine.
Times in UTC. Markers and lines come from the canonical analysis
objects; nothing is drawn that the data did not produce.</p>
{''.join(sections) if sections else '<p class="note">No charts in this bundle.</p>'}
</div>
<script>
{_CHART_JS}
var DATAS = {dumps_for_html(datas)};
var REGISTRY = [];
function syncFrom(source, param) {{
  if (!param || param.time === undefined) {{
    REGISTRY.forEach(function (c) {{ c.chart.clearCrosshairPosition(); }});
    return;
  }}
  REGISTRY.forEach(function (c) {{
    if (c.chart === source) return;
    var times = c.times;
    var lo = 0, hi = times.length - 1, idx = -1;
    while (lo <= hi) {{
      var mid = (lo + hi) >> 1;
      if (times[mid] <= param.time) {{ idx = mid; lo = mid + 1; }}
      else hi = mid - 1;
    }}
    if (idx < 0) return;
    c.chart.setCrosshairPosition(c.closes[idx], param.time, c.series);
  }});
}}
Object.keys(DATAS).forEach(function (tf) {{
  var built = buildChart(document.getElementById('chart-' + tf.toLowerCase()), DATAS[tf]);
  var times = DATAS[tf].candles.map(function (c) {{ return c.time; }});
  var closes = DATAS[tf].candles.map(function (c) {{ return c.close; }});
  REGISTRY.push({{ chart: built.chart, series: built.series, times: times, closes: closes }});
  built.chart.subscribeCrosshairMove(function (param) {{ syncFrom(built.chart, param); }});
}});
window.addEventListener('resize', function () {{
  // Keep each chart full width when the window changes size.
  var ids = Object.keys(DATAS).map(function (tf) {{ return tf.toLowerCase(); }});
  REGISTRY.forEach(function (c, i) {{
    var el = document.getElementById('chart-' + ids[i]);
    if (el) c.chart.applyOptions({{ width: el.clientWidth }});
  }});
}});
</script>
</body>
</html>
"""
    return _write_page(path, html, "bundle page")


@dataclass
class VisualQAReport:
    passed: bool
    checked: int
    failures: list = field(default_factory=list)

    def __post_init__(self):
        # A forged report (passed="yes", passed with failures)
        # must not read as a pass to a consumer checking
        # .passed directly; as_dict sanitizing alone left the
        # attribute lying.
        if type(self) is not VisualQAReport:
            raise ValueError(
                f"not a VisualQAReport: {type(self).__name__}")
        if type(self.passed) is not bool:
            raise ValueError("qa passed must be exact bool")
        checked = exact_int(self.checked, 0, 10**9)
        if checked is None:
            raise ValueError("qa checked must be exact count")
        self.checked = checked
        failures = plain_list(self.failures)
        if failures is None or len(failures) > 10000 or any(
                clean_text(f, 2000) is None for f in failures):
            raise ValueError("qa failures must be bounded text list")
        self.failures = [
            redact_secret_text(_scrub_claims(clean_text(f, 2000)))
            for f in failures]
        if self.passed and self.failures:
            raise ValueError("qa passed with failures is forged")
        if self.passed and not self.checked:
            raise ValueError("qa passed with no checks is forged")

    def as_dict(self) -> dict:
        # Revalidate: a report forged past construction
        # (passed flipped True, failures cleared) serializes
        # as a failure, never as the claimed pass.
        try:
            clean = VisualQAReport(
                passed=self.passed, checked=self.checked,
                failures=self.failures)
        except (ValueError, TypeError, AttributeError):
            failures = plain_list(
                getattr(self, "failures", None)) or []
            return {
                "passed": False,
                "checked": exact_int(
                    getattr(self, "checked", None), 0, 10**9)
                or 0,
                "failures": [
                    redact_secret_text(_scrub_claims(
                        (plain_str(f) or type(f).__name__)[:500]))
                    for f in failures[:100]] or [
                    "qa report fields are forged/invalid"]}
        return {"passed": clean.passed,
                "checked": clean.checked,
                "failures": list(clean.failures)}

def visual_qa(bundle) -> VisualQAReport:
    """Deterministic visual QA (§7.4): every annotation must match
    the exact event time/price in the canonical bar data.  Checks:
    (1) candles are sound closed bars on the timeframe grid, in
    order, at real canonical bar times (no future/forming/
    ancient/misaligned/unsorted/fabricated candle); (2) the spec
    is filed under its own timeframe at the bundle as_of;
    (3) no overlay timestamp is after the bundle as_of
    (lookahead); (4) swing overlays match the bar's exact
    high/low and sit on a visible candle; (5) entry/stop/target/
    touch match the setup's own geometry when a setup is given,
    a level matches a real bar high/low, and every price line
    sits inside the visible range; (6) a zone's bounds are
    ordered, visible AND match the setup stop/target;
    (7) marker overlays (swing/touch/annotation) land on a
    visible candle — an annotation the chart cannot show fails;
    (8) no duplicate overlays or duplicate setup lines.

    Forged/junk input FAILS with a named failure — it never
    crashes and never passes.  A vision model is never consulted."""
    failures: list[str] = []
    checked = 0
    try:
        as_of = to_utc(getattr(bundle, "as_of", None))
    except ValueError:
        return VisualQAReport(
            passed=False, checked=0,
            failures=["bundle as_of is unusable — cannot QA"])
    charts = plain_dict(getattr(bundle, "charts", None))
    frames = plain_dict(getattr(bundle, "frames", None))
    if not charts:
        return VisualQAReport(passed=False, checked=0,
                              failures=["bundle has no charts to QA"])
    if len(charts) > 32:
        failures.append("bundle has an implausible chart count")
    if frames is None:
        frames = {}
    setup = getattr(bundle, "setup", None)
    if setup is not None:
        try:
            validate_setup(setup)
        except (ValueError, TypeError, AttributeError) as exc:
            failures.append(
                f"setup invalid/forged: {exc}")
    for tf, spec in list(charts.items())[:32]:
        _GUARD13[0]()  # bundle/spec getters may rebind helpers
        tf = plain_tf(tf)
        if tf is None:
            failures.append(f"{tf!r}: unknown timeframe chart")
            continue
        spec_tf = plain_tf(getattr(spec, "timeframe", None)) \
            if getattr(spec, "timeframe", None) is not None else None
        if getattr(spec, "timeframe", None) is not None \
                and spec_tf != tf:
            failures.append(
                f"{tf}: spec timeframe {spec_tf!r} mismatched")
        spec_as_of = getattr(spec, "as_of", None)
        if spec_as_of is not None:
            try:
                mismatch = to_utc(spec_as_of) != as_of
            except ValueError:
                mismatch = True
            if mismatch:
                failures.append(
                    f"{tf}: spec as_of {spec_as_of!r} != bundle "
                    f"as_of {as_of} (stale/mismatched spec)")
        candles = plain_list(getattr(spec, "candles", None))
        overlays = plain_list(getattr(spec, "overlays", None))
        if not candles:
            failures.append(f"{tf}: no candles/frame to QA against")
            continue
        if len(candles) > MAX_CANDLES:
            failures.append(f"{tf}: candle count exceeds cap")
            candles = candles[:MAX_CANDLES]
        if overlays is None:
            failures.append(f"{tf}: overlays is not a list")
            overlays = []
        if len(overlays) > MAX_OVERLAYS:
            failures.append(f"{tf}: overlay count exceeds cap")
            overlays = overlays[:MAX_OVERLAYS]
        candles = [plain_dict(c) or {} for c in candles]
        # Candle soundness + ordered clock.
        seen_ts = set()
        prev_ts = None
        lo = hi = None
        for c in candles:
            checked += 1
            err = _candle_error(c, tf, as_of)
            if err:
                failures.append(f"{tf}: {err}")
                continue
            ts = _candle_ts(c)
            if prev_ts is not None and ts <= prev_ts:
                failures.append(
                    f"{tf}: candles unsorted/duplicate at {ts}")
            prev_ts = ts
            seen_ts.add(ts)
            c_lo, c_hi = finite_number(c["low"]), finite_number(c["high"])
            lo = c_lo if lo is None else min(lo, c_lo)
            hi = c_hi if hi is None else max(hi, c_hi)
        _missing = object()
        _stale_claim = getattr(spec, "stale", _missing)
        if seen_ts and _stale_claim is not _missing \
                and _stale_claim is not True \
                and is_stale(max(seen_ts), tf, as_of):
            # stale=0/"false"/None present is a fresh claim in
            # falsy dressing; only a missing attribute (duck
            # spec) makes no claim, and True flags honestly.
            # Honest stale specs flag themselves; a spec
            # claiming fresh over a stale last candle is a
            # forged freshness claim.
            failures.append(
                f"{tf}: last candle {max(seen_ts)} is stale "
                f"vs as_of {as_of} but spec claims fresh")
        _title13 = plain_str(getattr(spec, "title", None)) or ""
        _tfolds = {f for tok in _title13.split()
                   for f in _fold_variants(tok)}
        if _tfolds & {"fresh", "win", "allclear"} and (
                getattr(spec, "stale", None) is True
                or seen_ts and is_stale(max(seen_ts), tf, as_of)):
            failures.append(
                f"{tf}: stale chart titles itself fresh/win/"
                "all-clear")
        raw_frame = frames.get(tf)
        frame = sound_bars(raw_frame)
        frame_ok = isinstance(raw_frame, pd.DataFrame) and len(frame) \
            and len(frame) == len(raw_frame)
        if frame_ok:
            # Canonical bars open on the timeframe grid (UTC),
            # subsecond opens included, on a non-sparse clock.
            epoch = frame.index.asi8.astype("int64")
            if bool((epoch % (TF_MINUTES[tf] * 60 * 10**9)
                     != 0).any()) or grid_defects(frame, tf):
                frame_ok = False
        if not frame_ok:
            failures.append(
                f"{tf}: canonical frame absent/corrupt/duplicate/"
                "naive/misaligned clock — cannot QA against it")
        else:
            # OHLCV equality, not just bar times: fabricated
            # prices at real timestamps are fabricated candles.
            for c in candles:
                ts = _candle_ts(c)
                if ts is None:
                    continue
                if ts not in frame.index:
                    failures.append(
                        f"{tf}: candle {ts} is not a canonical "
                        "bar time (fabricated candle)")
                    break
                row = frame.loc[ts]
                mismatch = None
                for name in ("open", "high", "low", "close"):
                    want = finite_number(row[name])
                    got = finite_number(c.get(name))
                    if want is None or got is None \
                            or abs(want - got) > 0.01:
                        mismatch = name
                        break
                if mismatch is None and "volume" in frame.columns \
                        and "volume" in c:
                    want = finite_number(row["volume"])
                    got = finite_number(c.get("volume"))
                    if want is None or got is None or abs(
                            want - got) > max(0.01, 1e-6 * abs(want)):
                        mismatch = "volume"
                if mismatch is not None:
                    failures.append(
                        f"{tf}: candle {ts} {mismatch} "
                        f"{c.get(mismatch)!r} != canonical bar "
                        f"{row[mismatch]!r} (fabricated candle)")
                    break
        if frame_ok and seen_ts:
            # Interior omission: every canonical closed bar
            # between the first and last candle must be drawn.
            # Every-7th-candle specs passed candle-by-candle
            # equality while omitting most of the chart.
            closed_idx = frame.index[
                frame.index + pd.Timedelta(
                    minutes=TF_MINUTES[tf]) <= as_of]
            inside = [ts for ts in closed_idx
                      if min(seen_ts) <= ts <= max(seen_ts)]
            if len(inside) != len(seen_ts):
                failures.append(
                    f"{tf}: candles omit {len(inside) - len(seen_ts)}"
                    " canonical bar(s) inside the visible window")
        seen_ov: set = set()
        kind_counts: dict = {}
        for ov in overlays:
            checked += 1
            kind = plain_str(getattr(ov, "kind", None))
            tag = f"{tf}:{kind}@{getattr(ov, 'timestamp', None)}"
            clean = _clean_overlay(ov, as_of)
            if clean is None:
                failures.append(
                    f"{tag} overlay invalid (kind/price/timestamp/"
                    "label/source/zone bounds, or after as_of)")
                continue
            key = (clean.kind, clean.timestamp, clean.price,
                   clean.price_end)
            if key in seen_ov or any(
                    k[0] == clean.kind and k[1] == clean.timestamp
                    and abs(k[2] - clean.price) <= 0.01
                    for k in seen_ov):
                failures.append(f"{tag} duplicate overlay")
                continue
            seen_ov.add(key)
            kind_counts[kind] = kind_counts.get(kind, 0) + 1
            if kind in ("entry", "stop", "target", "zone") \
                    and kind_counts[kind] > 1:
                failures.append(
                    f"{tag} duplicate {kind} line (fabricated)")
                continue
            if lo is None or hi is None:
                failures.append(f"{tag} no visible range to QA against")
                continue
            visible_price = lo - 1.0 <= clean.price <= hi + 1.0
            if kind in ("swing_high", "swing_low", "touch",
                        "annotation") and seen_ts and not (
                            min(seen_ts) <= clean.timestamp
                            < max(seen_ts) + pd.Timedelta(
                                minutes=TF_MINUTES[tf])):
                failures.append(
                    f"{tag} marker outside the visible candle "
                    "window (invisible annotation)")
                continue
            if kind in ("swing_high", "swing_low"):
                col = "high" if kind == "swing_high" else "low"
                if not frame_ok:
                    continue  # already failed above, named
                if clean.timestamp not in frame.index:
                    failures.append(f"{tag} is not a real bar time")
                elif clean.timestamp + pd.Timedelta(
                        minutes=TF_MINUTES[tf]) > as_of:
                    failures.append(
                        f"{tag} bar not closed by as_of (lookahead)")
                else:
                    bar = finite_number(
                        frame.loc[clean.timestamp, col])
                    if bar is None or abs(bar - clean.price) > 0.01:
                        failures.append(
                            f"{tag} price {clean.price} != bar {col} "
                            f"{bar}")
            elif kind == "zone":
                try:
                    formed = to_utc(getattr(setup, "formed_ts",
                                            None))
                except ValueError:
                    formed = None
                if formed is None or clean.timestamp != formed:
                    failures.append(
                        f"{tag} zone time != setup formed_ts "
                        f"{formed}")
                if not (visible_price
                        and lo - 1.0 <= clean.price_end <= hi + 1.0):
                    failures.append(
                        f"{tag} zone bounds outside visible range "
                        f"[{lo:.2f}, {hi:.2f}]")
                    continue
                stop = _price_ok(getattr(setup, "stop", None))
                targets = plain_list(getattr(setup, "targets", None))
                target = (_price_ok(targets[0])
                          if targets is not None
                          and targets else None)
                if stop is None or target is None:
                    failures.append(
                        f"{tag} zone has no setup stop/target to "
                        "match against")
                elif abs(clean.price - min(stop, target)) > 0.01 \
                        or abs(clean.price_end
                               - max(stop, target)) > 0.01:
                    failures.append(
                        f"{tag} zone bounds {clean.price:.2f}-"
                        f"{clean.price_end:.2f} != setup stop/target "
                        f"{stop:.2f}/{target:.2f}")
            elif kind in ("entry", "stop", "target", "touch"):
                if setup is None:
                    failures.append(
                        f"{tag} {kind} line has no setup to "
                        "anchor against (unanchored overlay)")
                    continue
                # Setup lines must be the setup's own geometry —
                # a plausible price inside the range is fabricated
                # until it matches the canonical setup object.
                if kind == "entry":
                    want = _price_ok(getattr(setup, "entry", None))
                elif kind == "stop":
                    want = _price_ok(getattr(setup, "stop", None))
                elif kind == "touch":
                    want = _price_ok(getattr(setup, "entry", None))
                    try:
                        formed = to_utc(getattr(setup, "formed_ts",
                                                None))
                    except ValueError:
                        formed = None
                    if formed is None or clean.timestamp != formed:
                        failures.append(
                            f"{tag} touch time != setup formed_ts "
                            f"{formed}")
                else:
                    targets = plain_list(getattr(setup, "targets", None))
                    want = None
                    if targets is not None:
                        for t in targets[:16]:
                            if _price_ok(t) is not None and abs(
                                    _price_ok(t) - clean.price) <= 0.01:
                                want = _price_ok(t)
                                break
                if kind in ("entry", "stop", "target"):
                    try:
                        formed = to_utc(getattr(
                            setup, "formed_ts", None))
                    except ValueError:
                        formed = None
                    if formed is None \
                            or clean.timestamp != formed:
                        failures.append(
                            f"{tag} {kind} time != setup "
                            f"formed_ts {formed}")
                if want is None or abs(want - clean.price) > 0.01:
                    failures.append(
                        f"{tag} price {clean.price} != setup "
                        f"{kind} geometry {want}")
                elif not visible_price:
                    failures.append(
                        f"{tag} price {clean.price} outside visible "
                        f"range [{lo:.2f}, {hi:.2f}]")
            elif kind == "level":
                if not visible_price:
                    failures.append(
                        f"{tag} price {clean.price} outside visible "
                        f"range [{lo:.2f}, {hi:.2f}]")
                elif frame_ok and (
                        clean.timestamp not in frame.index
                        or clean.timestamp + pd.Timedelta(
                            minutes=TF_MINUTES[tf]) > as_of
                        or not (abs(finite_number(frame.loc[
                            clean.timestamp, "high"])
                            - clean.price) <= 0.01
                            or abs(finite_number(frame.loc[
                                clean.timestamp, "low"])
                                - clean.price) <= 0.01)):
                    # Anchored to ITS bar: matching some other
                    # bar's high at an ancient timestamp is a
                    # fabricated level.
                    failures.append(
                        f"{tag} level {clean.price} is not anchored "
                        "to a real closed bar high/low at its "
                        "timestamp (fabricated level)")
            elif not visible_price:
                failures.append(
                    f"{tag} price {clean.price} outside visible "
                    f"range [{lo:.2f}, {hi:.2f}]")
        # Setup-line completeness on a full chart view: where
        # the setup geometry sits inside the visible range,
        # its lines (or the one zone instead of the three
        # lines — never both) must actually be drawn.  A
        # chart with no setup overlays at all, and a chart
        # drawing zone+lines together, both passed before.
        if setup is not None and lo is not None \
                and len(candles) >= 30:
            prices = {}
            for kind, val in (
                    ("entry", getattr(setup, "entry", None)),
                    ("stop", getattr(setup, "stop", None))):
                prices[kind] = _price_ok(val)
            targets = plain_list(getattr(setup, "targets", None))
            prices["target"] = (
                _price_ok(targets[0])
                if targets is not None and targets
                else None)
            expected = {k for k, v in prices.items()
                        if v is not None
                        and lo - 1.0 <= v <= hi + 1.0}
            drawn = {k for k in ("entry", "stop", "target")
                     if kind_counts.get(k)}
            has_zone = bool(kind_counts.get("zone"))
            if has_zone and drawn:
                failures.append(
                    f"{tf}: zone and setup lines drawn together "
                    "(one representation only)")
            elif has_zone:
                if expected != {"entry", "stop", "target"}:
                    failures.append(
                        f"{tf}: zone drawn but setup geometry "
                        "not fully inside the visible range")
            elif drawn != expected:
                failures.append(
                    f"{tf}: setup lines {sorted(drawn)} != "
                    f"geometry inside visible range "
                    f"{sorted(expected)} (omitted annotation)")
            # Touch marker where the entry is visible and the
            # formation sits inside the candle window (the
            # zone representation carries no touch).
            try:
                formed = to_utc(getattr(setup, "formed_ts", None))
            except ValueError:
                formed = None
            if not has_zone and "entry" in expected \
                    and formed is not None and seen_ts and (
                        min(seen_ts) <= formed
                        < max(seen_ts) + pd.Timedelta(
                            minutes=TF_MINUTES[tf])) \
                    and not kind_counts.get("touch"):
                failures.append(
                    f"{tf}: touch marker omitted for visible "
                    "setup entry")
    return VisualQAReport(passed=not failures, checked=checked,
                          failures=failures[:100])


# --- Callback TOCTOU guard (chart13a) --------------------------------
# Untrusted getters/generators run mid-render and can rebind
# module vocab, helper code, function defaults, CSS/JS or
# constants; the next stage (and the next honest render)
# must judge with the original machinery.  Every public /
# internal entry restores the snapshot on entry and exit;
# stage restores above cover getter-then-render seams.
# library_path is excluded: tests legitimately plant it and
# _lib_bytes hash-verifies whatever it returns.
def _wrap13(fn):
    def _wrapped(*args, **kwargs):
        _GUARD13[0]()
        try:
            return fn(*args, **kwargs)
        finally:
            _GUARD13[0]()
    _wrapped.__name__ = getattr(fn, "__name__", "wrapped")
    _wrapped.__doc__ = getattr(fn, "__doc__", None)
    return _wrapped


for _name13 in (
        "_scrub_claims", "_scrub_lines", "_esc", "_fmt",
        "session_markers", "session_at", "copy_library",
        "_write_page", "render_chart_html",
        "render_bundle_page", "build_chart_spec",
        "visual_qa", "_chart_data", "_overlay_data",
        "_legend_html", "_chart_head_html", "_clean_overlay",
        "_candle_ts", "_normalize_candle", "_candle_error",
        "_aware_ts", "_text_ok", "_symbol_ok", "_price_ok",
        "_claim_symbol", "_scale_ok", "_fold_variants",
        "_encoded_claim", "_seq13", "_rot13_claim"):
    globals()[_name13] = _wrap13(globals()[_name13])
for _cls13 in (Overlay, ChartSpec, VisualQAReport):
    for _meth13 in ("__post_init__", "as_dict", "_revalidated"):
        if _meth13 in vars(_cls13):
            setattr(_cls13, _meth13,
                    _wrap13(vars(_cls13)[_meth13]))


def _make_guard13():
    # Charts14c: callback __code__/defaults/kwdefaults/
    # closure, builtins and sys.modules rebinding repaired
    # too; an integrity seam repairs the restore itself.
    import builtins as _builtins14
    import sys as _sys14
    snap = {k: v for k, v in globals().items()
            if k != "library_path"
            and not (k.startswith("__") and k.endswith("__"))}
    code14 = {}

    def _snap_code(fn):
        if callable(fn) and hasattr(fn, "__code__"):
            code14[id(fn)] = (
                fn, fn.__code__, fn.__defaults__,
                fn.__kwdefaults__,
                tuple(cell.cell_contents
                      for cell in (fn.__closure__ or ())))
            for cell in (fn.__closure__ or ()):
                _snap_code(cell.cell_contents)

    for v in snap.values():
        _snap_code(v)
    methods = {}
    for cls in (Overlay, ChartSpec, VisualQAReport):
        for meth in ("__post_init__", "as_dict",
                     "_revalidated"):
            if meth in vars(cls):
                methods[(cls, meth)] = vars(cls)[meth]
                _snap_code(vars(cls)[meth])
    theme = dict(THEME)
    _builtins_dict14 = vars(_builtins14)
    builtins_snap = dict(_builtins_dict14)
    modules_snap = dict(_sys14.modules)

    def _repair_code():
        for fn, code, defaults, kw, cells in \
                code14.values():
            try:
                if fn.__code__ is not code:
                    fn.__code__ = code
                if fn.__defaults__ != defaults:
                    fn.__defaults__ = defaults
                if fn.__kwdefaults__ != kw:
                    fn.__kwdefaults__ = kw
                for cell, contents in zip(
                        fn.__closure__ or (), cells):
                    if cell.cell_contents is not contents:
                        cell.cell_contents = contents
            except Exception:  # noqa: BLE001,S110
                pass

    def restore():
        _repair_code()
        globals().update(snap)
        for (cls, meth), fn in methods.items():
            setattr(cls, meth, fn)
        THEME.clear()
        THEME.update(theme)
        for name, value in builtins_snap.items():
            if _builtins_dict14.get(name) is not value:
                _builtins_dict14[name] = value
        for name, value in modules_snap.items():
            if _sys14.modules.get(name) is not value:
                _sys14.modules[name] = value
        _repair_code()

    def integrity():
        for fn, snap_code in ((restore, restore_snap),
                              (integrity, integrity_snap)):
            try:
                if fn.__code__ is not snap_code[0]:
                    fn.__code__ = snap_code[0]
                if fn.__defaults__ != snap_code[1]:
                    fn.__defaults__ = snap_code[1]
            except Exception:  # noqa: BLE001,S110
                pass
        restore()

    restore_snap = (restore.__code__, restore.__defaults__)
    integrity_snap = (integrity.__code__,
                      integrity.__defaults__)
    return (integrity, snap)


_GUARD13 = _make_guard13()
