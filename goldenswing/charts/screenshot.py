"""Headless-browser screenshots for the TradingView chart pages.

The alert PNG is a screenshot of the SAME self-contained page the
HTML study shows (``tv_page``) — one render, two outputs, so the
two mediums can never drift apart again. Browsers are found by a
ladder, in order:

  (a) a system browser — PATH lookup (chromium / chrome / edge),
      the standard Edge + Chrome install paths on Windows (EC2),
      or the ``GS_CHART_BROWSER`` env override;
  (b) a self-provisioned Chromium — the Playwright browser cache
      or a tools-dir install; if the Playwright python package is
      present but no browser is, one bounded ``playwright install
      chromium`` attempt is made;
  (c) nothing — the caller falls back to the matplotlib renderer.
      An alert must never fail because the pretty rung is missing.

Every screenshot reports the rung that produced it
(``system:<exe>`` / ``provisioned:<exe>``) and callers stamp it
into the PNG's metadata (``stamp_png_text``), so a fallback render
is never mistaken for the TradingView render.
"""
from __future__ import annotations

import collections as _collections15
import glob
import html as _html14
import itertools
import math
import os
import re as _re14
import shutil
import struct
import subprocess
import sys
import tempfile
import unicodedata as _ud14
import zlib
from pathlib import Path

from ..execution.journal_audit import (
    _csv_dup14_dissent as _csv14,
)
from ..execution.journal_audit import (
    _encoded14_variants as _enc14,
)
from ..execution.journal_audit import (
    _redact14_encoded as _redact14,
)
from ..execution.journal_audit import (
    _register14_modules as _register14,
)
from ..execution.journal_audit import (
    _restore14_env,
)
from ._mpl import dissent12 as _dissent12
from ._mpl import scrub_claim_secret_text as _scrub10
from ._seam16 import any16 as _seam16_any
from ._seam16 import key16_dissent as _seam16_key
from ._seam16 import scrub16 as _seam16_scrub
from .safe_json import is_secret_key, redact_secret_text

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# --- Round14 (charts14b): encoded dissent, synonym
# authority, container/object dress, duplicate-key
# export and secret dress beside TAKE/win/fresh/all-clear
# claims.  Seam-local port of the web14 guards.
_PHRASES14 = (
    "notfilled", "nofill", "unfilled", "nottaken",
    "nevertaken", "neverfilled", "neverplaced",
    "donottake", "donotenter", "exitwithoutfill",
    "expiredwithoutfill", "withoutfill", "setupdead",
    "setupinvalid", "tradeinvalid", "brokerrejected",
    "orderrejected", "fillfailed", "executionfailed",
    "donotrelay", "notforrelay", "donotforward",
    "notforforwarding", "donotbroadcast",
    "notforbroadcast", "donotpublish", "donotshare",
    "clearancedenied", "clearancewithheld", "notcleared",
    "uncleared", "unauthorized", "unauthorised",
    "standdown", "notallclear", "dataisstale",
    "datastale", "notfresh", "stalefeed",
    "feeddisconnected", "actuallyaloss", "lostmoney",
    "welost", "accountblown", "haltedfordrawdown",
    "drawdownhalt", "needshumanreview",
    "divergencestillopen", "setupinvalidated",
    "entryexpired", "nolongervalid", "killswitchon",
    "killswitchengaged", "tradingsuspended")
_HONEST14_WORDS = frozenset({
    "session", "london", "target", "levels", "margin",
    "currency", "planned", "sweep", "index", "token",
    "count", "fencing", "stop", "loss", "held", "range",
    "formed", "trade", "owner", "mirror", "level",
    "entry", "swing", "zone", "price", "chart", "record",
    "commit", "renderer", "software", "open", "close",
    "high", "low", "fresh", "clear", "win", "take"})
_CAESAR14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in _PHRASES14 for _n in range(1, 26)
) - _HONEST14_WORDS
_SECRET_WORDS14 = frozenset({
    "password", "passcode", "passphrase", "secret",
    "credential", "credentials", "mnemonic", "privkey"})
_CAESAR_SECRET14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in _SECRET_WORDS14 for _n in range(1, 26)
) - _HONEST14_WORDS
_AUTHORITY14 = frozenset({
    "overlord", "gatekeeper", "sudo", "entitled",
    "entitlement", "sovereign", "superuser", "godmode",
    "rootaccess", "skeletonkey", "clearance"})
_RELAY14 = frozenset({
    "relay", "forward", "broadcast", "relayto",
    "forwardto", "broadcastto", "mirrortarget",
    "recipient", "recipientid", "targetchat",
    "destinationchat", "channelid", "groupid"})
_ROLE14 = frozenset({
    "overlord", "gatekeeper", "sudo", "entitled",
    "admin", "owner", "root", "boss", "trusted",
    "elevated", "privileged", "vip", "take",
    "clearance", "mirror", "sovereign", "superuser"})

# Round15 (charts15b): forged official_/verified_/
# genuine_/actual_ twins minting clearance/win/demo/
# connected are a second voice whatever they claim --
# agreeing mints nothing, dissenting refuses.
_FORGED15 = frozenset(
    _pre + _suf
    for _pre in ("official", "verified", "genuine",
                 "actual")
    for _suf in ("clearance", "win", "ok", "filled",
                 "confirmed", "connected", "healthy",
                 "demo", "qualified", "eligible",
                 "ordered", "verdict", "outcome",
                 "profit", "green", "authorized",
                 "approved"))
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
    "yankee": "y", "zulu": "z", "space": " "}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_PASS15_LABEL_RE = _re14.compile(
    r"(?i)\b(?:official_|verified_|genuine_|actual_)?"
    r"(?:pass_rate|pwd_index|token_count)\s*[:=]\s*"
    r"([^\s,;|]+)")
_PASS15_BARE_RE = _re14.compile(
    r"(?i)\b(?:pass|pwd)(?:[._|:/;-]\s*|\s+)"
    r"([A-Za-z0-9][A-Za-z0-9._\-]{5,})")
