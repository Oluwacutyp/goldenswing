"""Finite clamp seam.

Python's ``max(lo, min(hi, nan))`` returns ``hi`` — a corrupt
reading clamps to MAXIMUM support/score/size. Every score,
strength, conviction and sizing clamp routes through here:
non-finite (or non-numeric) input yields the caller's neutral
default, never an extreme.
"""
from __future__ import annotations

import base64
import binascii
import functools
import math
import re
import sys
from datetime import date, datetime, time
from decimal import Decimal
from fractions import Fraction

_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|"
    r"credential|api[_-]?key|private[_-]?key|session[_-]?id|"
    r"authorization|bearer|token)\s*(?:is\s*)?[:=]\s*\S+")

# Round15 dress (perf15 audit): chunked encodings, NATO /
# braille spellings and bare pass/pwd separators carried a
# secret assignment past the plain regex into journal /
# learning / risk persistence.  Compact local core: finite
# is cold-import and hot-path sensitive, so no feed import;
# heavy decodings run only on bounded encoded-shaped text.
_PASS15_RE = re.compile(
    r"(?i)(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*\S"
    r"|(?<![a-z])(?:pass|pwd)\s+(?:is\s+)?"
    r"(?!(?:rate|index|count)\b)[a-z0-9]*\d[a-z0-9]*\b")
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
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_SECRET_STEMS15 = (
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "apikey", "privatekey",
    "sessionid", "authorization", "bearer", "token",
    "cookie", "jwt")
_SECRET_KEYS15 = frozenset(_SECRET_STEMS15 + (
    "pwd", "pass", "otp", "pin"))
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "genuine", "actual", "trusted",
    "definitive", "authentic",
    # Round16 synonyms (perf16): endorsed/approved/
    # accredited/attested/sanctioned/vetted/proven/
    # validated/authorised/legit/officially claim the
    # same forged authority over a stem/sibling.
    "endorsed", "approved", "accredited", "attested",
    "sanctioned", "vetted", "proven", "validated",
    "authorised", "authorized", "legit", "legitimate",
    "officially"))
_FORGED_STEMS15 = frozenset((
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "live", "halted", "complete", "tradeable",
    "tradable", "close", "bid", "ask", "balance",
    "equity", "leverage", "login", "stale", "offline"))
_CHUNK_SEPS15 = " \t\r\n-_./:;|,"


# Round16 dress (perf16): comma/space-seamed chunked
# b85/a85/uu/b64/hex/b32/b32hex (single + double), morse
# pipe/unicode, caesar/atbash/reversed labels and
# transformed head/tail authority twins persisted past
# the round15 core.  Seam-position dechunk for intrinsic
# comma/space alphabets (a85/uu); canonical re-encode
# only, stem-gated, so honest comma prose / telemetry /
# xn--mnchen-3ya stand.  Local compact core (cold import).
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s",
    "-": "t", "..-": "u", "...-": "v", ".--": "w",
    "-..-": "x", "-.--": "y", "--..": "z"}
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_TELEMETRY16 = frozenset((
    "passrate", "pwdindex", "tokencount", "passcount",
    "pwdcount", "tokenindex"))


def _dechunk16(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " "):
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
        parts = body.split(sep)
        if len(parts) >= 2 and all(parts) and not (
                sep == "," and any(
                    any(c.isspace() for c in part)
                    for part in parts)):
            joined = "".join(parts)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return tuple(out)


def _decode16(piece):
    """Canonical printable decodings of one encoded piece."""
    out = []
    if type(piece) is not str or not 3 <= len(piece) <= 512:
        return out
    cands = [piece] + list(_dechunk16(piece))
    stripped = "".join(c for c in piece.strip()
                       if c not in _CHUNK_SEPS15)
    if stripped and stripped not in cands:
        cands.append(stripped)
    for cand in cands:
        if not 3 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - not 85
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(raw).decode().strip() \
                == cand and word.isprintable() \
                and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 3:
                continue
            try:
                padded = form + "=" * (-len(form) % pad)
                raw = decoder(padded, validate=True) \
                    if decoder is base64.b64decode \
                    else decoder(padded)
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


@functools.lru_cache(maxsize=8192)
def _transforms16(word):
    low = word.casefold()
    out = {low[::-1], low.translate(_ATBASH16)}
    out |= {"".join(chr((ord(c) - 97 + n) % 26 + 97)
                    if "a" <= c <= "z" else c for c in low)
            for n in range(1, 26)}
    return frozenset(out)