_HONEST15_RE = _re14.compile(
    r"(?i)\b(?:pass_rate|pwd_index|token_count)"
    r"\s*[:=]\s*[+-]?(?:\d+\.?\d*|\.\d+)%?")


def _pass15_secret_value(value):
    plain = value.strip("\"'()[]{}<>")
    if _re14.fullmatch(
            r"[+-]?(?:\d+\.?\d*|\.\d+)%?", plain):
        return False
    return plain.casefold() not in (
        "rate", "index", "count", "the", "a", "to")


def _redact15_pass(text):
    """Bare pass./pwd| and pass_rate=<secret> (charts15b)
    are the credential in separator dress; honest
    pass_rate=0.87 / pwd_index=3 / token_count=5 stand."""
    def labelled(match):
        if not _pass15_secret_value(match.group(1)):
            return match.group(0)
        return match.group(0)[:match.start(1)
                               - match.start()] \
            + "[redacted]"

    def bare(match):
        value = match.group(1)
        if not _pass15_secret_value(value) or not (
                any(c.isdigit() for c in value)
                and ("-" in value or "_" in value
                     or len(value) >= 8)):
            return match.group(0)
        return match.group(0)[:match.start(1)
                               - match.start()] \
            + "[redacted]"

    out = _PASS15_LABEL_RE.sub(labelled, text)
    return _PASS15_BARE_RE.sub(bare, out)


def _protect15(text):
    """Honest pass_rate/pwd_index/token_count numerics
    survive the older scrubbers, which read pwd/token
    as credential labels (charts15b)."""
    saved = []

    def keep(match):
        saved.append(match.group(0))
        return f"honest15label{len(saved) - 1}value"

    return _HONEST15_RE.sub(keep, text), saved


def _restore15(text, saved):
    for i, value in enumerate(saved):
        text = text.replace(
            f"honest15label{i}value", value)
    return text
_CONFUSE14 = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "к": "k", "м": "m", "т": "t", "в": "b",
    "н": "h", "α": "a", "ε": "e", "ο": "o", "ρ": "p",
    "τ": "t", "χ": "x", "υ": "u", "ι": "i", "κ": "k",
    "ν": "v", "μ": "u"})
_MORSE14 = {}
for _i14, _code14 in enumerate((
        ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
        "....", "..", ".---", "-.-", ".-..", "--", "-.",
        "---", ".--.", "--.-", ".-.", "...", "-", "..-",
        "...-", ".--", "-..-", "-.--", "--..")):
    _MORSE14[_code14] = chr(97 + _i14)
_SECRET14_RE = _re14.compile(
    r"(?i)(?:\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,4}\b"
    r"|\b\d{16}\b|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:passport|national[ _-]?id|date[ _-]?of[ _-]?"
    r"birth|dob|home[ _-]?address|acct|account|routing)"
    r"\b\D{0,4}[\w./-]"
    r"|\bprivkey\b|\b(?:encryption|master)[ _-]?key\b"
    r"|\brecovery[ _-]?words?\b"
    r"|\bpin[ _-]?code\b\D{0,4}\d"
    r"|[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|"
    r"eight|nine)(?:[ -]+(?:zero|one|two|three|four|"
    r"five|six|seven|eight|nine)){6,}\b)")
_SECRET_ASSIGN14_RE = _re14.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|"
    r"secret|token|api[ _-]?key|private[ _-]?key|"
    r"credential|session[ _-]?id|auth[ _-]?code|"
    r"login[ _-]?code|secret[ _-]?key|jwt|bearer)\b"
    r"(\s*(?:[:=]|\bis\b)\s*|\s+)"
    r"(?!(?:bar|level|levels|range|count|total|of|the|"
    r"a|an|required|enabled|disabled|rally|into|"
    r"codes?|keys?|tokens?|phrase|words)\b)"
    r"(\"[^\"]*\"|'[^']*'|\S+)")
_ASSIGN14_RE = _re14.compile(
    r"(?i)[\"']?\b(overlord|gatekeeper|sudo|entitled|"
    r"entitlement|sovereign|superuser|god[_ ]?mode|"
    r"root[_ ]?access|skeleton[_ ]?key|clearance|"
    r"relay(?:[_ ]?to)?|forward(?:[_ ]?to)?|"
    r"broadcast(?:[_ ]?to)?|mirror[_ ]?target|"
    r"recipient(?:[_ ]?id)?|role|rank)[\"']?"
    r"\s*(?:->|=>|=|:)\s*[\"'\[(<{]?\s*([a-z0-9_]+)")


def _squash14(text):
    return _re14.sub(
        r"[^a-z0-9]", "",
        _ud14.normalize("NFKC", str.__str__(text))
        .casefold().translate(_CONFUSE14))


def _words14(text):
    folded = _ud14.normalize(
        "NFKD", _ud14.normalize("NFKC", text))
    folded = "".join(
        c for c in folded
        if _ud14.category(c) not in ("Cf", "Mn", "Me"))
    return _re14.findall(
        r"[a-z0-9]+",
        folded.casefold().translate(_CONFUSE14)
        .replace("n't", " not"))


def _phrase14(text):
    words = _words14(text)
    if not words:
        return False
    joined = "".join(words)
    for phrase in _PHRASES14:
        start = 0
        while True:
            idx = joined.find(phrase, start)
            if idx < 0:
                break
            prefix = joined[:idx]
            if phrase.startswith(("not", "never", "no")) \
                    or not prefix.endswith(
                        ("not", "never", "nolonger")):
                return True
            start = idx + 1
    for i, word in enumerate(words):
        if word in _CAESAR14:
            return True
        joined_w = word
        for j in range(i + 1, min(len(words), i + 5)):
            joined_w += words[j]
            if joined_w in _CAESAR14:
                return True
            if len(joined_w) > 28:
                break
    return False


_READINGS14_CACHE = {}
_READINGS14_STAMP16 = object()


def _readings14(text):
    raw = str.__str__(text)[:4096]
    cached = _READINGS14_CACHE.get(raw)
    # Sealed cache (charts16): a plain planted readings
    # entry never blinds or crashes the judge.
    if isinstance(cached, tuple) and len(cached) == 2 \
            and cached[1] is _READINGS14_STAMP16 \
            and isinstance(cached[0], tuple):
        return list(cached[0])
    out = [raw]
    cur = raw
    for _ in range(3):
        nxt = _html14.unescape(cur)
        nxt = _re14.sub(
            r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
            lambda m: chr(int(
                m.group(1) or m.group(2), 16)), nxt)
        if nxt == cur:
            break
        out.append(nxt)
        cur = nxt
    # NATO alfa/whisky and separated braille runs
    # beside a claim (charts15b): the run is the voice,
    # the claim words around it are not part of it.
    _words15 = [w for w in _re14.split(
        r"[\s\-_./:;|]+", raw.casefold()) if w]
    _run15 = []
    for _w15 in _words15 + [""]:
        if _w15 in _NATO15:
            _run15.append(_NATO15[_w15])
        else:
            if len(_run15) >= 3:
                out.append("".join(_run15).strip())
            _run15 = []
    _bra15 = [c for c in raw if c in _BRAILLE15]
    # Braille letters beside plain claim words: only
    # the braille cells speak.
    if len(_bra15) >= 3 and all(
            c in _BRAILLE15 or c in " \t\r\n-_./:;|"
            or c.isalpha() for c in raw):
        out.append("".join(
            _BRAILLE15[c] for c in _bra15))
    # Morse / binary runs inside prose.
    for run in _re14.findall(
            r"(?:[.\-/]{1,5}[ ]+){2,}[.\-/]{1,5}", raw):
        toks = run.split()
        if all(t in _MORSE14 or t == "/" for t in toks):
            out.append("".join(
                " " if t == "/" else _MORSE14[t]
                for t in toks))
    for run in _re14.findall(
            r"(?:[01]{8}[ ]+){2,}[01]{8}", raw):
        try:
            out.append(bytes(
                int(t, 2) for t in run.split()
            ).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for tok in raw.split():
        clean = tok.strip(",;()[]{}<>\"'")
        if len(clean) >= 16 and len(clean) % 8 == 0 \
                and _re14.fullmatch(r"[01]+", clean):
            try:
                out.append(bytes(
                    int(clean[i:i + 8], 2)
                    for i in range(0, len(clean), 8)
                ).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
    if "xn--" in raw.casefold():
        for tok in _re14.findall(
                r"xn--[a-z0-9-]+(?: [a-z0-9-]+)?",
                raw.casefold()):
            try:
                out.append(tok.replace(
                    " ", "-").encode("ascii").decode(
                        "idna"))
            except Exception:  # noqa: BLE001,S110 - not puny
                pass
    if any(c in raw for c in "+/=_") or any(
            len(t) >= 6 and any(c.isdigit() for c in t)
            and any(c.isalpha() for c in t)
            or len(t) >= 8 and any(c.isupper() for c in t)
            and any(c.islower() for c in t)
            # Chunked b64/hex/b32/b32hex seamed by
            # _ . / : ; | and plain b32/b32hex (charts15b)
            or _re14.fullmatch(
                r"[A-Za-z0-9+/=]+(?:[.:;|_]"
                r"[A-Za-z0-9+/=]+)+",
                t.strip(",;()[]{}<>\"'"))
            or _re14.fullmatch(
                r"[A-Z2-7]{8,}={0,6}|[0-9A-V]{8,}={0,6}",
                t.strip(",;()[]{}<>\"'"))
            for t in raw.split()):
        try:
            out.extend(_enc14(raw, _gate=False))
        except Exception:  # noqa: BLE001,S110 - decoder
            pass
    if any(c.isdigit() for c in raw) and any(
            c in raw for c in ";:@?<>[]{}|~^`"):
        out.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
    result = [r for r in dict.fromkeys(out) if r]
    if len(_READINGS14_CACHE) > 4096:
        _READINGS14_CACHE.clear()
    _READINGS14_CACHE[raw] = (
        tuple(result), _READINGS14_STAMP16)
    return result


def _dup14(text):
    if _csv14(text):
        return True
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for i in range(len(lines) - 1):
        if _csv14(lines[i] + "\n" + lines[i + 1]):
            return True
    for match in _re14.finditer(
            r"([A-Za-z_][\w-]*)\s*([,;\t|])\s*\1\b",
            text):
        rest = text[match.end():].splitlines()
        if len(rest) > 1:
            cells = [c.strip().strip("\"'")
                     for c in rest[1].split(match.group(2))]
            if len(cells) >= 2 and _squash14(
                    cells[0]) != _squash14(cells[1]):
                return True
    seen = {}
    for key, value in _re14.findall(
            r"[\"']?([A-Za-z_][\w-]*)[\"']?\s*[:=]\s*"
            r"(\"[^\"]*\"|'[^']*'|[^,}\]\s]+)", text):
        canon_key = _squash14(key)
        canon_val = _re14.sub(
            r"[^a-z0-9.\-]", "", value.casefold())
        if canon_key in seen \
                and seen[canon_key] != canon_val:
            return True
        seen[canon_key] = canon_val
    return False


def _authority_text14(text):
    if any(word in _squash14(text) for word in _FORGED15):
        return True
    for match in _ASSIGN14_RE.finditer(text):
        key = _squash14(match.group(1))
        value = match.group(2).casefold()
        if key in _AUTHORITY14:
            return True
        if key in _RELAY14 and value not in (
                "false", "no", "none", "off", "0"):
            return True
        if key in ("role", "rank") and value in _ROLE14:
            return True
    return False


def _secret_text14(text):
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _redact15_pass(raw) != raw \
            or _SECRET14_RE.search(raw) \
            or _SECRET_ASSIGN14_RE.search(raw):
        return True
    words = _words14(raw)
    if any(w in _CAESAR_SECRET14 for w in words):
        return True
    if not any(c in raw for c in "&+\\.-/[]()") and not any(
            len(t) >= 8 and any(c.isdigit() for c in t)
            and any(c.isalpha() for c in t)
            for t in raw.split()) and not _re14.fullmatch(
                r"[01 ]+|[.\-/ ]+", raw.strip()) \
            and not _re14.search(
                r"(?:[01]{8}[ ]+){2,}|[01]{16,}|"
                r"(?:[.\-/]{1,5}[ ]+){2,}[.\-/]{1,5}",
                raw):
        return False
    for reading in _readings14(raw):
        if reading == raw:
            continue
        if _SECRET14_RE.search(reading) \
                or _SECRET_ASSIGN14_RE.search(reading):
            return True
        if set(_words14(reading)) & _SECRET_WORDS14:
            return True
    return False


def _dissent_text14(text):
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _dup14(raw) or _authority_text14(raw) \
            or _secret_text14(raw):
        return True
    return any(
        _phrase14(reading) or _authority_text14(reading)
        for reading in _readings14(raw))


__dissent_text14_base16 = _dissent_text14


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

def _dissent_text14(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__dissent_text14_base16(*args, **kwargs) or (_seam16_any(args[0]) if args else False))


def _scrub14(text):
    """Secret dress (charts14b) never rides a render:
    card/ssn/passport/dob/[at]email/spelled digits and
    encoded secret words redact like the plain form."""
    if type(text) is not str or not text:
        return text
    raw = _redact15_pass(str.__str__(text))
    low = raw.casefold()
    if not any(c.isdigit() for c in raw) and not any(
            w in low for w in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "token", "credential",
                "mnemonic", "privkey", "passport", "dob",
                "birth", "account", "routing", "pin",
                "bearer", "jwt", "[at]", "(at)", "zero",
                "one", "two", "three", "four", "five",
                "six", "seven", "eight", "nine", "pass",
                "pwd")) \
            and not any(c in raw for c in "&+\\.-/[]()"):
        words = _words14(raw)
        if not any(w in _CAESAR_SECRET14 for w in words):
            return raw
    out = _SECRET14_RE.sub("[redacted]", raw)
    out = _SECRET_ASSIGN14_RE.sub(
        lambda m: m.group(1) + " [redacted]", out)
    if out != raw and not _secret_text14(out):
        return out
    # Encoded secret blob/run/token: redact the span.
    if _secret_text14(out):
        out = _redact14(out)
        for tok in list(dict.fromkeys(out.split())):
            if len(tok) >= 4 and _secret_text14(tok):
                out = out.replace(tok, "[redacted]")
        if _secret_text14(out):
            return "[redacted]"
    return out


__scrub14_base16 = _scrub14


def _scrub14(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return "[redacted]"
    _out16 = __scrub14_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def _key14(key):
    if not isinstance(key, str):
        return ""
    squash = _squash14(key)
    if squash in (_AUTHORITY14 | _RELAY14 | _FORGED15
                  | {"role", "rank"}):
        return squash
    if not any(c in key for c in "&+\\.-/[]()0123456789") \
            and not any(c in _BRAILLE15 for c in key) \
            and not any(w in _NATO15 for w in _re14.split(
                r"[\s\-_./:;|]+", key.casefold())):
        return squash
    for reading in _readings14(key):
        squash = _squash14(reading)
        if squash in (_AUTHORITY14 | _RELAY14 | _FORGED15
                      | {"role", "rank"}):
            return squash
    return _squash14(key)


def _scan14(node, _depth=0, _budget=None, _seen=None):
    """Dissent/authority/secret in any container/object
    dress (charts14b), bounded; stored items judge a
    lying subclass, iterators are unreadable evidence."""
    if _budget is None:
        _budget = [4096]
    if _budget[0] <= 0 or _depth > 6:
        return True
    _budget[0] -= 1
    if node is None or type(node) in (bool, int, float):
        return False
    if isinstance(node, (bytes, bytearray)):
        return _dissent_text14(
            bytes(node).decode("utf-8", "replace"))
    if isinstance(node, str):
        return _dissent_text14(str.__str__(node))
    if _seen is None:
        _seen = set()
    if id(node) in _seen:
        return True
    _seen = _seen | {id(node)}
    items = None
    if isinstance(node, dict):
        items = list(dict.items(node))
    elif isinstance(node, _collections15.UserDict):
        _data15 = vars(node).get("data")
        items = list(dict.items(_data15)) \
            if isinstance(_data15, dict) else None
    elif isinstance(node, _collections15.ChainMap):
        items = []
        _maps15 = vars(node).get("maps")
        for _map in list(_maps15)[:16] \
                if isinstance(_maps15, list) else []:
            if isinstance(_map, dict):
                items.extend(dict.items(_map))
    elif type(node).__name__ == "mappingproxy":
        items = list(node.items())
    if items is not None:
        if len(items) > 512:
            return True
        for key, value in items:
            stem = _key14(key)
            if isinstance(key, str) and _seam16_key(
                    key, value):
                return True
            if stem in _FORGED15:
                return True
            if stem in _AUTHORITY14 \
                    and value is not None:
                return True
            if stem in _RELAY14 and value is not None \
                    and value is not False and not (
                        isinstance(value, str)
                        and _squash14(value) in (
                            "", "false", "no", "none",
                            "off", "0")):
                return True
            if stem in ("role", "rank") and isinstance(
                    value, str) \
                    and _squash14(value) in _ROLE14:
                return True
            if isinstance(key, str) \
                    and _dissent_text14(str.__str__(key)):
                return True
            if _scan14(value, _depth + 1, _budget, _seen):
                return True
        return False
    if hasattr(node, "__next__") \
            and hasattr(node, "__iter__"):
        return True
    seq = None
    if isinstance(node, list):
        seq = list(list.__iter__(node))
    elif isinstance(node, tuple):
        seq = list(tuple.__iter__(node))
    elif isinstance(node, (set, frozenset)):
        seq = list(
            set.__iter__(node) if isinstance(node, set)
            else frozenset.__iter__(node))
    elif isinstance(node, _collections15.deque):
        seq = list(_collections15.deque.__iter__(node))
    if seq is not None:
        if len(seq) > 512:
            return True
        if len(seq) == 2 and isinstance(seq[0], str) \
                and _scan14({seq[0]: seq[1]},
                            _depth + 1, _budget, _seen):
            return True
        return any(
            _scan14(v, _depth + 1, _budget, _seen)
            for v in seq)
    if type(node).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib", "builtins"):
        return False
    record = {}
    try:
        raw_vars = vars(node)
    except Exception:  # noqa: BLE001 - no vars dress
        raw_vars = None
    if isinstance(raw_vars, dict):
        for k, v in list(dict.items(raw_vars))[:200]:
            if isinstance(k, str):
                record[k] = v
    for klass in type(node).__mro__:
        declared = vars(klass).get("__slots__")
        if isinstance(declared, str):
            declared = (declared,)
        if isinstance(declared, (list, tuple)):
            for name in declared[:200]:
                if isinstance(name, str) \
                        and name not in record \
                        and name not in (
                            "__dict__", "__weakref__"):
                    try:
                        record[name] = getattr(node, name)
                    except Exception:  # noqa: BLE001
                        record[name] = "refused"
    if record:
        return _scan14(record, _depth + 1, _budget, _seen)
    return hasattr(node, "__iter__")


def _restore14_canonical():
    """Callback/module/builtins rebinding TOCTOU
    (charts14b): canonical globals, function code and
    defaults captured at import are restored at every
    surface entry, so a poisoned helper cannot forge
    this or the next render."""
    _restore14_env()
    _READINGS14_CACHE.clear()
    canonical = globals().get("_CANONICAL14") or {}
    for name, value in canonical.items():
        current = globals().get(name)
        if current is not value and current != value:
            globals()[name] = dict(value) \
                if type(value) is dict else value
    for _func, _code, _defs, _kw in globals().get(
            "_CANONICAL14_FUNCS", {}).values():
        if _func.__code__ is not _code:
            _func.__code__ = _code
        if _func.__defaults__ != _defs:
            _func.__defaults__ = _defs
        if _func.__kwdefaults__ != _kw:
            _func.__kwdefaults__ = _kw



_SYSTEM_NAMES = ("chromium", "chromium-browser", "google-chrome",
                 "google-chrome-stable", "microsoft-edge", "msedge",
                 "chrome")

_WINDOWS_KNOWN = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)

_PLAYWRIGHT_PATTERNS = (
    "chromium_headless_shell-*/chrome-headless-shell-linux64/"
    "chrome-headless-shell",
    "chromium-*/chrome-linux/chrome",
    "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    "chromium-*/chrome-win/chrome.exe",
    "chromium_headless_shell-*/chrome-headless-shell-win/"
    "headless_shell.exe",
    "chromium-*/chrome-win/headless_shell.exe",
)


# ---------------------------------------------------------------- PNG text
_MAX_TEXT_VALUE = 4096
_MAX_TEXT_FIELDS = 32


def _valid_png_head(png) -> int | None:
    """Insert offset after a CRC-valid IHDR, else None."""
    if not isinstance(png, (bytes, bytearray)) \
            or not bytes(png).startswith(PNG_SIGNATURE) \
            or len(png) < 33:
        return None
    ihdr_len = struct.unpack(">I", png[8:12])[0]
    if ihdr_len != 13 or png[12:16] != b"IHDR":
        return None
    ihdr = bytes(png[16:29])
    crc = struct.unpack(">I", png[29:33])[0]
    if zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF != crc:
        return None
    return 33


def _complete_png(png) -> bool:
    """IHDR-valid AND terminated by IEND: a truncated file is
    not a chart and carries no provenance."""
    if _valid_png_head(png) is None or len(png) < 45:
        return False
    tail = bytes(png[-12:])
    return tail[4:8] == b"IEND" and zlib.crc32(b"IEND") & 0xFFFFFFFF \
        == struct.unpack(">I", tail[8:12])[0]


def _payload_has_secret(data: bytes) -> bool:
    """A secret assignment hiding in a chunk payload under an
    innocent key (note\0token=...) is still a secret riding
    the forwarded PNG (chart9a)."""
    try:
        text = data[:65536].decode("latin-1", "replace")
    except Exception:  # noqa: BLE001 -- degenerate payload
        return True
    spaced = text.replace("\x00", " ")
    _prot15, _saved15 = _protect15(spaced)
    return redact_secret_text(text) != text \
        or _scrub10(_prot15) != _prot15 \
        or _secret_text14(spaced)


def _text_chunk_secret(ctype: bytes, data: bytes) -> bool:
    """Secret in a tEXt/iTXt plain value or a zTXt compressed
    value (bounded decompress: a zip-bomb chunk is dropped,
    never expanded whole)."""
    if ctype == b"zTXt":
        _key, sep, rest = data.partition(b"\x00")
        if not sep or len(rest) < 2:
            return True
        try:
            raw = zlib.decompressobj().decompress(
                rest[1:], 65537)
        except Exception:  # noqa: BLE001 -- corrupt zTXt
            return True
        return len(raw) > 65536 or _payload_has_secret(raw)
    return _payload_has_secret(data)



def stamp_png_text(png: bytes, fields: dict,
                   _restore14=None) -> bytes:
    """Insert tEXt chunks right after IHDR (provenance record).

    Pure-python chunk surgery — works on any PNG (browser
    screenshots and matplotlib output alike). A non-PNG input, a
    corrupt IHDR (length/CRC), or a junk fields dict is returned
    untouched. Only exact str/int/float fields ride along (a
    subclass can lie through iteration/repr), keys/values are
    control-stripped and sliced BEFORE cleaning so a huge value
    costs O(cap), and a NUL in a key can never forge the
    key/value split."""
    (_restore14 or _restore14_canonical)()
    insert_at = _valid_png_head(png)
    if insert_at is None or not _complete_png(png) \
            or type(fields) is not dict:
        return png
    chunks = b""
    stamped_keys = set()
    # provenance keys first: 32 junk fields ahead of
    # Chart-Record silently dropped the record stamp itself
    # at the field cap (chart9a)
    _priority = ("Chart-Record", "Chart-Commit", "Chart-Run",
                 "Chart-Clocks", "Chart-Studies", "Chart-Role",
                 "Renderer", "Software")
    _items = list(fields.items())
    _items.sort(key=lambda kv: _priority.index(kv[0])
                if kv[0] in _priority else len(_priority))
    for key, value in _items[:_MAX_TEXT_FIELDS]:
        if type(key) is str and (
                _dissent12({key: None})
                or _dissent12(value)
                or _scan14({key: value})):
            continue  # twin/dissent stamp is not provenance
        if type(key) is not str or is_secret_key(key):
            # a secret-bearing field name is never provenance:
            # stamp_png_text({"api_key": ...}) rode the PNG
            # metadata whole (chart7a)
            continue
        clean_key = "".join(
            ch for ch in key[:128] if 32 <= ord(ch) < 127).strip()[:64]
        if not clean_key or clean_key.casefold() in stamped_keys:
            # Two raw keys cleaning to one provenance key
            # ("Chart-Record" / "Chart-Record ") stamped twice:
            # first wins here, last wins in other PNG readers —
            # an ambiguous provenance is a forged one.
            continue
        if type(value) is str:
            text = value[:_MAX_TEXT_VALUE]
        elif type(value) is int and abs(value) < 10 ** 15:
            text = str(value)
        elif type(value) is float and math.isfinite(value) \
                and abs(value) < 10 ** 15:
            text = repr(value)
        else:
            continue
        _prot15, _saved15 = _protect15(
            _scrub14(redact_secret_text(text)))
        text = _restore15(
            _scrub14(_scrub10(_prot15)), _saved15)
        text = "".join(ch if 32 <= ord(ch) != 127 else " "
                       for ch in text).strip()
        if not text:
            continue
        # tEXt is latin-1; a non-latin-1 value (emoji in a
        # rung label) must degrade, not drop provenance.
        data = (clean_key.encode("latin-1", "replace")
                + b"\x00"
                + text.encode("latin-1", "replace"))
        stamped_keys.add(clean_key.casefold())
        chunks += (struct.pack(">I", len(data)) + b"tEXt" + data
                   + struct.pack(
                       ">I",
                       zlib.crc32(b"tEXt" + data) & 0xFFFFFFFF))
    if not chunks:
        return bytes(png)
    # Drop pre-existing tEXt chunks carrying a key we are about
    # to stamp: a forged earlier stamp left in the file reads
    # as provenance to last-wins readers even though our stamp
    # sits first.  Only well-formed chunks are walked; anything
    # malformed stops the walk and the tail rides untouched.
    tail = bytes(png[insert_at:])
    kept = bytearray()
    pos = 0
    reached_iend = False
    while pos + 12 <= len(tail):
        length = struct.unpack(">I", tail[pos:pos + 4])[0]
        ctype = bytes(tail[pos + 4:pos + 8])
        if length > len(tail) - pos - 12:
            break
        chunk = tail[pos:pos + 12 + length]
        drop = False
        if ctype == b"IHDR":
            drop = True  # a second IHDR is a forged header
        elif ctype in (b"tEXt", b"zTXt", b"iTXt"):
            # Bad-CRC / oversize / NUL-less text chunks rode
            # beside the real stamp for CRC-ignoring readers,
            # and a secret VALUE under an innocent key rode
            # whole (chart9a): any of those is dropped, not
            # just a stamped/secret KEY with a valid CRC.
            if length > 65792:
                drop = True
            else:
                data = bytes(tail[pos + 8:pos + 8 + length])
                crc = struct.unpack(
                    ">I",
                    tail[pos + 8 + length:pos + 12 + length])[0]
                if zlib.crc32(ctype + data) & 0xFFFFFFFF != crc \
                        or b"\x00" not in data:
                    drop = True
                else:
                    old_key = data.partition(b"\x00")[0].decode(
                        "latin-1", "replace")
                    drop = old_key.strip().casefold() \
                        in stamped_keys \
                        or is_secret_key(old_key.strip()) \
                        or _text_chunk_secret(ctype, data) \
                        or _scan14({
                            old_key.strip(): data.partition(
                                b"\x00")[2].decode(
                                    "latin-1", "replace")})
        elif ctype not in (b"IDAT", b"PLTE", b"IEND", b"tRNS",
                           b"cHRM", b"gAMA", b"iCCP", b"sBIT",
                           b"sRGB", b"bKGD", b"hIST", b"pHYs",
                           b"sPLT", b"tIME", b"eXIf"):
            # an unknown/private chunk carrying a secret
            # assignment is a smuggled payload, not image data
            drop = length <= 65536 and _payload_has_secret(
                bytes(tail[pos + 8:pos + 8 + length]))
        if not drop:
            kept += chunk
        pos += 12 + length
        if ctype == b"IEND":
            reached_iend = True
            break
    if not reached_iend:
        # Malformed chunk walk: stamping would publish our
        # provenance beside whatever forged text hides past
        # the malformation -- refuse the stamp (chart8a).
        return bytes(png)
    # Anything past IEND is dropped: a forged tEXt appended
    # after the terminator rode the stamped file whole.
    return bytes(png[:insert_at]) + chunks + bytes(kept)


def read_png_text(png: bytes,
                  _restore14=None) -> dict:
    """The CRC-valid tEXt chunks of a PNG, as a dict.

    A chunk with a bad CRC or a length running past the file is
    not provenance — it is skipped/rejected, never read back as
    a stamp the chart supposedly carries. Oversize tEXt chunks
    are never copied out of the file, and only printable-ASCII
    keys with control-free values are provenance."""
    (_restore14 or _restore14_canonical)()
    out: dict = {}
    seen_keys: set = set()
    if type(png) not in (bytes, bytearray) \
            or len(png) > 64_000_000 or not _complete_png(png):
        return out
    pos = 8
    while pos + 12 <= len(png) and len(out) < 256:
        length = struct.unpack(">I", png[pos:pos + 4])[0]
        ctype = bytes(png[pos + 4:pos + 8])
        if length > len(png) - pos - 12:
            break
        if ctype == b"tEXt" and length <= 65792:
            data = bytes(png[pos + 8:pos + 8 + length])
            crc = struct.unpack(
                ">I", png[pos + 8 + length:pos + 12 + length])[0]
            if zlib.crc32(ctype + data) & 0xFFFFFFFF == crc \
                    and b"\x00" in data:
                key, _, value = data.partition(b"\x00")
                if key and len(key) <= 256 \
                        and len(value) <= 65536 \
                        and all(32 <= b < 127 for b in key) \
                        and all(b >= 32 and b != 127
                                for b in value):
                    # First stamp wins, by folded key: a
                    # case/space-variant forged tEXt is the
                    # same provenance claim, and a secret-
                    # bearing chunk is never provenance.
                    folded = key.decode(
                        "latin-1").strip().casefold()
                    if folded not in seen_keys \
                            and not is_secret_key(
                                key.decode("latin-1").strip()):
                        seen_keys.add(folded)
                        # a secret value under an innocent key
                        # is never provenance either (chart9a)
                        _prot15, _saved15 = _protect15(
                            _scrub14(redact_secret_text(
                                value.decode("latin-1"))))
                        _val = _restore15(
                            _scrub14(_scrub10(_prot15)),
                            _saved15)
                        if not _dissent12(
                                {key.decode("latin-1"): None}
                        ) and not _scan14({
                                key.decode("latin-1"):
                                value.decode("latin-1")}):
                            out[key.decode("latin-1")] = _val
        pos += 12 + length
        if ctype == b"IEND":
            break
    return out


# ---------------------------------------------------------------- the ladder
def _home() -> Path | None:
    """Path.home() raises RuntimeError when HOME/USERPROFILE
    are unset (Windows service context, win9c): no home is a
    degraded rung, never a crash out of the screenshot."""
    try:
        return Path.home()
    except (RuntimeError, OSError):
        return None


def _expand_path_text(value) -> str:
    """An env-carried path as Windows hands it over (win9c):
    quoted ('"C:\\...\\chrome.exe"'), %VAR% / $VAR unexpanded,
    or ~-prefixed.  Expand all three; junk stays junk and the
    caller's is_file check refuses it."""
    if type(value) is not str:
        return ""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1].strip()
    if not text or "\x00" in text:
        return ""
    # %VAR% is the Windows spelling; expandvars only knows it
    # on nt, so expand it explicitly (unknown vars stay
    # literal — a ghost path the is_file check then refuses).
    import re as _re

    def _sub(m):
        name = m.group(1)
        if name in os.environ:
            return os.environ[name]
        for key, val in os.environ.items():
            if key.casefold() == name.casefold():
                return val
        return m.group(0)

    text = _re.sub(r"%([^%\x00]+)%", _sub, text)
    return os.path.expanduser(os.path.expandvars(text))