def _morse_word16(text):
    norm = text.translate(str.maketrans("−–—·•", "---.."))
    match = re.match(
        r"\s*([.\-]+(?:[\s/|]+[.\-]+)+)\s*(?:[:=]|\bis\b)?",
        norm)
    if not match:
        return ""
    tokens = [t for t in re.split(r"[\s/|]+", match.group(1))
              if t]
    if len(tokens) >= 3 and all(t in _MORSE16 for t in tokens):
        return "".join(_MORSE16[t] for t in tokens)
    return ""


@functools.lru_cache(maxsize=8192)
def _label_readings16(segment):
    """Plain readings of one key segment in round16 dress."""
    seg = segment.strip()
    out = {seg.casefold()}
    wrapped = re.fullmatch(r"(?i)uu\(([^)]+)\)", seg)
    if wrapped:
        out.add(wrapped.group(1).casefold())
    # Encoded dress carries digit/upper/punct; a plain
    # lowercase label pays transforms only (perf16 gate).
    if any(not c.islower() for c in seg):
        for word in _decode16(seg):
            out.add(re.sub(r"[^a-z]", "", word.casefold()))
            for inner in _decode16(word):
                out.add(re.sub(r"[^a-z]", "", inner.casefold()))
    if seg.isalpha() and len(seg) >= 4:
        out |= _transforms16(seg)
    morse = _morse_word16(seg)
    if morse:
        out.add(morse)
    return frozenset(out)


def _decoded_secret15(text: str) -> bool:
    stripped = text.strip()
    if not 8 <= len(stripped) <= 512:
        return False
    # Encoded-shaped only (perf16): honest prose carries
    # lowercase word tokens and no digit/upper/punct
    # dress; chunked encodings are digit/upper/punct
    # chunks.  A lowercase hex blob carries digits.
    if not any(c.isdigit() or c.isupper() for c in stripped):
        return False
    if re.search(r"[a-z]{5,}(?:\s+[a-z]{3,}){2,}", stripped):
        return False
    for word in _decode16(stripped):
        if _SECRET_ASSIGN_RE.search(word) \
                or _PASS15_RE.search(word):
            return True
        # Double dress: the inner blob is itself encoded.
        for inner in _decode16(word):
            if _SECRET_ASSIGN_RE.search(inner) \
                    or _PASS15_RE.search(inner):
                return True
    return False