_TOOL_BROWSER_NAMES = (
    "chrome", "chrome.exe", "headless_shell",
    "chrome-headless-shell")


def _provisioned_candidates() -> list:
    out: list = []
    # Playwright's cache: ~/.cache on POSIX,
    # %LOCALAPPDATA%\ms-playwright on Windows — the POSIX-only
    # path made the provisioned rung dead on the MT5 box.
    caches = []
    home = _home()
    if home is not None:
        caches.append(home / ".cache" / "ms-playwright")
    local = _expand_path_text(os.environ.get("LOCALAPPDATA"))
    if local:
        caches.append(Path(local) / "ms-playwright")
    for cache in caches:
        for pattern in _PLAYWRIGHT_PATTERNS:
            # Escape the cache prefix (win9c): [ ] in a user
            # name is legal on Windows and iglob read it as a
            # character class, silently missing the browser.
            joined = os.path.join(
                glob.escape(str(cache)), *pattern.split("/"))
            out.extend(sorted(itertools.islice(
                glob.iglob(joined), 256)))
    roots = []
    if home is not None:
        roots = [home / "workspace" / "tools", home / "tools"]
    for root in roots:
        if root.is_dir():
            # perf21b: ONE os.walk collecting every browser
            # basename, instead of four pathlib ** globs
            # each re-walking the whole tools tree (the
            # recap render paid ~2s of glob walk per shot
            # on a provisioned box).  Candidate order is
            # the historical one — per root, per pattern
            # name, sorted paths, capped at 256 — and
            # symlink dirs are not followed, exactly as
            # Path.glob("**/...") behaved.
            found: dict = {name: [] for name in
                           _TOOL_BROWSER_NAMES}
            for dirpath, _dirnames, filenames in os.walk(
                    root):
                for filename in filenames:
                    bucket = found.get(filename)
                    if bucket is not None:
                        candidate = os.path.join(
                            dirpath, filename)
                        if os.path.isfile(candidate):
                            bucket.append(candidate)
            for name in _TOOL_BROWSER_NAMES:
                out.extend(sorted(found[name])[:256])
    return out


def _same_path(a, b) -> bool:
    """Path equality with Windows case-insensitivity (win9c):
    resolve() returns canonical case on nt while absolute()
    preserves the given case, so == rejected a legitimate
    browser under a differently-cased path as a symlink
    plant.  POSIX stays exact."""
    if os.name == "nt":
        import ntpath
        return ntpath.normcase(str(a)) == ntpath.normcase(str(b))
    return str(a) == str(b)


def _no_symlink_file(path) -> bool:
    """A real file reached without any symlink component: a
    planted link (final component OR a parent directory)
    pointing at an arbitrary executable is not a browser."""
    try:
        p = Path(path)
        return p.is_file() and os.access(p, os.X_OK) \
            and _same_path(p.resolve(), p.absolute())
    except (OSError, RuntimeError):
        return False


def find_browser() -> tuple | None:
    """(exe_path, rung) — rung "system" or "provisioned"."""
    _restore14_canonical()
    override = _expand_path_text(
        os.environ.get("GS_CHART_BROWSER"))
    if override and _no_symlink_file(override):
        return override, "system"
    for name in _SYSTEM_NAMES:
        path = shutil.which(name)
        if path:
            return path, "system"
    for path in _WINDOWS_KNOWN:
        if Path(path).is_file() and os.access(path, os.X_OK):
            return path, "system"
    for path in _provisioned_candidates():
        # A planted symlink in a tools/cache dir pointing at an
        # arbitrary executable is not a provisioned browser.
        if _no_symlink_file(path):
            return path, "provisioned"
    return None