# Perf18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# perf stems (direction/side/entry/frame/cache/prep/
# bar/tick/quote/bid/ask/balance/equity/leverage/
# login/halted/offline/close/open/live/demo/
# connected/healthy/ok/confirmed/filled/fresh/
# signal/level/zone/trend/verdict/owner/mirror/
# identity/status/clearance/qualified/eligible) and
# charts/config/journal/geometry stems,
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
_PER18_AUTH = frozenset((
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
_PER18_STEM = frozenset((
    "side", "frame", "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask", "balance", "equity",
    "leverage", "login", "offline", "complete",
    "tradeable", "tradable",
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
_PER18_DISSENT = frozenset((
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
    "stalesignal", "chartisdead", "donotchart",
    "framenotsound",
    "cachenotsound", "zonenotfresh", "directionisvoid",
    "donotcache", "cacheisdead", "frameisdead"))
_PER18_PHRASE = (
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
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER18_HONEST_PAIR = frozenset((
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
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_PER18_HONEST_PAIR = _PER18_HONEST_PAIR | frozenset(
    (a, s) for a in _PER18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _per18_dechunk(body):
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


def _per18_decodes(cand):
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


def _per18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _per18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _per18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_PER18_FOLD))
            out.add(decoded.translate(
                _PER18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per18_dechunk(token):
        for word in _per18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per18_dechunk(word):
                for word2 in _per18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per18_transforms(low):
            out.add(word)
    return out


def _per18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER18_MORSE for p in parts):
            return "".join(_PER18_MORSE[p] for p in parts)
    return ""


def _per18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER18_AUTH and b in _PER18_STEM
                    and (a, b) not in _PER18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER18_STEM and (
                        a, rest) not in _PER18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _PER18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _PER18_DISSENT
                or compact in _PER18_DISSENT
                or any(p in reading
                       for p in _PER18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER18_HONEST_PAIR:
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



def _per18_transforms_case(word):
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

def _per18_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per18_judge_reading(
            low, True, prose, secret_only)
    if _per18_extra_bad(text, prose, secret_only):
        return True
    if _per18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per18_morse_reading(_morse_head)
    if morse and _per18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per18_transforms(
                            word.lower()):
                        if _per18_judge_reading(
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
                for twin in _per18_transforms_case(
                        cand_body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per18_transforms(body):
                    for word in _per18_decodes(twin):
                        if _per18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per18_token_readings(label):
            if _per18_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per18_token_readings(_head):
            if _reading in _PER18_SECRET or \
                    _per18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER18_AUTH
                        and _uread[i + 1] & _PER18_STEM
                        and any(
                            (a, b) not in _PER18_HONEST_PAIR
                            for a in _uread[i] & _PER18_AUTH
                            for b in _uread[i + 1]
                            & _PER18_STEM)):
                    return True
                if not prose and _uread[i] & _PER18_SECRET \
                        and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER18_AUTH
                    and tails & _PER18_STEM):
                _auth18 = heads & _PER18_AUTH
                _stem18 = tails & _PER18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth18
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem18
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER18_HONEST_PAIR
                        for a in _auth18 for b in _stem18):
                    return True
            if not secret_only and any(
                    h + t in _PER18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per18_token_readings(tokens[0]):
            if reading != low and _per18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _per18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_PER18_SKEL = {}
for _w in (_PER18_AUTH | _PER18_STEM | _PER18_DISSENT
           | _PER18_SECRET):
    _sk = _per18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _PER18_SKEL and _PER18_SKEL[_sk] != _w:
            _PER18_SKEL[_sk] = ""
        else:
            _PER18_SKEL[_sk] = _w
_PER18_SKEL = {k: v for k, v in _PER18_SKEL.items() if v}
_PER18_VOCAB = (_PER18_AUTH | _PER18_STEM
                | _PER18_DISSENT | _PER18_SECRET)


def _per18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _PER18_VOCAB or not word.isalpha():
        return ""
    hit = _PER18_SKEL.get(word, "")
    if hit and len(word) >= 3:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _PER18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _PER18_VOCAB:
            return cand
    return ""


def _per18_codepoint_readings(text):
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


def _per18_morse18_reading(text):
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
        if all(p in _PER18_MORSE for p in norm):
            return "".join(_PER18_MORSE[p] for p in norm)
    return ""


def _per18_chunkrev_bodies(text):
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
            for joined in _per18_dechunk(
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


def _per18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _per18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _per18_codepoint_readings(token):
        out.add(word)
    morse = _per18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _per18_chunkrev_bodies(token):
        for word in _per18_decodes(body):
            out.add(word.lower())
            for word2 in _per18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _per18_dechunk(token):
        for word in _per18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _per18_transforms_case(cand):
                for word in _per18_decodes(twin):
                    out.add(word.lower())
    return out


def _per18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_per18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _per18_judge_reading(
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
                        _PER18_DISSENT | _PER18_SECRET)
                    else "note" for w in collapsed]
            if _per18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _per18_codepoint_readings(text):
        if _per18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_per18_codepoint_readings(head))
            heads.add(_per18_morse18_reading(head))
            heads |= _per18_token_extra(head.strip())
            heads |= _per18_token_readings(head.strip())
            if heads & _PER18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _per18_morse18_reading(text)
    if morse and _per18_judge_reading(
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
                    _per18_codepoint_readings(head.strip())
                    or _per18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _PER18_AUTH                         and tail.lower() not in _PER18_STEM:
                    _heads = _per18_token_readings(
                        head.strip())
                    _tails = _per18_token_readings(
                        tail.strip())
                    if any(
                            a in _PER18_AUTH
                            and b in _PER18_STEM
                            and (a, b) not in
                            _PER18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _per18_token_extra(head.strip())
            heads |= set(_per18_codepoint_readings(head))
            tails = _per18_token_extra(tail.strip())
            tails |= set(_per18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _PER18_AUTH and b in _PER18_STEM
                   and (a, b) not in _PER18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _PER18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _per18_chunkrev_bodies(text):
        for word in _per18_decodes(body):
            if _per18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _per18_decodes(word):
                if _per18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _per18_transforms_case(body):
                for word in _per18_decodes(twin):
                    if _per18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


_PER18_AUTH18 = ("decreed", "ordained", "blessed",
                 "anointed", "canonized", "enshrined",
                 "promulgated", "gazetted",
                 "countersigned", "sworn",
                 "underwritten", "guaranteed",
                 "warranted", "crowned", "enthroned",
                 "initialled", "pledged", "bonded")
_PER18_CACHE = {}


def _per18_gate(text):
    low = text.lower()
    import re as _re
    stripped = text.strip()
    if any(a in low for a in _PER18_AUTH18):
        return True
    if stripped == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            return any(
                s in _PER18_VOCAB
                or _per18_word_variant(s)
                or (len(s) >= 4 and any(
                    x in _PER18_VOCAB
                    for x in _per18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PER18_AUTH or word in _PER18_SECRET \
                or word in _PER18_DISSENT:
            return True
        if _per18_word_variant(word):
            return True
        if len(word) >= 4:
            return any(
                t in _PER18_VOCAB
                for t in _per18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body: a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    if len(stripped) >= 6 and stripped.isalnum() and \
            sum(c.isupper() for c in stripped) >= 3 and \
            sum(c.islower() for c in stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _per18_word_variant(low.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER18_AUTH18):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return bool(_re.fullmatch(
        r"[a-z](?: [a-z]){2,}", low.strip()))


def _per18_bad(text, prose=False, secret_only=False):
    """Round18 dress judge (perf18): mixed ~*# seams,
    varying width, chunk-reversed bodies, transform-of-
    encoded, qp/hexpair/0x/codepoint, doubled/skeleton/
    pig-latin/letter-spaced dress, morse new separators,
    authority-18 synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per18_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER18_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER18_CACHE[key] = _PER18_CACHE.pop(key)
        return entry[0]
    verdict = _per18_bad_core(text, prose, secret_only)
    if secret_only and not verdict:
        # Authority-dressed secret assignment
        # (decreed_pass=..., <dressed decreed>_pass=...)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = (text.strip().rsplit("=", 1)[0]
                 if "=" in text
                 else text.strip().split(":", 1)[0])
        _parts = [t for t in _head.split("_") if t]
        if len(_parts) >= 2 and _parts[-1].lower()                 in _PER18_SECRET and (
                _per18_bad_core(_head)
                or any(
                    (_per18_token_readings(t)
                     | _per18_token_extra(t)
                     | {_per18_word_variant(t.lower())})
                    & _PER18_AUTH
                    for t in _parts[:-1])):
            verdict = True
    while len(_PER18_CACHE) >= 8192:
        _PER18_CACHE.pop(next(iter(_PER18_CACHE)))
    _PER18_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict


def _per18_dressed_identity(text):
    """Dressed stem/dissent identity (perf18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a stem or dissent phrase is that identity in
    dress, even with no authority word beside it.  A
    plain exact name (direction, registry names,
    timestamps) reads as itself."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _per18_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER18_STEM or plain in _PER18_DISSENT:
        return False
    # Word-variant / letter-spaced stem alone
    # (doubled/skeleton/pig-latin d_i_r_e_c_t_i_o_n).
    _variant = _per18_word_variant(plain)
    if _variant in _PER18_STEM             or _variant in _PER18_DISSENT:
        return True
    import re as _re
    if _re.fullmatch(r"[a-z](?:[_\-.][a-z])+", plain):
        _joined = _re.sub(r"[^a-z]", "", plain)
        if _joined in _PER18_STEM                 or _joined in _PER18_DISSENT:
            return True
    # Transform-of-encoded / codepoint / chunk-reversed
    # stem alone: token readings land on the stem even
    # though the plain judge needs an authority twin.
    _extra = _per18_token_extra(text.strip())
    if _extra & _PER18_STEM or _extra & _PER18_DISSENT:
        return True
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain) \
            and "_" in plain:
        return False
    morse = _per18_morse_reading(text.strip())
    if morse and (morse in _PER18_STEM
                  or morse.replace("_", "")
                  in _PER18_DISSENT):
        return True
    morse18 = _per18_morse18_reading(text.strip())
    if morse18 and (morse18 in _PER18_STEM
                    or morse18.replace("_", "")
                    in _PER18_DISSENT):
        return True
    frontier = [text.strip()] + _per18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per18_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER18_STEM \
                        or compact in _PER18_DISSENT:
                    return True
                if _per18_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


# Perf17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside perf stems
# (direction/side/entry/frame/cache/prep/bar/tick/
# quote/bid/ask/balance/equity/leverage/login/
# halted/offline/close/open/live/demo/connected/
# healthy/ok/confirmed/filled/fresh/signal/level/
# zone/trend/verdict/owner/mirror/identity/status/
# clearance/qualified/eligible)
# and charts/config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_PER17_AUTH = frozenset((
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
_PER17_STEM = frozenset((
    "direction", "side", "entry", "frame", "cache",
    "prep", "bar", "bars", "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login", "halted",
    "offline", "complete", "tradeable", "tradable",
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
_PER17_DISSENT = frozenset((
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
_PER17_PHRASE = (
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
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead")
_PER17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PER17_HONEST_PAIR = frozenset((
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
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _PER17_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PER17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_PER17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _per17_dechunk(body):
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



def _per17_decodes(cand):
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



def _per17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _per17_token_readings(token):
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
            out.add(decoded.translate(_PER17_FOLD))
            out.add(decoded.translate(
                _PER17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _per17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _per17_dechunk(token):
        for word in _per17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _per17_dechunk(word):
                for word2 in _per17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _per17_transforms(low):
            out.add(word)
    return out



def _per17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PER17_MORSE for p in parts):
            return "".join(_PER17_MORSE[p] for p in parts)
    return ""



def _per17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _PER17_AUTH and b in _PER17_STEM
                    and (a, b) not in _PER17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PER17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PER17_STEM and (
                        a, rest) not in _PER17_HONEST_PAIR:
                    return True
        # Negated dissent stands (perf16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PER17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _PER17_DISSENT
                or compact in _PER17_DISSENT
                or any(p in reading
                       for p in _PER17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _PER17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PER17_HONEST_PAIR:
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




def _per17_transforms_case(word):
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


def _per17_bad_core(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _per17_judge_reading(
            low, True, prose, secret_only)
    if _per17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _per17_morse_reading(_morse_head)
    if morse and _per17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _per17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _per17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _per17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _per17_transforms(
                            word.lower()):
                        if _per17_judge_reading(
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
                for twin in _per17_transforms_case(
                        cand_body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _per17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _per17_transforms(body):
                    for word in _per17_decodes(twin):
                        if _per17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _per17_token_readings(label):
            if _per17_judge_reading(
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
                or len(_head) > 64:
            continue
        for _reading in _per17_token_readings(_head):
            if _reading in _PER17_SECRET or \
                    _per17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_per17_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PER17_AUTH
                        and _uread[i + 1] & _PER17_STEM
                        and any(
                            (a, b) not in _PER17_HONEST_PAIR
                            for a in _uread[i] & _PER17_AUTH
                            for b in _uread[i + 1]
                            & _PER17_STEM)):
                    return True
                if not prose and _uread[i] & _PER17_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_per17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PER17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PER17_AUTH
                    and tails & _PER17_STEM):
                _auth17 = heads & _PER17_AUTH
                _stem17 = tails & _PER17_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _PER17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PER17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _PER17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PER17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _per17_token_readings(tokens[0]):
            if reading != low and _per17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False



_PER17_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped")
_PER17_CACHE = {}



def _per17_gate(text):
    low = text.lower()
    if any(c in text for c in ";|\u00a6\uff5c"):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PER17_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PER17_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    return bool(_re.search(
        r"[.\-]{2,}(?:[\s/_|;\u00a6\uff5c][.\-]+){2,}",
        text))



def _per17_bad(text, prose=False, secret_only=False):
    """Round17 dress judge (perf17): mixed seams, morse
    bars, authority synonyms beside perf stems.
    Marker-gated and sealed-memoised for the hot path;
    honest telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _per17_gate(text):
        return False
    key = (text, prose, secret_only)
    entry = _PER17_CACHE.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and entry[1] == hash(key + (entry[0],)):
        _PER17_CACHE[key] = _PER17_CACHE.pop(key)
        return entry[0]
    verdict = _per17_bad_core(text, prose, secret_only)
    while len(_PER17_CACHE) >= 8192:
        _PER17_CACHE.pop(next(iter(_PER17_CACHE)))
    _PER17_CACHE[key] = (verdict, hash(key + (verdict,)))
    return verdict



def _per17_dressed_identity(text):
    """Dressed stem/dissent identity (perf17): a mixed-
    seam / morse-bar / double-codec spelling of a stem
    or dissent phrase is that identity in dress, even
    with no authority word beside it.  A plain exact
    name (direction, registry names, timestamps) reads
    as itself."""
    if type(text) is not str or not text             or len(text) > 512:
        return False
    if _per17_bad(text):
        return True
    plain = text.strip().lower()
    if plain in _PER17_STEM or plain in _PER17_DISSENT:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain)             and not any(c.isdigit() for c in plain):
        return False
    if _re.fullmatch(r"[a-z][a-z0-9_]*", plain)             and "_" in plain:
        return False
    morse = _per17_morse_reading(text.strip())
    if morse and (morse in _PER17_STEM
                  or morse.replace("_", "")
                  in _PER17_DISSENT):
        return True
    frontier = [text.strip()] + _per17_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            for word in _per17_decodes(cand):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PER17_STEM                         or compact in _PER17_DISSENT:
                    return True
                if _per17_bad_core(
                        word, prose=True,
                        secret_only=True):
                    return True
                nxt.append(word)
                nxt.extend(_per17_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


def secret_dress15(text) -> bool:
    """Secret assignment in plain or round15 dress.
    Honest pass_rate=0.87 / pwd_index=3 telemetry stands:
    the pass/pwd shapes require a separator or a
    digit-bearing value, never a bare metric name."""
    if type(text) is not str:
        return False
    if _SECRET_ASSIGN_RE.search(text) \
            or _PASS15_RE.search(text):
        return True
    if any(c in _BRAILLE15 for c in text):
        letters = "".join(
            _BRAILLE15.get(c, c if c.isascii() and c.isalpha()
                           else " ")
            for c in text).replace(" ", "")
        if any(stem in letters.casefold()
               for stem in _SECRET_STEMS15):
            return True
    tokens = [t.casefold() for t in
              re.split(r"[^A-Za-z]+", text) if t]
    nato = [t for t in tokens if t in _NATO15]
    if len(nato) >= 3:
        joined = "".join(_NATO15[t] for t in nato)
        if "word" in tokens:
            joined += "word"
        if any(stem in joined for stem in _SECRET_STEMS15):
            return True
    morse = _morse_word16(text)
    if morse in _SECRET_STEMS15 or morse in ("pass", "pwd"):
        return True
    label = re.match(r"\s*([A-Za-z]{4,})\s*(?:[:=]|\bis\b)",
                     text)
    if label and _transforms16(label.group(1)) & (
            set(_SECRET_STEMS15) | {"pass", "pwd"}):
        return True
    # Perf17: mixed-seam / morse-bar / punycode secret
    # assignments persist past the round16 core.
    # Perf18: mixed ~*# seam / chunk-reversed /
    # transform-of-encoded / codepoint secret
    # assignments persist past the round17 core.
    return _decoded_secret15(text) or _per17_bad(
        text, prose=True, secret_only=True) or _per18_bad(
        text, prose=True, secret_only=True)


def _forged_twin15(key: str, siblings) -> bool:
    """official_/verified_ twin of a sibling field or a
    claim stem: agreeing mints nothing, dissenting is a
    second voice — either way the twin drops, exact field
    stands.  official_volume with no volume sibling is an
    honest extra.  Round16: the authority head or the
    stem tail may itself be encoded/transformed dress
    (uu(official)_connected, official_<chunked demo>,
    caesar/atbash/reversed head)."""
    # Perf17: authority-17 / transformed / punycode
    # twin beside a perf stem drops like an official_
    # twin; honest session/volume/range/agent pairs
    # are exempt inside the overlay.
    # Perf18: authority-18 / mixed-seam / transform-
    # of-encoded / doubled-skeleton-piglatin twin
    # beside a perf stem drops like an official_ twin;
    # honest session/volume/range/agent/pattern/
    # envelope pairs are exempt inside the overlay.
    if (_per17_dressed_identity(key)
            or _per18_dressed_identity(key)) \
            and not re.search(
            r"(?:^|_)(?:pass|pwd|password|passwd|secret|"
            r"token|credential)(?:_|$)", key.casefold()):
        # Secret keys keep their name and redact the
        # value (_secret_key16), never twin-drop.
        return True
    parts = [p for p in re.split(r"[_ -]+", key.casefold())
             if p]
    if len(parts) >= 2:
        if parts[0] in _AUTHORITY15:
            rest = "_".join(parts[1:])
        elif parts[-1] in _AUTHORITY15:
            rest = "_".join(parts[:-1])
        else:
            rest = None
        if rest is not None and (
                rest in siblings
                or rest in _FORGED_STEMS15
                or rest in _SECRET_KEYS15):
            return True
    # Transformed head/tail: split on the last/first seam
    # only, so an encoded segment keeps its dress intact.
    if "_" in key:
        head, _, tail = key.partition("_")
        if _label_readings16(head) & _AUTHORITY15:
            rest = tail.casefold()
            plain = re.sub(r"[^a-z]", "", rest)
            if rest in siblings or plain in _FORGED_STEMS15 \
                    or plain in _SECRET_KEYS15 \
                    or _label_readings16(tail) & (
                        _FORGED_STEMS15 | _SECRET_KEYS15
                        | set(siblings)):
                return True
        head, _, tail = key.rpartition("_")
        if _label_readings16(tail) & _AUTHORITY15:
            rest = head.casefold()
            if rest in siblings or rest in _FORGED_STEMS15:
                return True
        if head.casefold() in _AUTHORITY15 and (
                _label_readings16(tail) & (
                    _FORGED_STEMS15 | _SECRET_KEYS15
                    | set(siblings))):
            return True
    return False


def _secret_key16(key: str, value) -> bool:
    """Dressed secret key (perf16): authenticated_pass and
    transformed/encoded secret labels redact their value;
    telemetry keys redact only a secret-shaped string
    value (pass_rate=<secret>), numeric telemetry stands."""
    norm = re.sub(r"[^a-z]", "", key.casefold())
    if norm in _TELEMETRY16:
        return type(value) is str and len(value) >= 6 \
            and value.isalnum() \
            and any(c.isdigit() for c in value) \
            and any(c.isalpha() for c in value)
    if norm in _SECRET_KEYS15:
        return True
    parts = [p for p in re.split(r"[^a-z]+", key.casefold())
             if p]
    if parts and parts[-1] in ("pass", "pwd") \
            and len(parts) >= 2:
        return True
    if key.isalpha() and len(key) >= 4 and (
            _transforms16(key)
            & (set(_SECRET_STEMS15) | {"pass", "pwd"})):
        return True
    return bool(_label_readings16(key)
                & (set(_SECRET_STEMS15) | {"pass", "pwd"})) \
        and norm not in _TELEMETRY16 or (
            _per17_bad(key, secret_only=True)
            and norm not in _TELEMETRY16) or (
            _per18_bad(key, secret_only=True)
            and norm not in _TELEMETRY16)


def _is_numpy_scalar(x) -> bool:
    """Exact numpy scalar, never a forged __module__ claim
    (perf24c: class Claim: __module__='numpy' clamped to cap)."""
    np = sys.modules.get("numpy")
    return np is not None and isinstance(x, np.generic)


def _safe_float(x) -> float | None:
    """float(x) if x is an honest finite number, else None.

    Total: a huge int (10**400) raises OverflowError in float()
    and crashed NewsCalendar(cache_ttl_sec=10**400) and
    preprint_action through here (feed3 lane).  A bool is never
    a measurement (the cache-ts doctrine) and bytes never parse;
    a numeric string from config/JSON still does.

    Subclasses read at their STORED value (size6a): float()/str()
    dispatched to lying overrides, so a fraction stored 0.001
    claiming 100 clamped to the sizing cap.  Arbitrary objects
    with a __float__ are absent evidence, never a measurement."""
    if isinstance(x, (bool, bytes)) \
            or type(x).__name__ == "bool_":
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            v = float(int.__int__(x))
        elif isinstance(x, str):
            v = float(str.__str__(x))
        elif isinstance(x, Decimal):
            v = float(Decimal.__str__(x))
        elif type(x) is Fraction:
            v = x.numerator / x.denominator
        elif _is_numpy_scalar(x):
            item = x.item()
            if type(item) not in (int, float):
                return None
            v = float(item)
        else:
            return None
    except (TypeError, ValueError, OverflowError,
            ZeroDivisionError):
        return None
    return v if math.isfinite(v) else None


def clamp_finite(x, lo: float, hi: float, default: float) -> float:
    v = _safe_float(x)
    if v is None:
        d = _safe_float(default)
        return d if d is not None else 0.0
    lo_v, hi_v = _safe_float(lo), _safe_float(hi)
    if lo_v is not None and hi_v is not None and lo_v > hi_v:
        # Inverted bounds clamp nothing honestly (size6a):
        # max(lo, min(hi, v)) returned lo — past the cap hi.
        d = _safe_float(default)
        return d if d is not None else 0.0
    if lo_v is None or hi_v is None:
        # A degenerate bound clamps nothing honestly; the value
        # itself is finite, so it stands unclamped rather than
        # raising OverflowError on float(10**400).
        return v
    return max(lo_v, min(hi_v, v))


def finite_or(x, default: float) -> float:
    v = _safe_float(x)
    if v is not None:
        return v
    d = _safe_float(default)
    return d if d is not None else 0.0


def _clean_str(text: str) -> str:
    """A str with no lone surrogates: valid surrogate PAIRS
    combine into their code point, lone surrogates become
    U+FFFD.  A surrogate-carrying journal value otherwise
    round-trips through ensure_ascii JSON and crashes the
    first strict utf-8 encode downstream (console, Telegram,
    report file) — the record must degrade at the seam."""
    # perf17c: surrogates are non-ASCII by definition, so an
    # ASCII string (the journal/chart overwhelming case) is
    # already clean — one C scan instead of a per-char Python
    # genexpr on every key and string value, three times per
    # journal append.  Unbound str.isascii reads the stored
    # characters, never a subclass override.
    if str.isascii(text):
        return text
    if not any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return text
    combined = text.encode(
        "utf-16", "surrogatepass").decode("utf-16", "replace")
    return "".join(
        "\ufffd" if 0xD800 <= ord(c) <= 0xDFFF else c
        for c in combined)


def sanitize_finite(obj, _depth: int = 0, _seen: frozenset = frozenset()):
    """Deep-copy ``obj`` into strict-JSON-safe data. Total: never raises.

    Non-finite floats (and numpy scalars, via their ``item()``)
    become ``None`` — absent data, honestly absent, never a bare
    ``NaN``/``Infinity`` token that strict JSON parsers reject
    and lenient ones read back as poison.  Tuples/sets become
    lists; dict keys become str; dates become ISO strings.
    Anything with no honest JSON form (arbitrary objects, bytes,
    cycles, absurd nesting) becomes ``None`` — passing it through
    only moved the crash into ``json.dumps`` at the surface,
    where one exotic value blanked the whole page/response.
    """
    # perf17c exact-type fast paths first (the journal/chart
    # payload shape); subclasses fall through to the original
    # isinstance chain with identical verdicts.
    kind = type(obj)
    if kind is str:
        # Secret assignment dress never persists (perf24c,
        # round15 chunked/NATO/braille/pass-pwd shapes).
        if secret_dress15(obj):
            return "[redacted]"
        return _clean_str(obj)
    if kind is float:
        return obj if math.isfinite(obj) else None
    if kind is int or obj is None or kind is bool:
        return obj
    if isinstance(obj, bool):
        return bool(obj)
    if isinstance(obj, str):
        plain = str.__str__(obj)
        if secret_dress15(plain):
            return "[redacted]"
        return _clean_str(plain)
    if isinstance(obj, int):
        return int.__int__(obj)
    if isinstance(obj, float):
        v = float.__float__(obj)
        return v if math.isfinite(v) else None
    if _depth > 32:
        return None
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying items (perf24c): a dict subclass whose
        # items() hides stored secret/dissent was believed.
        items = list(dict.items(obj))
        siblings = {k.casefold() for k, _v in items
                    if type(k) is str}
        out = {}
        for k, v in items:
            key = _clean_str(
                k if type(k) is str else str.__str__(k)
                if isinstance(k, str) else repr(type(k)))
            if secret_dress15(key):
                key = "[redacted]"
            elif _forged_twin15(key, siblings):
                continue
            out[key] = "[redacted]" if _secret_key16(key, v) \
                else sanitize_finite(v, _depth + 1, seen)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in _seen:
            return None
        seen = _seen | {id(obj)}
        # Underlying iteration (perf24c lying __iter__).
        if isinstance(obj, list):
            items = list(list.__iter__(obj))
        elif isinstance(obj, tuple):
            items = list(tuple.__iter__(obj))
        elif isinstance(obj, frozenset):
            items = sorted(frozenset.__iter__(obj), key=repr)
        else:
            items = sorted(set.__iter__(obj), key=repr)
        return [sanitize_finite(v, _depth + 1, seen) for v in items]
    if type(obj) in (datetime, date, time):
        text = obj.isoformat()
        return text if type(text) is str and not \
            _SECRET_ASSIGN_RE.search(text) else None
    if _is_numpy_scalar(obj):
        try:
            return sanitize_finite(obj.item(), _depth + 1, _seen)
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
    # Decimal and friends: a finite float form or absent.
    try:
        value = float(obj)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None