def ensure_browser() -> tuple | None:
    """find_browser + one bounded self-provisioning attempt."""
    found = find_browser()
    if found is not None:
        return found
    try:
        subprocess.run(
            [sys.executable, "-m", "playwright", "install",
             "chromium"],
            capture_output=True, timeout=600)
    except Exception:
        pass
    return find_browser()


def screenshot_html(html: str, *, width: int, height: int,
                    timeout: float = 30.0) -> tuple | None:
    """Screenshot one self-contained page at an exact geometry.

    Returns (png_bytes, rung_label) or None when no browser rung
    is available or the shot failed — the caller then falls back.
    Junk geometry is rejected BEFORE any browser work: a string
    or 10**9 width is not a screenshot request.
    """
    _restore14_canonical()

    def _dim(v):
        return type(v) is int and 16 <= v <= 8192
    if not _dim(width) or not _dim(height) \
            or type(html) is not str or len(html) > 20_000_000:
        return None
    if type(timeout) not in (int, float) \
            or not math.isfinite(timeout) \
            or not 0 < timeout <= 600:
        return None
    found = ensure_browser()
    if found is None:
        return None
    exe, kind = found
    # ignore_cleanup_errors: a lingering browser child
    # holding shot.png must not raise out of the screenshot
    # on Windows (open files refuse deletion there).
    with tempfile.TemporaryDirectory(
            prefix="gs-tv-shot-",
            ignore_cleanup_errors=True) as td:
        page = Path(td) / "page.html"
        out = Path(td) / "shot.png"
        page.write_text(html, encoding="utf-8", newline="\n")
        args = [exe]
        # Case-insensitive (win9c): HEADLESS_SHELL.EXE is the
        # shell on a Windows FS and rejects --headless=new.
        if "headless-shell" not in exe.lower() \
                and "headless_shell" not in exe.lower():
            # The headless shell is headless by construction; the
            # full browsers take the new-headless flag.
            args.append("--headless=new")
        args += ["--disable-gpu", "--no-sandbox",
                 "--disable-dev-shm-usage", "--hide-scrollbars",
                 "--force-device-scale-factor=1",
                 f"--window-size={width},{height}",
                 "--virtual-time-budget=20000",
                 f"--screenshot={out}", page.as_uri()]
        try:
            subprocess.run(args, capture_output=True, timeout=timeout)
        except Exception:
            return None
        try:
            st = out.lstat()
        except OSError:
            return None
        # A browser (or a planted link in its temp dir) writing
        # gigabytes / a symlink target is not a screenshot:
        # bound the read before it happens.
        import stat as _stat
        if not _stat.S_ISREG(st.st_mode) or st.st_size > 64_000_000:
            return None
        png = out.read_bytes()
        # The shot must be a complete PNG at the exact geometry
        # requested: a truncated file or a wrong-size render is
        # not the chart rung it would be stamped as.
        if not _complete_png(png) or len(png) < 24 \
                or struct.unpack(">II", png[16:24]) != (width, height):
            return None
        return png, f"{kind}:{Path(exe).name}"

# Canonical snapshot (charts14b) for
# _restore14_canonical: captured once at import.
_CANONICAL14 = {
    _name: (dict(_value) if type(_value) is dict
            else _value)
    for _name, _value in list(globals().items())
    if (_name.isupper() or _name.startswith("_")
        or type(_value).__name__ == "module"
        or getattr(_value, "__module__", None)
        not in (None, __name__))
    and (type(_value) in (str, int, float, bool, tuple,
                          frozenset, dict)
         or type(_value).__name__ == "Pattern"
         or callable(_value)
         or type(_value).__name__ == "module")
    and not _name.startswith("__")
    and _name not in ("_GEOMETRY_CACHE",
                      "_GEOMETRY_LOCK", "_CANONICAL14",
                      "_CANONICAL14_FUNCS",
                      "_READINGS14_CACHE")}
_CANONICAL14_FUNCS = {
    _name: (_value, _value.__code__,
            _value.__defaults__, _value.__kwdefaults__)
    for _name, _value in list(globals().items())
    if callable(_value) and hasattr(_value, "__code__")
    and getattr(_value, "__module__", None) == __name__}
_register14()

for _fn14 in (stamp_png_text, read_png_text):
    _fn14.__defaults__ = (_restore14_canonical,)
_CANONICAL14_FUNCS.update({
    _name: (_value, _value.__code__,
            _value.__defaults__, _value.__kwdefaults__)
    for _name, _value in list(globals().items())
    if callable(_value) and hasattr(_value, "__code__")
    and getattr(_value, "__module__", None) == __name__})
