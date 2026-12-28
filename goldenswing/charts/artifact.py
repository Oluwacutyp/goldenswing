"""Chart artifact record + review check (audit P3).

A chart is an analytical artifact, not a picture: every plotted
object carries the observation it came from, the record rides the
chart (PNG tEXt stamps + a JSON sidecar), and the review check
REJECTS a chart whose labels overlap, whose levels are stale,
whose annotations sit off-screen, or whose trade levels do not
match the signal it claims to show.

Source observation IDs, four kinds:

- ``bar:{tf}:{iso_ts}`` — one bar of one owned frame.  Verifiable:
  the review checks the bar is still inside that TF's OWNED frame.
- ``signal:{alert_id}:{as_of_iso}`` — the signal itself (its
  entry, stop, targets, entry zone, QM geometry when the pattern
  is the signal's own).  The signal is the chart's subject; it
  does not age out.
- ``event:{kind}:{epoch_ts}`` — one journaled execution event
  (``fill`` / ``sl`` / ``partial`` / ``exit``).  Journaled history;
  it does not age out.
- ``situation:{situation_id}`` — state derived from the whole
  situation (liquidity pools, HTF levels with no recorded swing
  bar, session levels, the expected path).  Weaker: the review
  cannot re-derive the level from one bar, so the record flags
  ``source_kind`` and the stale rule does not apply to it.

Boundaries (what is NOT an object):

- Decorative elements — killzone shading, premium/discount bands,
  grid, volume — make no analytical claim and carry no source.
- Continuous / computed overlays — EMA lines, VWAP, Bollinger,
  ATR bands, volume-profile POC/VAH/VAL, the RSI sub-panel — are
  aggregates over a frame, not discrete observations; they are not
  objects.  (A QM pattern's head/neckline/level IS discrete and
  IS an object; an entry zone band IS an object, at its mid price.)
- A marker the renderer skips (a swing or structure event outside
  the panel's view window, a formation timestamp with no bar in
  the entry frame) is not an object either — the collector mirrors
  the renderer's own view filter, so the record never claims an
  object the chart did not draw.

An object the collector cannot source is REFUSED — listed in
``record["refused"]`` with the reason — and the review REJECTS the
chart, because the renderer still drew that level: the chart
contains an unattested object.

The review replays the engine's own geometry: the panel ylims
are recomputed with the same functions and candidates the three
role renderers use (``_mt5_panel_ylim`` / the context and entry
ylim blocks, ``admit_level_bounds`` mult 1.6, 7% pad), and the
label stack is replayed through the engine's own
``decollide_label_ys`` (min gap 18px, top/bottom 4px insets).
Nothing about the check is a second opinion on the renderer's
taste — it is the renderer's own rules, checked against the
record.
"""
from __future__ import annotations

import collections as _collections15
import hashlib
import html as _html14
import io
import json
import math
import re
import re as _re14
import threading
import time
import unicodedata
import unicodedata as _ud14
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise

import numpy as np
import pandas as pd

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
from .screenshot import _complete_png, read_png_text, stamp_png_text
from .signal_model import (
    admit_level_bounds,
    chart_targets,
    decollide_label_ys,
    trade_label_specs,
)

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



#: Minimum de-collided label gap, px — the engine's own
#: ``decollide_label_ys`` min_gap (see ``_mt5_edge_labels``).
MIN_LABEL_GAP_PX = 18.0
#: Signal-match tolerance: one tick on XAUUSD.
SIGNAL_MISMATCH_TOL = 0.01
#: Golden mean-absolute pixel difference, 0-255 scale.
GOLDEN_MEAN_TOL = 1.0
#: Golden changed-pixel fraction (pixels with |diff| > 10): a
#: deliberate render change must move more than this share.
GOLDEN_CHANGED_FRAC_TOL = 0.001  # battery 2026-12-12: design drift 0.00079

_CONTEXT_VIEW_BARS = 120
_ENTRY_VIEW_BARS = 44
_TRADE_ANCHOR_BARS = 46

_GEOMETRY_CACHE: dict = {}
#: One cold build at a time (conc4c): building geometry drives
#: matplotlib pyplot's global figure state, which is not
#: thread-safe — a stampede corrupts figures, not just wastes CPU.
_GEOMETRY_LOCK = threading.Lock()


def _fmt(x: float) -> str:
    """Chart price format — identical to ``engine._fmt``."""
    v = _fin(x)
    if v is None:
        return "—"
    if v != 0 and abs(v) < 0.1:
        return f"{v:.6g}"  # sub-tick is not a zero level
    return f"{v:,.1f}"


def _fin(x):
    """Finite exact-numeric float, else None: an arbitrary
    ``__float__`` or a lying float subclass is not a price."""
    if type(x) not in (int, float, Decimal, Fraction) and not (
            isinstance(x, (np.integer, np.floating))
            and not isinstance(x, np.bool_)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _price(x):
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _direction(x):
    v = _fin(x)
    if v not in (1.0, -1.0):
        return 0
    if type(x) in (Decimal, Fraction) and x not in (1, -1):
        return 0
    if type(x).__name__ == "longdouble" and x not in (1, -1):
        return 0
    return int(v)


# Cyrillic/Greek lookalikes of Latin letters: a respelled label
# ("\u0415NTRY" with Cyrillic IE) is the same claim to every
# reader, so it canonicalizes to the same text — never a second,
# visually identical label the dedupe/matrix checks cannot see.
_CONFUSABLES = str.maketrans({
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u03bf": "o", "\u03b1": "a",
})

def _text(x, cap=512, *, scrub=True):
    """Bounded single-line canonical text: exact str only,
    sliced before cleaning, NFKC-normalized (fullwidth
    respellings are the same label), format/bidi/zero-width
    characters stripped."""
    if type(x) is not str:
        return ""
    clean = unicodedata.normalize(
        "NFKC", x[:cap]).translate(_CONFUSABLES)
    clean = "".join(
        c if unicodedata.category(c) not in
        ("Cc", "Cf", "Cs", "Zl", "Zp") and ord(c) != 127 else " "
        for c in clean)
    clean = clean.encode("utf-8", "replace").decode("utf-8")
    clean = redact_secret_text(clean[:cap])
    # label fields pass scrub=False: a claim label must reach
    # review and REJECT, not be silently cleaned by the writer
    # into a PASS over a chart that drew the claim (chart10a)
    if not scrub:
        return clean[:cap]
    # pass./pwd| dress redacts before the older scrubber
    # (which leaves the bare-pass secret) and honest
    # pass_rate/pwd_index numerics survive it (charts15b).
    _prot15, _saved15 = _protect15(_scrub14(clean))
    return _restore15(
        _scrub14(_scrub10(_prot15)), _saved15)[:cap]


def _exact_int(x):
    if type(x) is int or (isinstance(x, np.integer)
                          and not isinstance(x, np.bool_)):
        v = int(x)
        return v if abs(v) < 10 ** 15 else None
    return None


def _seq(x, cap):
    return list(x[:cap]) if type(x) in (list, tuple) else []


def _dict(x):
    return x if type(x) is dict else {}


def _numeric_dtype(series) -> bool:
    """Genuinely numeric column (bool/boolean/string/category/
    complex dtypes are not prices for to_numeric to coerce)."""
    try:
        return bool(pd.api.types.is_numeric_dtype(series.dtype)
                    and not pd.api.types.is_bool_dtype(series.dtype)
                    and not pd.api.types.is_complex_dtype(
                        series.dtype))
    except (TypeError, ValueError, AttributeError):
        return False


def _attained(frame, price) -> bool:
    """Price actually printed as a high or low in the frame."""
    price = _price(price)
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0 \
            or len(frame) > 2000000 or price is None:
        return False
    for col in ("high", "low"):
        if list(frame.columns).count(col) != 1 \
                or not _numeric_dtype(frame[col]):
            continue
        vals = pd.to_numeric(frame[col], errors="coerce") \
            .to_numpy(dtype=float)
        if np.any(np.isfinite(vals)
                  & (np.abs(vals - price)
                     <= max(1e-9, abs(price) * 1e-12))):
            return True
    return False


def _epoch(x):
    v = _fin(x)
    return v if v is not None and 0 <= v <= 4102444800 else None


_TIMEFRAMES = frozenset({
    "M1", "M2", "M3", "M5", "M10", "M15", "M30",
    "H1", "H2", "H3", "H4", "H6", "H8", "H12",
    "D1", "W1", "MN1"})
_ISO_CLOCK_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)?$")


def _parse_iso_clock(value):
    """A real ISO clock or None: "now"/"today"/free text
    parsed by pd.Timestamp minted fabricated provenance
    (chart8a)."""
    if type(value) is not str or not _ISO_CLOCK_RE.match(
            value.strip()):
        return None
    try:
        ts = pd.Timestamp(value.strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if pd.isna(ts) or not 1970 <= ts.year <= 2100:
        return None
    return ts


# ------------------------------------------------------- source IDs
def bar_obs_id(tf: str, ts) -> str:
    """``bar:{tf}:{iso_ts}`` for one bar of one owned frame."""
    tf = _text(tf, 32).upper()
    if tf not in _TIMEFRAMES:
        return ""
    if isinstance(ts, (pd.Timestamp, datetime)):
        try:
            ts = pd.Timestamp(ts)
        except (TypeError, ValueError, OverflowError):
            return ""
    elif type(ts) is str and ts:
        ts = _parse_iso_clock(ts[:64])
        if ts is None:
            return ""
    else:
        return ""  # a bare number is not a bar timestamp
    if pd.isna(ts) or not 1970 <= ts.year <= 2100:
        return ""  # an implausible clock sources no bar
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    if ts.timestamp() > time.time() + 2 * 86400:
        return ""  # a future bar sources nothing (chart9a)
    return f"bar:{tf}:{ts.isoformat()}"


def _safe_id_text(value, cap=256):
    """An id that is not itself a secret or a claim: a bare
    token value or TAKE-LIVE as an alert/situation id rode
    the record and PNG stamps whole (chart9a)."""
    text = _text(value, cap)
    if not text or "[redacted]" in text:
        return ""
    folded = "".join(ch for ch in text.upper().translate(
        str.maketrans({"0": "O", "1": "I", "3": "E", "4": "A",
                       "5": "S", "7": "T"})) if ch.isalnum())
    if any(w in folded for w in (
            "TAKE", "LIVE", "SIGNAL", "PASS", "TOKEN",
            "SECRET", "PASSWORD")):
        return ""
    # a bare high-entropy value is a credential shape, not
    # an id the runner mints (ids carry separators/words)
    if len(text) >= 16 and text.isalnum() and any(
            ch.isdigit() for ch in text) and any(
            ch.isalpha() for ch in text):
        return ""
    return text


def signal_obs_id(alert_id: str, as_of: str) -> str:
    """``signal:{alert_id}:{as_of_iso}`` — the signal itself."""
    if not _safe_id_text(alert_id) \
            or _parse_iso_clock(as_of) is None:
        return ""
    _as_of = _parse_iso_clock(as_of)
    if _as_of.tzinfo is None:
        _as_of = _as_of.tz_localize("UTC")
    if _as_of.timestamp() > time.time() + 2 * 86400:
        return ""
    # Live alert ids embed a timestamp (colons) — sanitize the
    # separator instead of voiding the source id, which made
    # review reject every live chart (battery19).
    safe = _safe_id_text(alert_id).replace(":", "_")
    return f"signal:{safe}:{_text(as_of, 64)}"


def event_obs_id(kind: str, ts_epoch: float) -> str:
    """``event:{kind}:{epoch_ts}`` for one journaled event."""
    ts = _epoch(ts_epoch)
    if type(kind) is not str or kind not in (
            "fill", "sl", "partial", "exit") or ts is None \
            or ts > time.time() + 2 * 86400:
        return ""  # a future fill/exit never happened
    return f"event:{kind}:{ts:.3f}"


def situation_obs_id(situation_id: str) -> str:
    """``situation:{situation_id}`` — state-derived, weaker."""
    safe = _safe_id_text(situation_id).replace(":", "_")
    return f"situation:{safe}" if safe else ""


def _parse_bar_obs(obs_id: str):
    """(tf, Timestamp) from a ``bar:`` observation id, else None."""
    if type(obs_id) is not str or len(obs_id) > 512 \
            or not obs_id.startswith("bar:"):
        return None
    rest = obs_id[4:]
    tf, _, iso = rest.partition(":")
    if tf not in _TIMEFRAMES or not iso:
        return None
    ts = _parse_iso_clock(iso)
    return (tf, ts) if ts is not None else None


def _ts_within_ms(ts_iso, epoch) -> bool:
    """Event ids carry epoch to ms; object ts carries full
    microseconds — same event iff within the rounding window."""
    if type(ts_iso) is not str or len(ts_iso) > 64:
        return False
    ts = _parse_iso_clock(ts_iso)
    if ts is None:
        return False
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return abs(ts.timestamp() - epoch) <= 0.001


def _iso_from_epoch(ts_epoch: float) -> str:
    ts = _epoch(ts_epoch)
    if ts is None:
        return ""
    try:
        return datetime.fromtimestamp(
            ts, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _containing_bar_ts(frame, epoch):
    """ISO ts of the bar containing ``epoch``, else None: a
    marker between bars is sourced to the bar the renderer
    positions it on, never to a bar that does not exist."""
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0 \
            or _epoch(epoch) is None:
        return None
    from .engine import _ts_to_pos

    pos = _ts_to_pos(frame.index, epoch)
    if pos is None:
        return None
    ts = frame.index[pos]
    return ts.isoformat() if isinstance(ts, pd.Timestamp) \
        else _text(str(ts), 64) or None


# ------------------------------------------------------- the object
@dataclass(frozen=True)
class ChartObject:
    """One plotted object and the observation it came from."""

    kind: str            # trade-level | zone-band | pool | htf-level
                         # swing-marker | structure-event | session-level
                         # session-range | expected-path | fib-level
                         # ote-band | qm-head | qm-neckline | qm-level
                         # entry-zone | marker
    role: str            # entry | fill | stop | broker-stop |
                         # broker-stop-now | target-N | partial | exit |
                         # support | resistance | htf | swing | ...
    panel: str           # trade | context | entry
    tf: str              # the timeframe the object is read on
    ts: str              # ISO time of the source observation ("" if none)
    price: float | None  # price the object sits at (None: time-anchored)
    label: str           # the label text the chart draws for it
    source_obs_id: str
    source_kind: str     # bar | signal | event | situation
    edge_label: bool = True  # joins the right-edge decollide stack

    def __post_init__(self):
        # A directly-constructed object is sanitized exactly
        # like a collected one: no inf price, no multi-line or
        # unbounded label, no truthy-string edge flag can ride
        # into the record (and its JSON sidecar).
        _raw_source_kind = self.source_kind
        for name, cap in (("kind", 64), ("role", 64),
                          ("panel", 32), ("tf", 32), ("ts", 64),
                          ("label", 512),
                          ("source_obs_id", 512),
                          ("source_kind", 32)):
            object.__setattr__(
                self, name,
                _text(getattr(self, name), cap,
                      scrub=name != "label"))
        # source_kind is an enum, not free text: "signal" is a
        # collector source, not a claim (chart10a)
        object.__setattr__(
            self, "source_kind",
            _raw_source_kind if _raw_source_kind in (
                "bar", "signal", "event", "situation") else "")
        object.__setattr__(self, "price", _price(self.price))
        object.__setattr__(self, "edge_label",
                           self.edge_label is True)

    def as_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------- geometry
def panel_geometry(*, sub: bool = False) -> dict:
    """The role canvas geometry, measured from the engine's own
    scaffold — never guessed.  The plain scaffold's main axis and
    the sub-pane scaffold's main axis differ; the record names
    which one its panel used.  Cached: the geometry is constant
    for a scaffold variant."""
    if not isinstance(sub, bool):
        raise TypeError(f"sub must be bool, got {type(sub).__name__}")
    key = "sub" if sub else "plain"
    if key in _GEOMETRY_CACHE:
        return dict(_GEOMETRY_CACHE[key])
    with _GEOMETRY_LOCK:
        if key in _GEOMETRY_CACHE:
            return dict(_GEOMETRY_CACHE[key])
        from .engine import _role_scaffold, _role_scaffold_sub

        if sub:
            fig, ax, _axsub, _axv, _theme = _role_scaffold_sub(
                "geometry probe", "")
        else:
            fig, ax, _axv, _theme = _role_scaffold(
                "geometry probe", "")
        try:
            fig.canvas.draw()
            bbox = ax.bbox
            out = {"width_px": float(bbox.width),
                   "height_px": float(bbox.height),
                   "fig_width_px": float(fig.bbox.width),
                   "fig_height_px": float(fig.bbox.height)}
        finally:
            from ._mpl import plt as _mpl_plt

            _mpl_plt().close(fig)
        _GEOMETRY_CACHE[key] = out
        return dict(out)


def _sound_bounds(view):
    """(lo, hi) from bars that could have traded, else None:
    duplicate columns, string prices, all-NaN/inf frames and
    impossible bars have no axis to fabricate."""
    cols = list(getattr(view, "columns", []))
    if any(cols.count(c) != 1
           for c in ("open", "high", "low", "close")):
        return None
    arrs = []
    for col in ("open", "high", "low", "close"):
        series = view[col]
        if not _numeric_dtype(series):
            return None
        v = pd.to_numeric(series, errors="coerce") \
            .to_numpy(dtype=float)
        arrs.append(np.where(
            np.isfinite(v) & (v > 0) & (v < 1e15), v, np.nan))
    o, h, l, c = arrs
    sound = (np.isfinite(o) & np.isfinite(h) & np.isfinite(l)
             & np.isfinite(c) & (h >= np.maximum(o, c))
             & (l <= np.minimum(o, c)))
    if not sound.any():
        return None
    return float(l[sound].min()), float(h[sound].max())


def _lc_cand(lc, shown):
    cand = [v for v in (_price(getattr(lc, "entry_ref", None)),
                        _price(getattr(lc, "structural_stop", None)))
            if v is not None]
    cand += [t for _r, t in shown]
    return cand


def _shown(lc):
    return chart_targets(getattr(lc, "targets", None),
                         entry=_price(getattr(lc, "entry_ref", None)),
                         direction=_direction(
                             getattr(lc, "direction", None)))


def _trade_view(frame, lc) -> pd.DataFrame:
    """The trade panel's view: anchored at the fill bar (or the
    last bar when unfilled), 46 bars back — the renderer's own
    window (``_render_role_trade``), positioned by its own
    ``_ts_to_pos``."""
    from .engine import _ts_to_pos

    anchor = None
    if lc is not None:
        anchor = _ts_to_pos(frame.index,
                            getattr(lc, "fill_ts", None))
    if anchor is None:
        anchor = len(frame) - 1
    start = max(0, anchor - _TRADE_ANCHOR_BARS)
    return frame.iloc[start:]


def _panel_ylim_trade(frame, lc) -> tuple[float, float]:
    """Trade ylim, mirroring ``_render_role_trade`` exactly."""
    view = _trade_view(frame, lc)
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    for v in (getattr(lc, "fill_price", None),
              getattr(lc, "initial_broker_stop", None),
              getattr(lc, "current_broker_stop", None),
              getattr(lc, "exit_price", None)):
        pv = _price(v)
        if pv is not None:
            cand.append(pv)
    partials = getattr(lc, "partials", None)
    if type(partials) in (list, tuple):
        cand += [v for v in (_price(getattr(x, "price", None))
                             for x in partials[:1000])
                 if v is not None]
    zone = getattr(lc, "entry_zone", None)
    if type(zone) in (list, tuple):
        cand += [v for v in (_price(x) for x in zone[:2])
                 if v is not None]
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_context(frame, lc, ctx, workspace=None
                        ) -> tuple[float, float]:
    """Context ylim, mirroring ``_render_role_context`` exactly."""
    view = frame.iloc[-_CONTEXT_VIEW_BARS:]
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    if ctx is not None:
        for attr in ("pools", "htf_levels"):
            items = getattr(ctx, attr, None)
            if type(items) in (list, tuple):
                for item in items[:200]:
                    try:
                        pv = _price(item[0])
                    except (TypeError, IndexError, KeyError):
                        pv = None
                    if pv is not None:
                        cand.append(pv)
        zones = getattr(ctx, "zones", None)
        if type(zones) in (list, tuple):
            for z in zones[:200]:
                cand += [v for v in
                         (_price(getattr(z, "top", None)),
                          _price(getattr(z, "bottom", None)))
                         if v is not None]
    if type(workspace) is dict:
        raw = workspace.get("session_levels")
        for lvl in raw[:64] if type(raw) in (list, tuple) else ():
            if type(lvl) is dict:
                cand += [v for v in (_price(lvl.get("high")),
                                     _price(lvl.get("low")))
                         if v is not None]
        sr = workspace.get("session_range")
        band = sr.get("prior") if type(sr) is dict else None
        if type(band) is dict:
            cand += [v for v in (_price(band.get("top")),
                                 _price(band.get("bottom")))
                     if v is not None]
        path = workspace.get("expected_path")
        if type(path) is dict:
            pv = _price(path.get("target_price"))
            if pv is not None:
                cand.append(pv)
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


def _panel_ylim_entry(frame, lc, es) -> tuple[float, float]:
    """Entry ylim, mirroring ``_render_role_entry`` exactly."""
    view = frame.iloc[-_ENTRY_VIEW_BARS:]
    bounds = _sound_bounds(view)
    if bounds is None:
        return (0.0, 1.0)
    shown, _total = _shown(lc)
    cand = _lc_cand(lc, shown)
    fill = _price(getattr(lc, "fill_price", None))
    if fill is not None:
        cand.append(fill)
    zone = getattr(es, "entry_zone", None) if es is not None else None
    if type(zone) in (list, tuple):
        cand += [v for v in (_price(x) for x in zone[:2])
                 if v is not None]
    lo_v, hi_v = admit_level_bounds(bounds[0], bounds[1], cand,
                                    mult=1.6)
    pad = 0.07 * max(hi_v - lo_v, 1e-9)
    return lo_v - pad, hi_v + pad


# ------------------------------------------------------- collection
def _nearby_by_level(studies) -> dict:
    """(level, tf) -> nearby zone dict, from the ``st`` dict."""
    out = {}
    raw = studies.get("nearby") if type(studies) is dict else None
    for z in raw[:500] if type(raw) in (list, tuple) else ():
        if type(z) is not dict:
            continue
        lvl = _price(z.get("level"))
        if lvl is not None:
            # first read wins: a conflicting duplicate zone
            # silently replaced tier/side (chart8a)
            out.setdefault(
                (lvl, _text(z.get("tf", ""), 32).upper()), z)
    return out


def _clock_tf(value, default):
    """A known timeframe or the default: free-text clocks
    (TAKE/LIVE) stamped objects/panels with a forged panel
    identity (chart9a)."""
    tf = _text(value, 32).upper()
    return tf if tf in _TIMEFRAMES else default


def _frames_map(frames):
    """Owned-frame map keyed by canonical TF, FIRST key wins:
    {"H1": real, "\uff28\uff11": forged} normalized both to
    "H1" and the forged frame silently replaced the real one
    every attestation then read."""
    out = {}
    if type(frames) is not dict:
        return out
    for k, v in list(frames.items())[:64]:
        if type(k) is not str or not isinstance(v, pd.DataFrame):
            continue
        key = _text(k, 32)
        if key and key not in out:
            out[key] = v
    return out


def collect_chart_objects(*, lifecycle, context=None,
                          entry_study=None, studies=None,
                          frames, alert_id: str, as_of: str,
                          situation_id: str = "",
                          clocks=None, style: str = "roles",
                          workspace=None, zone=None,
                          qm_pattern=None,
                          _restore14=None):
    """Collect the chart's objects with their sources.

    ``lifecycle`` / ``context`` / ``entry_study`` are the canonical
    studies the renderer draws from; ``studies`` is the ``st`` dict
    from ``_studies_for_chart`` (nearby zones + Fib); ``frames`` is
    the owned-frame map; ``clocks`` the resolved ChartClocks (None
    falls back to the legacy derivation: A/C on the entry clock,
    B on H1).  ``style`` is ``"roles"`` (the trio) or
    ``"blueprint"`` (the legacy full-study render, which draws the
    trade levels and the nearby zones on EVERY panel, the Fib on
    whichever panel IS H1, the zone band on the context panel and
    the QM geometry on the entry panel).  ``zone`` is the verdict's
    zone dict (blueprint only); ``qm_pattern`` the confirmed QM
    geometry (blueprint only — the trio reads it from the entry
    study).

    Returns ``(objects, refused)``.  A refused entry names the
    object the chart draws but the record cannot source:
    ``{"kind", "role", "price", "reason"}``.
    """
    (_restore14 or _restore14_canonical)()
    objects: list[ChartObject] = []
    refused: list[dict] = []
    lc = lifecycle
    if lc is not None and (
            _dissent12(lc, ("direction", "entry_ref",
                            "structural_stop", "targets",
                            "entry_zone", "state", "ticket",
                            "volume", "fill_price", "fill_ts",
                            "initial_broker_stop",
                            "current_broker_stop",
                            "stop_events", "partials",
                            "exit_price", "exit_ts",
                            "exit_reason", "broker_stop"),
                       budget=4096)
            or _dissent12(getattr(lc, "exit_reason", ""))
            or _scan14({
                k: v for k, v in (
                    lc.__dict__ if isinstance(
                        getattr(lc, "__dict__", None),
                        dict) else {}).items()
                if k not in (
                    "direction", "entry_ref",
                    "structural_stop", "targets",
                    "entry_zone", "state", "ticket",
                    "volume", "fill_price", "fill_ts",
                    "initial_broker_stop",
                    "current_broker_stop", "stop_events",
                    "partials", "exit_price", "exit_ts",
                    "broker_stop")})):
        refused.append({
            "kind": "record", "role": "dissent", "price": None,
            "reason": "phrase or twin dissent beside the "
                      "lifecycle claim"})
        from .engine import _clean_lc as _clean12
        lc = _clean12(lc)
    _restore14_canonical()
    if lc is not None and (
            _price(getattr(lc, "exit_price", None))
            is not None
            or _epoch(getattr(lc, "exit_ts", None))
            is not None
            or _squash14(getattr(lc, "state", ""))
            in ("closed", "exited")) and (
            _price(getattr(lc, "fill_price", None)) is None
            and _epoch(getattr(lc, "fill_ts", None))
            is None):
        # Exit-without-fill (charts14b): an EXIT level
        # beside a planned entry mints a taken trade;
        # the honest record is NOT TAKEN.
        refused.append({
            "kind": "record", "role": "dissent",
            "price": None,
            "reason": "exit without fill — NOT TAKEN"})
        from .engine import _clean_lc as _clean14
        lc = _clean14(lc)
        lc.exit_price = None
        lc.exit_ts = None
        if getattr(lc, "state", "") == "closed":
            lc.state = "planned"
        _restore14_canonical()
    as_of = _text(as_of, 64)
    style = style if style in ("roles", "blueprint") else "roles"
    sig_id = signal_obs_id(alert_id, as_of)
    sit_id = situation_obs_id(situation_id)
    if clocks is not None:
        mgmt_tf = _clock_tf(getattr(clocks, "management_tf", ""),
                            "H1")
        ctx_tf = _clock_tf(getattr(clocks, "context_tf", ""), "H1")
        entry_tf = _clock_tf(getattr(clocks, "entry_tf", ""),
                             "M15")
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    frames = _frames_map(frames)
    studies = studies if type(studies) is dict else {}

    def refuse(kind, role, price, reason):
        if len(refused) >= 1000:
            return
        refused.append({"kind": _text(kind, 64),
                        "role": _text(role, 64),
                        "price": _price(price),
                        "reason": _text(reason, 512)})

    # -------------------------------------------- role A: the trade
    # Blueprint collects the trade levels itself below, on EVERY
    # panel including "trade" — running role A too duplicates
    # entry/stop/targets on the trade panel and review rejects
    # the chart as singleton-duplicated (battery19).
    if lc is not None and style != "blueprint":
        # The trade objects are built from the renderer's own
        # label specs, so the record can never disagree with the
        # render about what is labeled; the source is attached by
        # the label's own role.
        for spec in trade_label_specs(lc, fmt=_fmt):
            text = _text(spec.get("text"), 256)
            value = _price(spec.get("value"))
            if value is None:
                continue
            if text.startswith(" FILL"):
                if _epoch(getattr(lc, "fill_ts", None)) is not None:
                    src, kind = event_obs_id("fill", lc.fill_ts), \
                        "event"
                    ts = _iso_from_epoch(lc.fill_ts)
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="fill", panel="trade",
                    tf=mgmt_tf, ts=ts, price=value, label=text,
                    source_obs_id=src, source_kind=kind))
            elif text.startswith(" ENTRY"):
                objects.append(ChartObject(
                    kind="trade-level", role="entry", panel="trade",
                    tf=mgmt_tf, ts=as_of, price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" BROKER SL") \
                    and "(now)" in text:
                evs = getattr(lc, "stop_events", None)
                latest = evs[-1] if type(evs) in (list, tuple) \
                    and evs else None
                if latest is not None:
                    src = event_obs_id(
                        "sl", getattr(latest, "ts", None))
                    ts = _iso_from_epoch(getattr(latest, "ts", None))
                    kind = "event"
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="broker-stop-now",
                    panel="trade", tf=mgmt_tf, ts=ts, price=value,
                    label=text, source_obs_id=src,
                    source_kind=kind))
            elif text.startswith(" BROKER SL"):
                objects.append(ChartObject(
                    kind="trade-level", role="broker-stop",
                    panel="trade", tf=mgmt_tf, ts=as_of,
                    price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" STOP"):
                objects.append(ChartObject(
                    kind="trade-level", role="stop", panel="trade",
                    tf=mgmt_tf, ts=as_of, price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" T"):
                rank = text.split()[0][1:]
                objects.append(ChartObject(
                    kind="trade-level", role=f"target-{rank}",
                    panel="trade", tf=mgmt_tf, ts=as_of,
                    price=value, label=text,
                    source_obs_id=sig_id, source_kind="signal"))
            elif text.startswith(" PARTIAL"):
                raw_p = getattr(lc, "partials", None)
                match = next(
                    (p for p in raw_p[:1000]
                     if _price(getattr(p, "price", None)) is not None
                     and abs(_price(p.price) - value) < 1e-9),
                    None) if type(raw_p) in (list, tuple) else None
                if match is not None and _epoch(
                        getattr(match, "ts", None)) is not None:
                    src = event_obs_id("partial", match.ts)
                    ts = _iso_from_epoch(match.ts)
                    kind = "event"
                else:
                    # Only the leg book survives (adopted
                    # positions): the partial is attributed to the
                    # signal's order book, and the record says so
                    # by the source kind.
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="partial",
                    panel="trade", tf=mgmt_tf, ts=ts, price=value,
                    label=text, source_obs_id=src,
                    source_kind=kind))
            elif text.startswith(" EXIT"):
                if _epoch(getattr(lc, "exit_ts", None)) is not None:
                    src = event_obs_id("exit", lc.exit_ts)
                    ts = _iso_from_epoch(lc.exit_ts)
                    kind = "event"
                else:
                    src, kind, ts = sig_id, "signal", as_of
                objects.append(ChartObject(
                    kind="trade-level", role="exit", panel="trade",
                    tf=mgmt_tf, ts=ts, price=value, label=text,
                    source_obs_id=src, source_kind=kind))
        _ez = getattr(lc, "entry_zone", None)
        if type(_ez) in (list, tuple) and len(_ez) >= 2:
            _a, _b = _price(_ez[0]), _price(_ez[1])
            zlo, zhi = (_a, _b) \
                if _a is not None and _b is not None and _a < _b \
                else (None, None)
            if zlo is not None:
                objects.append(ChartObject(
                kind="entry-zone", role="entry-zone", panel="trade",
                tf=mgmt_tf, ts=as_of, price=0.5 * (zlo + zhi),
                label=f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                source_obs_id=sig_id, source_kind="signal",
                edge_label=False))

    # ------------------------------------------ role B: the context
    ctx = context
    nearby = _nearby_by_level(studies)
    if style == "blueprint":
        # The blueprint draws the trade levels and the nearby zones
        # on EVERY panel, the Fib on whichever panel IS H1, the
        # zone band on the context panel and the QM geometry on the
        # entry panel — the same level plotted three times, once
        # per panel, each checked against its own panel's ylim.
        panel_tfs = [mgmt_tf, ctx_tf, entry_tf]
        panel_roles = ["trade", "context", "entry"]
        if lc is not None:
            _entry = _price(getattr(lc, "entry_ref", None))
            _stop = _price(getattr(lc, "structural_stop", None))
            _dir = _direction(getattr(lc, "direction", None))
            risk = abs(_entry - _stop) \
                if _entry is not None and _stop is not None \
                and _dir in (1, -1) \
                and (_stop - _entry) * _dir < 0 else 0.0
            if _entry is not None and _stop is not None \
                    and _dir in (1, -1) \
                    and (_stop - _entry) * _dir >= 0:
                refuse("trade-level", "stop", _stop,
                       "stop is not on the loss side of entry — "
                       "the drawn stop geometry is fabricated")
            _broker_raw = _price(
                getattr(lc, "initial_broker_stop", None))
            if _entry is not None and _broker_raw is not None \
                    and _dir in (1, -1) \
                    and (_broker_raw - _entry) * _dir >= 0:
                refuse("trade-level", "broker-stop", _broker_raw,
                       "broker stop is not on the loss side of "
                       "entry")
            shown, _total = chart_targets(
                getattr(lc, "targets", None), entry=_entry,
                direction=_dir)
            _broker = _price(getattr(lc, "initial_broker_stop", None))
            _fill = _price(getattr(lc, "fill_price", None))
            for panel, tf in zip(panel_roles, panel_tfs):
                if _entry is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="entry", panel=panel,
                        tf=tf, ts=as_of, price=_entry,
                        label=f" ENTRY {_fmt(_entry)}",
                        source_obs_id=sig_id, source_kind="signal"))
                if _stop is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="stop", panel=panel,
                        tf=tf, ts=as_of, price=_stop,
                        label=f" STOP {_fmt(_stop)} (structural)",
                        source_obs_id=sig_id, source_kind="signal"))
                if _broker is not None:
                    objects.append(ChartObject(
                        kind="trade-level", role="broker-stop",
                        panel=panel, tf=tf, ts=as_of, price=_broker,
                        label=f" BROKER SL {_fmt(_broker)}",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                for rank, t in shown:
                    label = f" T{rank} {_fmt(t)}"
                    if rank == _total and _total > 3:
                        label += " (ladder top)"
                    objects.append(ChartObject(
                        kind="trade-level", role=f"target-{rank}",
                        panel=panel, tf=tf, ts=as_of,
                        price=t, label=label,
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if risk > 0 and _dir in (1, -1) \
                        and _price(_entry + _dir * 2.0 * risk):
                    objects.append(ChartObject(
                        kind="trade-level", role="2r", panel=panel,
                        tf=tf, ts=as_of,
                        price=_entry + _dir * 2.0 * risk,
                        label=" 2R ",
                        source_obs_id=sig_id,
                        source_kind="signal"))
                if _fill is not None:
                    if _epoch(getattr(lc, "fill_ts", None)) is not None:
                        src = event_obs_id("fill", lc.fill_ts)
                        ts = _iso_from_epoch(lc.fill_ts)
                        kind = "event"
                    else:
                        src, kind, ts = sig_id, "signal", as_of
                    objects.append(ChartObject(
                        kind="trade-level", role="fill", panel=panel,
                        tf=tf, ts=ts, price=_fill,
                        label=f" FILL {_fmt(_fill)}",
                        source_obs_id=src, source_kind=kind))
        if type(zone) is dict:
            _zt, _zb = _price(zone.get("top")), _price(zone.get("bottom"))
            if _zt is not None and _zb is not None and _zt > _zb:
                ztop, zbot = _zt, _zb
                objects.append(ChartObject(
                    kind="zone-band", role="zone", panel="context",
                    tf=ctx_tf, ts=as_of,
                    price=0.5 * (ztop + zbot),
                    label=f" {ctx_tf} ZONE "
                          f"{_text(zone.get('kind', ''), 64)} "
                          f"{_fmt(zbot)}–{_fmt(ztop)}",
                    source_obs_id=sig_id, source_kind="signal",
                    edge_label=False))
        _raw_nearby = studies.get("nearby")
        for z in _raw_nearby[:500] if type(
                _raw_nearby) in (list, tuple) else ():
            if type(z) is not dict:
                continue
            side = _text(z.get("side", ""), 32)
            price = _price(z.get("level"))
            if side not in ("support", "resistance"):
                # An unknown side was relabeled "resistance" —
                # a fabricated read of which side the level is.
                refuse("zone-level", side or "unknown", price,
                       "nearby zone side is not support/resistance")
                continue
            role = side
            if price is None:
                refuse("zone-level", role, None,
                       "nearby zone level is not a usable price")
                continue
            swing_ts = _text(z.get("swing_ts", ""), 64)
            tf = _text(z.get("tf", ""), 32).upper() or ctx_tf
            _src_frame = frames.get(tf)
            _bar_ok = bool(swing_ts and bar_obs_id(tf, swing_ts))
            if _bar_ok and _src_frame is not None:
                try:
                    _bar_ok = pd.Timestamp(swing_ts) \
                        in _src_frame.index
                except (TypeError, ValueError, OverflowError):
                    _bar_ok = False
            if not _bar_ok:
                refuse("zone-level", role, price,
                       "nearby zone swing_ts names no real bar — "
                       "the source bar cannot be named (drawn on "
                       "all three panels)")
                continue
            _tier = _text(z.get("tier", ""), 32).upper()
            _tier = _tier if _tier in ("MAJOR", "MINOR") else ""
            label = (f" {tf + ' ' if tf else ''}"
                     f"{_tier} {price:.1f} ")
            for panel, ptf in zip(panel_roles, panel_tfs):
                objects.append(ChartObject(
                    kind="zone-level", role=role, panel=panel,
                    tf=ptf, ts=swing_ts, price=price, label=label,
                    source_obs_id=bar_obs_id(tf, swing_ts),
                    source_kind="bar"))
        _raw_fib = studies.get("fib_levels")
        fib_levels = []
        for _item in _raw_fib[:200] if type(
                _raw_fib) in (list, tuple) else ():
            if type(_item) not in (list, tuple) \
                    or len(_item) < 2:
                continue
            _frac, _fp = _fin(_item[0]), _price(_item[1])
            if _frac is not None and 0 <= _frac <= 2 \
                    and _fp is not None:
                fib_levels.append((_frac, _fp))
        _raw_ote = studies.get("ote_band")
        ote = None
        if type(_raw_ote) in (list, tuple) and len(_raw_ote) >= 2:
            _oa, _ob = _price(_raw_ote[0]), _price(_raw_ote[1])
            if _oa is not None and _ob is not None and _oa < _ob:
                ote = (_oa, _ob)
        fib_range = studies.get("fib_range")
        # The Fib rides whichever panel IS H1 (the frame it was
        # computed on) — every H1 panel, and none when no panel
        # is H1.  Never drawn on a wrong frame.
        h1_panels = [(role, tf)
                     for role, tf in zip(panel_roles, panel_tfs)
                     if tf == "H1"]
        if (fib_levels or ote is not None) and h1_panels:
            anchor = _fib_anchor_bar(frames.get("H1"), fib_range)
            if anchor is None:
                for _frac, price in fib_levels:
                    refuse("fib-level", "fib", price,
                           "fib range has no attaining bar in the "
                           "H1 frame — the source bar cannot be "
                           "named")
                if ote is not None:
                    refuse("ote-band", "ote",
                           0.5 * (ote[0] + ote[1]),
                           "fib range has no attaining bar in the "
                           "H1 frame — the source bar cannot be "
                           "named")
            else:
                tf, ts = anchor
                for role, _tf in h1_panels:
                    for frac, price in fib_levels:
                        objects.append(ChartObject(
                            kind="fib-level", role="fib", panel=role,
                            tf=tf, ts=ts, price=price,
                            label=f" {frac:.3f} ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
                    if ote is not None:
                        objects.append(ChartObject(
                            kind="ote-band", role="ote", panel=role,
                            tf=tf, ts=ts,
                            price=ote[1],
                            label=" OTE ",
                            source_obs_id=bar_obs_id(tf, ts),
                            source_kind="bar"))
        if type(qm_pattern) is dict:
            entry_frame = frames.get(entry_tf)
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = _price(qm_pattern.get(key))
                if price is None:
                    continue
                touch_ts = _epoch(qm_pattern.get("touch_ts"))
                _bar_ts = _containing_bar_ts(
                    frames.get(entry_tf), touch_ts)
                if _bar_ts is not None:
                    ts = _bar_ts
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=price,
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
            touch_ts = _epoch(qm_pattern.get("touch_ts"))
            if touch_ts is not None and entry_frame is not None \
                    and hasattr(entry_frame, "iloc") \
                    and len(entry_frame):
                view = entry_frame.iloc[-60:]
                try:
                    pos = view.index.get_loc(
                        pd.Timestamp(touch_ts, unit="s", tz="UTC"))
                except Exception:
                    pos = None
                if isinstance(pos, (int, np.integer)):
                    ts = _iso_from_epoch(touch_ts)
                    objects.append(ChartObject(
                        kind="marker", role="qm-touch",
                        panel="entry", tf=entry_tf, ts=ts,
                        price=None, label=" QM TOUCH ",
                        source_obs_id=bar_obs_id(entry_tf, ts),
                        source_kind="bar", edge_label=False))
    if ctx is not None:
        ctx_frame = frames.get(ctx_tf)
        _zones = getattr(ctx, "zones", None)
        for z in _zones[:200] if type(_zones) in (list, tuple) else ():
            _zt, _zb = _price(getattr(z, "top", None)), _price(getattr(z, "bottom", None))
            if _zt is None or _zb is None or _zt <= _zb:
                continue
            mid = 0.5 * (_zt + _zb)
            _cb = getattr(z, "created_bar", None)
            if ctx_frame is None or not hasattr(ctx_frame, "__len__") \
                    or len(ctx_frame) == 0 \
                    or isinstance(_cb, bool) \
                    or not isinstance(_cb, int) \
                    or not (0 <= _cb < len(ctx_frame)):
                refuse("zone-band", _text(getattr(z, "kind", ""), 32).lower(), mid,
                       "zone created_bar is outside the context "
                       "frame — the source bar cannot be named")
                continue
            ts = _text(str(ctx_frame.index[_cb]), 64)
            objects.append(ChartObject(
                kind="zone-band",
                role=_text(getattr(z, "kind", ""), 32).lower(),
                panel="context", tf=ctx_tf, ts=ts, price=mid,
                label=f" {_text(getattr(z, 'kind', ''), 32)} · {ctx_tf} · "
                      f"{getattr(z, 'age_bars', 0) if isinstance(getattr(z, 'age_bars', 0), int) and not isinstance(getattr(z, 'age_bars', 0), bool) and 0 <= getattr(z, 'age_bars', 0) < 10 ** 6 else 0}b ",
                source_obs_id=bar_obs_id(ctx_tf, ts),
                source_kind="bar"))
        _pools = getattr(ctx, "pools", None)
        for _pool in _pools[:200] if type(_pools) in (list, tuple) else ():
            try:
                price, side, strength = _pool
            except (TypeError, ValueError):
                continue
            price = _price(price)
            if side not in ("above", "below") \
                    or isinstance(strength, bool) \
                    or not isinstance(strength, int) \
                    or not 0 <= strength < 10 ** 6:
                if price is not None:
                    refuse("pool", _text(side, 32) or "unknown",
                           price,
                           "pool side/strength is not a measured "
                           "pool read")
                continue
            if price is None:
                continue
            if not sit_id:
                refuse("pool",
                       "bsl" if side == "above" else "ssl",
                       price,
                       "no situation_id — a pool is state-derived "
                       "and cannot be sourced")
                continue
            objects.append(ChartObject(
                kind="pool",
                role="bsl" if side == "above" else "ssl",
                panel="context", tf=ctx_tf, ts=as_of,
                price=price,
                label=f" {'BSL' if side == 'above' else 'SSL'} "
                      f"{_fmt(price)} x{strength}",
                source_obs_id=sit_id, source_kind="situation"))
        _htf = getattr(ctx, "htf_levels", None)
        for _item in _htf[:200] if type(_htf) in (list, tuple) else ():
            try:
                price, tf, tier = _item
            except (TypeError, ValueError):
                continue
            price = _price(price)
            if price is None:
                continue
            tf = _text(tf, 32).upper() or ctx_tf
            tier = _text(tier, 32).upper()
            tier = tier if tier in ("MAJOR", "MINOR") else ""
            match = None
            for (lvl, mtf), z in nearby.items():
                if mtf == tf and abs(lvl - price) < 1e-9:
                    match = z
                    break
            if match is not None:
                side = _text(match.get("side", ""), 32)
                if side not in ("support", "resistance"):
                    refuse("zone-level", side or "unknown", price,
                           "nearby zone side is not "
                           "support/resistance")
                    continue
                role = side
                swing_ts = _text(match.get("swing_ts", ""), 64)
                if not swing_ts or not bar_obs_id(tf, swing_ts):
                    refuse("zone-level", role, price,
                           "nearby zone has no swing_ts — the "
                           "source bar cannot be named")
                    continue
                objects.append(ChartObject(
                    kind="zone-level", role=role, panel="context",
                    tf=tf, ts=swing_ts, price=price,
                    label=f" {tf} {tier} {_fmt(price)} ",
                    source_obs_id=bar_obs_id(tf, swing_ts),
                    source_kind="bar"))
            else:
                # No recorded swing bar for this level: it was
                # computed from the situation's frames, so it is
                # situation-sourced and flagged as such.
                if not sit_id:
                    refuse("htf-level", "htf", price,
                           "no situation_id and no matching nearby "
                           "zone — the level cannot be sourced")
                    continue
                objects.append(ChartObject(
                    kind="htf-level", role="htf", panel="context",
                    tf=tf, ts=as_of, price=price,
                    label=f" {tf} {tier} {_fmt(price)} ",
                    source_obs_id=sit_id,
                    source_kind="situation"))
        if ctx_frame is not None and hasattr(ctx_frame, "__len__") \
                and len(ctx_frame):
            view_start = max(0, len(ctx_frame) - _CONTEXT_VIEW_BARS)
            _swings = getattr(ctx, "swings", None)
            for _item in _swings[:2000] if type(_swings) in (list, tuple) else ():
                try:
                    bar, price, lab = _item
                except (TypeError, ValueError):
                    continue
                price = _price(price)
                if price is None or isinstance(bar, bool) \
                        or not isinstance(bar, int) \
                        or not (view_start <= bar < len(ctx_frame)):
                    continue  # outside the view / corrupt: not drawn
                _col = "high" if lab in ("H", "HH", "LH", "EH") \
                    else "low"
                _printed = None
                if list(ctx_frame.columns).count(_col) == 1 \
                        and _numeric_dtype(ctx_frame[_col]):
                    _printed = _price(pd.to_numeric(
                        ctx_frame[_col], errors="coerce")
                        .to_numpy(dtype=float)[bar])
                if lab not in ("H", "L", "HH", "LH", "HL", "LL",
                               "EH", "EL") \
                        or _printed is None \
                        or abs(price - _printed) > max(
                            1e-9, abs(_printed) * 1e-12):
                    refuse("swing-marker", "swing", price,
                           "swing label/price is not a swing this "
                           "frame printed")
                    continue
                ts = _text(str(ctx_frame.index[bar]), 64)
                objects.append(ChartObject(
                    kind="swing-marker", role="swing",
                    panel="context", tf=ctx_tf, ts=ts,
                    price=price, label=f" {_text(lab, 16)} ",
                    source_obs_id=bar_obs_id(ctx_tf, ts),
                    source_kind="bar", edge_label=False))
            ev = getattr(ctx, "structure_event", None)
            if type(ev) is dict:
                bar = ev.get("bar")
                _lvl = _price(ev.get("level"))
                _ev_kind = _text(ev.get("kind"), 32).lower()
                if _lvl is not None and (
                        _ev_kind not in ("break", "failed_break",
                                         "sweep", "bos", "choch")
                        or not isinstance(bar, int)
                        or isinstance(bar, bool)
                        or not _attained(
                            ctx_frame.iloc[:bar + 1]
                            if isinstance(bar, int)
                            and not isinstance(bar, bool)
                            and bar >= 0 else None, _lvl)):
                    refuse("structure-event", _ev_kind or "unknown",
                           _lvl,
                           "structure event kind/level is not "
                           "attested by this frame")
                elif _lvl is not None and isinstance(bar, int) \
                        and not isinstance(bar, bool) \
                        and view_start <= bar < len(ctx_frame):
                    ts = _text(str(ctx_frame.index[bar]), 64)
                    objects.append(ChartObject(
                        kind="structure-event",
                        role=_ev_kind, panel="context",
                        tf=ctx_tf, ts=ts,
                        price=_lvl,
                        label=f" {_ev_kind} ",
                        source_obs_id=bar_obs_id(ctx_tf, ts),
                        source_kind="bar"))
        if lc is not None:
            # Trade references on the context panel: thin, muted,
            # named as references — same prices, another panel.
            _entry = _price(getattr(lc, "entry_ref", None))
            _stop = _price(getattr(lc, "structural_stop", None))
            if _entry is not None:
                objects.append(ChartObject(
                    kind="trade-level", role="entry-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=_entry,
                    label=f" ENTRY {_fmt(_entry)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
            if _stop is not None:
                objects.append(ChartObject(
                    kind="trade-level", role="stop-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=_stop,
                    label=f" STOP {_fmt(_stop)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
            shown, _total = chart_targets(
                getattr(lc, "targets", None), entry=_entry,
                direction=_direction(getattr(lc, "direction", None)))
            for rank, t in shown:
                objects.append(ChartObject(
                    kind="trade-level", role=f"target-{rank}-ref",
                    panel="context", tf=ctx_tf, ts=as_of,
                    price=t,
                    label=f" T{rank} {_fmt(t)} (ref)",
                    source_obs_id=sig_id, source_kind="signal"))
        if type(workspace) is dict:
            _raw_lvls = workspace.get("session_levels")
            for lvl in _raw_lvls[:64] if type(
                    _raw_lvls) in (list, tuple) else ():
                if type(lvl) is not dict:
                    continue
                _hi, _lo = _price(lvl.get("high")), _price(lvl.get("low"))
                if _hi is None or _lo is None or _hi < _lo:
                    continue
                if not (_attained(ctx_frame, _hi)
                        and _attained(ctx_frame, _lo)):
                    refuse("session-level", "session-high", _hi,
                           "session high/low never printed in "
                           "the context frame")
                    continue
                if not sit_id:
                    refuse("session-level", "session-high", _hi,
                           "no situation_id — a session level is "
                           "state-derived and cannot be sourced")
                    break
                for key, role, price in (
                        ("high", "session-high", _hi),
                        ("low", "session-low", _lo)):
                    objects.append(ChartObject(
                        kind="session-level", role=role,
                        panel="context", tf=ctx_tf, ts=as_of,
                        price=price,
                        label=f" {_text(lvl.get('label_' + key), 64) or role} "
                              f"{_fmt(price)} ",
                        source_obs_id=sit_id,
                        source_kind="situation"))
            _sr = workspace.get("session_range")
            band = _sr.get("prior") if type(_sr) is dict else None
            if type(band) is dict:
                top, bottom = _price(band.get("top")), _price(band.get("bottom"))
                _sb, _eb = band.get("start_bar"), band.get("end_bar")
                if top is not None and bottom is not None \
                        and top > bottom \
                        and isinstance(_sb, int) \
                        and not isinstance(_sb, bool) \
                        and isinstance(_eb, int) \
                        and not isinstance(_eb, bool):
                    bar = _attaining_bar(ctx_frame, top, _sb, _eb)
                    if bar is not None:
                        ts = _text(str(ctx_frame.index[bar]), 64)
                        src = bar_obs_id(ctx_tf, ts)
                        kind = "bar"
                    elif sit_id:
                        ts, src, kind = as_of, sit_id, "situation"
                        bar = 0
                    else:
                        refuse("session-range", "session-range",
                               top, "no attaining bar in the session "
                               "window and no situation_id")
                        bar = -1
                    if bar is not None and bar >= 0:
                        objects.append(ChartObject(
                            kind="session-range",
                            role="session-range",
                            panel="context", tf=ctx_tf, ts=ts,
                            price=top,
                            label=f" {_text(band.get('label'), 64)} "
                                  f"{_fmt(top)} ",
                            source_obs_id=src, source_kind=kind))
            path = workspace.get("expected_path")
            if type(path) is dict:
                _tp = _price(path.get("target_price"))
                if _tp is not None:
                    if not _attained(ctx_frame, _tp):
                        refuse("expected-path", "expected-path",
                               _tp,
                               "expected-path target never "
                               "printed in the context frame")
                    elif not sit_id:
                        refuse("expected-path", "expected-path", _tp,
                               "no situation_id — the expected path is "
                               "state-derived and cannot be sourced")
                    else:
                        objects.append(ChartObject(
                            kind="expected-path",
                            role="expected-path",
                            panel="context", tf=ctx_tf, ts=as_of,
                            price=_tp,
                            label=" EXPECTED ",
                            source_obs_id=sit_id,
                            source_kind="situation"))

    # -------------------------------------------- role C: the entry
    es = entry_study
    if es is not None:
        qm = getattr(es, "qm_pattern", None)
        if type(qm) is dict:
            for key, role in (("head", "qm-head"),
                              ("neckline", "qm-neckline"),
                              ("level", "qm-level")):
                price = _price(qm.get(key))
                if price is None:
                    continue
                touch_ts = _epoch(qm.get("touch_ts"))
                _bar_ts = _containing_bar_ts(
                    frames.get(entry_tf), touch_ts)
                if _bar_ts is not None:
                    ts = _bar_ts
                    src = bar_obs_id(entry_tf, ts)
                    kind = "bar"
                else:
                    ts, src, kind = as_of, sig_id, "signal"
                objects.append(ChartObject(
                    kind=role, role=role, panel="entry",
                    tf=entry_tf, ts=ts, price=price,
                    label=f" QM {key.upper()} {_fmt(price)} ",
                    source_obs_id=src, source_kind=kind))
        _ez = getattr(es, "entry_zone", None)
        if type(_ez) in (list, tuple) and len(_ez) >= 2:
            _a, _b = _price(_ez[0]), _price(_ez[1])
            if _a is not None and _b is not None and _a < _b:
                zlo, zhi = _a, _b
                objects.append(ChartObject(
                    kind="entry-zone", role="entry-zone",
                    panel="entry", tf=entry_tf, ts=as_of,
                    price=0.5 * (zlo + zhi),
                    label=f" ENTRY ZONE {_fmt(zlo)}–{_fmt(zhi)}",
                    source_obs_id=sig_id, source_kind="signal",
                    edge_label=False))
        entry_frame = frames.get(entry_tf)
        if entry_frame is not None \
                and hasattr(entry_frame, "index") \
                and len(entry_frame):
            for ts_epoch, role, label in (
                    (getattr(es, "formation_ts", None), "formed",
                     "FORMED"),
                    (getattr(es, "first_touch_ts", None),
                     "first-touch", "FIRST TOUCH")):
                _bar_ts = _containing_bar_ts(entry_frame, ts_epoch)
                if _bar_ts is None:
                    continue  # outside the frame: not drawn
                objects.append(ChartObject(
                    kind="marker", role=role, panel="entry",
                    tf=entry_tf, ts=_bar_ts, price=None,
                    label=f" {label} ",
                    source_obs_id=bar_obs_id(entry_tf, _bar_ts),
                    source_kind="bar", edge_label=False))
    return objects, refused


def _attaining_bar(frame, price, start_bar, end_bar):
    """Last bar in [start_bar, end_bar] whose high attains price."""
    if not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0 or _price(price) is None \
            or _exact_int(start_bar) is None \
            or _exact_int(end_bar) is None \
            or list(frame.columns).count("high") != 1 \
            or not _numeric_dtype(frame["high"]):
        return None
    lo = max(0, start_bar)
    hi = min(len(frame) - 1, end_bar)
    if hi < lo:
        return None
    window = frame.iloc[lo:hi + 1]
    highs = pd.to_numeric(window["high"], errors="coerce") \
        .to_numpy(dtype=float)
    # Attains means printed AT the price: a high far above it
    # never printed the level it was claimed to source.
    hits = np.flatnonzero(
        np.isfinite(highs)
        & (np.abs(highs - price)
           <= max(1e-9, abs(price) * 1e-12)))
    if len(hits) == 0:
        return None
    return lo + int(hits[-1])


def _fib_anchor_bar(h1, fib_range):
    """(tf, iso ts) of the bar that made the dealing range high —
    the single bar every Fib level of that range derives from."""
    if not isinstance(h1, pd.DataFrame) or len(h1) == 0 \
            or type(fib_range) not in (list, tuple) \
            or len(fib_range) < 2 \
            or list(h1.columns).count("high") != 1 \
            or not _numeric_dtype(h1["high"]):
        return None
    _lo, hi = _price(fib_range[0]), _price(fib_range[1])
    if _lo is None or hi is None or hi <= _lo:
        return None
    highs = pd.to_numeric(h1["high"], errors="coerce") \
        .to_numpy(dtype=float)
    hits = np.flatnonzero(
        np.isfinite(highs)
        & (np.abs(highs - hi) <= max(1e-9, abs(hi) * 1e-12)))
    if len(hits) == 0 or not _attained(h1, _lo):
        return None  # range low never printed: no dealing range
    return "H1", _text(str(h1.index[int(hits[-1])]), 64)


# ------------------------------------------------------- the record
def _bounded_json(value, _depth=0, _budget=None, _seen=None):
    """Strict-JSON-safe, bounded copy: non-finite floats and
    absurd ints become None, strings are single-line capped,
    containers are depth/size capped, cycles become None, and a
    TOTAL node budget bounds the whole structure — a cyclic
    dict with branching keys otherwise expands exponentially
    (depth cap alone does not bound it). Exact container/str
    types only: a subclass can lie through items()/iteration.
    The record is a JSON sidecar — an Infinity token or a
    100k-char smuggled field in it is a corrupt artifact."""
    if _budget is None:
        _budget = [10000]
    if _budget[0] <= 0:
        return None
    _budget[0] -= 1
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        return _text(value, 512)
    if type(value) is int:
        return value if abs(value) < 10 ** 15 else None
    v = _fin(value)
    if v is not None:
        return v
    if _depth > 6:
        return None
    if type(value) is dict:
        if _seen is None:
            _seen = set()
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        out = {}
        _items = list(value.items())
        _known = ("commit", "dirty_tree", "run_id", "renderer",
                  "chart_id", "record_sha")
        _items.sort(key=lambda kv: _known.index(kv[0])
                    if kv[0] in _known else len(_known))
        for k, val in _items[:64]:
            if type(k) is str and _scan14({k: val}):
                continue  # dissent/authority/secret dress
            if type(k) is str and is_secret_key(k):
                # provenance {"api_key": ...} rode the record
                # sidecar whole; a secret field is not bounded
                # provenance, it is absent (chart7a)
                continue
            key = _text(k, 128) if type(k) is str else ""
            if not key or key in out:
                continue  # truncated-key collision: first wins
            _kfold = "".join(
                c for c in key.casefold() if c.isalnum())
            if _kfold in (
                    "geometry", "meta", "wrapper", "verdict",
                    "target", "targets", "entry", "stop", "zone",
                    "zones", "signal", "decision", "action",
                    "trade", "position", "direction") \
                    or _dissent12({key: None},
                                  ("commit", "dirty_tree",
                                   "run_id", "renderer",
                                   "chart_id", "record_sha")):
                # nested/wrapper twin banking a second geometry
                # or verdict beside the honest record (chart11a):
                # provenance is not a geometry channel
                continue
            out[key] = _bounded_json(val, _depth + 1,
                                     _budget, _seen)
        return out
    if type(value) in (list, tuple):
        if _seen is None:
            _seen = set()
        if id(value) in _seen:
            return None
        _seen = _seen | {id(value)}
        return [_bounded_json(v, _depth + 1, _budget, _seen)
                for v in list(value[:2000])]
    return None


def build_artifact_record(*, chart_id: str, instrument: str,
                          playbook: str, tf: str, as_of: str,
                          objects, refused, provenance: dict,
                          renderer: str, panels: list,
                          _restore14=None) -> dict:
    """The artifact record: one dict, JSON-serializable, hashed.

    ``provenance`` is the P0 provenance (commit / dirty_tree /
    run_id).  ``panels`` carries each panel's role, tf, ylim,
    height_px and frame span, as the collector computed them.
    ``record_sha`` is the SHA-256 of the canonical JSON of the
    record without the hash field itself. Only the record's
    own fields ride along — a smuggled key on an object/panel
    dict never reaches the sidecar."""
    (_restore14 or _restore14_canonical)()
    _label_secret = [False]

    def _objects(items):
        out = []
        for o in items[:2000] if type(items) in (list, tuple) else ():
            if isinstance(o, ChartObject):
                out.append(ChartObject(
                    kind=o.kind, role=o.role, panel=o.panel,
                    tf=o.tf, ts=o.ts, price=o.price,
                    label=_clean_label14(o.label),
                    source_obs_id=o.source_obs_id,
                    source_kind=o.source_kind,
                    edge_label=o.edge_label is True).as_dict())
            elif type(o) is dict:
                out.append(ChartObject(
                    kind=o.get("kind"), role=o.get("role"),
                    panel=o.get("panel"), tf=o.get("tf"),
                    ts=o.get("ts"), price=o.get("price"),
                    label=_clean_label14(o.get("label")),
                    source_obs_id=o.get("source_obs_id"),
                    source_kind=o.get("source_kind"),
                    edge_label=o.get("edge_label") is True,
                ).as_dict())
        return out

    def _clean_label14(label):
        if isinstance(label, str) \
                and _secret_text14(label):
            _label_secret[0] = True
            _prot15, _saved15 = _protect15(
                _scrub14(label))
            return _restore15(
                _scrub14(_scrub10(_prot15)), _saved15)
        return label

    def _refused(items):
        out = []
        for o in items[:2000] if type(items) in (list, tuple) else ():
            if type(o) is dict:
                out.append({
                    "kind": _text(o.get("kind"), 64),
                    "role": _text(o.get("role"), 64),
                    "price": _price(o.get("price")),
                    "reason": _text(o.get("reason"), 512)})
        return out

    def _panels(items):
        out = []
        for o in items[:16] if type(items) in (list, tuple) else ():
            if type(o) is dict:
                ylim = o.get("ylim")
                try:
                    lo, hi = _fin(ylim[0]), _fin(ylim[1])
                except (TypeError, IndexError, KeyError):
                    lo = hi = None
                height = _fin(o.get("height_px"))
                out.append({
                    "role": _text(o.get("role"), 32),
                    "tf": _text(o.get("tf"), 32),
                    "ylim": [lo, hi] if lo is not None
                    and hi is not None and hi > lo else [0.0, 1.0],
                    "height_px": height if height is not None
                    and 0 < height <= 100000 else 0.0,
                    "frame_start": _text(o.get("frame_start"), 64),
                    "frame_end": _text(o.get("frame_end"), 64)})
        return out

    def _materialize(items, cap):
        if hasattr(items, "__next__") and hasattr(
                items, "__iter__"):
            out = []
            for item in items:
                out.append(item)
                if len(out) > cap:
                    break
            return out, False
        if type(items) in (set, frozenset) and items:
            return [], True  # unordered: dissent stated below
        return items, False

    _build_dissent = _dissent12(
        provenance, ("commit", "dirty_tree", "run_id",
                     "renderer", "chart_id", "record_sha"),
        budget=4096) if type(provenance) is dict else False
    _build_dissent = _build_dissent or _scan14(provenance) \
        or any(_dissent_text14(_t14) for _t14 in (
            chart_id, instrument, playbook, renderer)
            if isinstance(_t14, str))
    for _items12 in (objects, refused, panels):
        if type(_items12) in (list, tuple):
            for _o12 in list(_items12[:2000]):
                if _scan14(_o12):
                    _build_dissent = True
                if type(_o12) is dict and _dissent12(
                        _o12, ("kind", "role", "panel", "tf",
                               "ts", "price", "label",
                               "source_obs_id", "source_kind",
                               "edge_label", "reason", "ylim",
                               "height_px", "frame_start",
                               "frame_end"), budget=1024):
                    _build_dissent = True
    _restore14_canonical()
    objects, _obj_unordered = _materialize(objects, 2000)
    refused, _ref_unordered = _materialize(refused, 2000)
    panels, _pan_unordered = _materialize(panels, 16)
    _objects = _objects(objects)
    _refused_list = _refused(refused)
    # truncation must never hide dissent: refused/objects
    # beyond the cap (or dropped non-dict entries) become a
    # synthetic refused entry the review rejects on, instead
    # of a PASS over a silently shortened record (chart9a)
    _raw_refused = len(refused) if type(refused) in (
        list, tuple) else 0
    _raw_objects = len(objects) if type(objects) in (
        list, tuple) else 0
    if _label_secret[0] and not _build_dissent:
        _build_dissent = True
    if _build_dissent:
        _refused_list.append({
            "kind": "record", "role": "dissent",
            "price": None,
            "reason": "phrase or twin dissent beside the "
                      "record claim"})
    if _obj_unordered or _ref_unordered or _pan_unordered:
        _refused_list.append({
            "kind": "record", "role": "truncation",
            "price": None,
            "reason": "record truncation overflow: unordered "
                      "set input unavailable to the record"})
    if _raw_refused > len(_refused_list) \
            or _raw_objects > len(_objects):
        _refused_list.append({
            "kind": "record", "role": "truncation",
            "price": None,
            "reason": "record truncation overflow: "
                      f"{_raw_refused} refused / "
                      f"{_raw_objects} objects exceeded caps"})
    _instrument = _text(instrument, 32).upper()
    _folded = "".join(ch for ch in _instrument.translate(
        str.maketrans({"0": "O", "1": "I", "3": "E", "4": "A",
                       "5": "S", "7": "T"})) if ch.isalnum())
    if not re.fullmatch(
            r"[A-Z0-9]{2,15}(?:[._/-][A-Z0-9]{1,10})?",
            _instrument) or any(w in _folded for w in (
                "TAKE", "LIVE", "PASS", "BUY", "SELL",
                "SIGNAL", "ENTERNOW", "EXECUTENOW", "EXITNOW",
                "GOLONG", "GOSHORT", "EKAT", "EVIL", "LANGIS")):
        _instrument = "UNKNOWN"
    _as_of = _text(as_of, 64) \
        if _parse_iso_clock(as_of) is not None else ""
    _renderer = _text(renderer, 64)
    if not re.fullmatch(r"[A-Za-z0-9+._-]{1,64}", _renderer) \
            or any(w in _renderer.upper() for w in (
                "TAKE", "LIVE", "SIGNAL")):
        _renderer = "unknown"
    record = {
        "chart_id": _safe_id_text(chart_id) or "unknown",
        "instrument": _instrument,
        "playbook": _text(playbook),
        "tf": _clock_tf(tf, "UNKNOWN"),
        "as_of": _as_of,
        "renderer": _renderer,
        "provenance": _bounded_json(provenance)
        if type(provenance) is dict else {},
        "objects": _objects,
        "refused": _refused_list,
        "panels": _panels(panels),
    }
    record["record_sha"] = record_sha(record)
    return record

def record_sha(record: dict) -> str:
    """SHA-256 of the record's canonical JSON (minus the hash)."""
    if type(record) is not dict:
        record = {}
    body = {k: v for k, v in record.items() if k != "record_sha"}
    # hash the FULL body: the bounded copy truncated strings
    # at 512 and dicts at 64 keys, so a record altered only
    # beyond a cap kept its sha (chart9a)
    try:
        raw = json.dumps(
            body, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
            default=lambda o: f"<{type(o).__name__}:{o!r}>",
        ).encode("utf-8", "replace")
    except (TypeError, ValueError, RecursionError):
        raw = json.dumps(_bounded_json(body), sort_keys=True,
                         separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    if len(raw) > 5_000_000:
        raw = raw[:5_000_000] + str(len(raw)).encode()
    return hashlib.sha256(raw).hexdigest()


def panel_record(role: str, tf: str, ylim, height_px: float,
                 frame) -> dict:
    """One panel's record entry, from the collector's ylim."""
    try:
        lo, hi = _fin(ylim[0]), _fin(ylim[1])
    except (TypeError, IndexError, KeyError):
        lo = hi = None
    if lo is None or hi is None or hi <= lo:
        lo, hi = 0.0, 1.0
    height = _fin(height_px)
    start = end = ""
    try:
        if frame is not None and len(frame):
            # convert first: a Timestamp subclass's isoformat()
            # is caller text, not the bar's time
            def _iso(v):
                if not isinstance(v, pd.Timestamp):
                    return ""
                ts = pd.Timestamp(v)
                return "" if pd.isna(ts) \
                    or not 1970 <= ts.year <= 2100 \
                    else ts.isoformat()
            start = _text(_iso(frame.index[0]), 64)
            end = _text(_iso(frame.index[-1]), 64)
    except Exception:
        start = end = ""
    return {
        "role": _text(role, 32), "tf": _text(tf, 32),
        "ylim": [lo, hi],
        "height_px": height if height is not None
        and 0 < height <= 100000 else 0.0,
        "frame_start": start,
        "frame_end": end,
    }


def panels_for_trio(*, frames, lifecycle, context=None,
                    entry_study=None, clocks=None, workspace=None,
                    sub_entry: bool = False) -> list:
    """The trio's three panel records, ylims recomputed with the
    renderer's own functions and the scaffold-measured heights."""
    if clocks is not None:
        mgmt_tf = _clock_tf(getattr(clocks, "management_tf", ""),
                            "H1")
        ctx_tf = _clock_tf(getattr(clocks, "context_tf", ""), "H1")
        entry_tf = _clock_tf(getattr(clocks, "entry_tf", ""),
                             "M15")
    else:
        mgmt_tf = ctx_tf = "H1"
        entry_tf = "M15"
    geo = panel_geometry(sub=False)
    geo_sub = panel_geometry(sub=True) if sub_entry else geo
    panels = []
    frames = _frames_map(frames)
    mgmt_frame = frames.get(mgmt_tf)
    if lifecycle is not None and mgmt_frame is not None \
            and hasattr(mgmt_frame, "iloc") and len(mgmt_frame) \
            and _sound_bounds(mgmt_frame.iloc[-10000:]) is not None:
        panels.append(panel_record(
            "trade", mgmt_tf,
            _panel_ylim_trade(mgmt_frame, lifecycle),
            geo["height_px"], mgmt_frame))
    ctx_frame = frames.get(ctx_tf)
    if lifecycle is not None and ctx_frame is not None \
            and hasattr(ctx_frame, "iloc") and len(ctx_frame) \
            and _sound_bounds(
                ctx_frame.iloc[-_CONTEXT_VIEW_BARS:]) is not None:
        panels.append(panel_record(
            "context", ctx_tf,
            _panel_ylim_context(ctx_frame, lifecycle, context,
                                workspace),
            geo["height_px"], ctx_frame))
    entry_frame = frames.get(entry_tf)
    if lifecycle is not None and entry_frame is not None \
            and hasattr(entry_frame, "iloc") and len(entry_frame) \
            and _sound_bounds(
                entry_frame.iloc[-_ENTRY_VIEW_BARS:]) is not None:
        panels.append(panel_record(
            "entry", entry_tf,
            _panel_ylim_entry(entry_frame, lifecycle, entry_study),
            geo_sub["height_px"], entry_frame))
    return panels


def panel_geometry_blueprint() -> dict:
    """The blueprint panel geometry, measured from the same figure
    construction ``render_mt5_signal`` uses: one 16x5.6in figure
    per panel, subplots_adjust(left=0.05, right=0.97, top=0.84,
    bottom=0.13).  Cached: the geometry is constant."""
    if "blueprint" in _GEOMETRY_CACHE:
        return dict(_GEOMETRY_CACHE["blueprint"])
    with _GEOMETRY_LOCK:
        if "blueprint" in _GEOMETRY_CACHE:
            return dict(_GEOMETRY_CACHE["blueprint"])
        from ._mpl import plt as _mpl_plt

        plt = _mpl_plt()
        fig = plt.figure(figsize=(16, 5.6), dpi=100)
        ax = fig.add_subplot(1, 1, 1)
        fig.subplots_adjust(left=0.05, right=0.97, top=0.84,
                            bottom=0.13)
        try:
            fig.canvas.draw()
            bbox = ax.bbox
            out = {"width_px": float(bbox.width),
                   "height_px": float(bbox.height),
                   "fig_width_px": float(fig.bbox.width),
                   "fig_height_px": float(fig.bbox.height)}
        finally:
            plt.close(fig)
        _GEOMETRY_CACHE["blueprint"] = out
        return dict(out)


def panels_for_blueprint(*, frames, entry: float, stop: float,
                         broker_stop=None, targets,
                         fill_price=None, zone=None,
                         qm_pattern=None, clocks=None,
                         window: int = 120, h4_window: int = 60,
                         entry_window: int = 60) -> list:
    """The blueprint's three panel records (management / context /
    entry), ylims recomputed with the renderer's own
    ``_mt5_panel_ylim`` and the blueprint's own windows (120 / 60
    / 60) and zone/QM placement — mirroring
    ``render_mt5_signal`` exactly."""
    from .engine import _mt5_panel_ylim

    if clocks is not None:
        panel_tfs = [_clock_tf(getattr(clocks, "management_tf", ""),
                               "H4"),
                     _clock_tf(getattr(clocks, "context_tf", ""),
                               "H1"),
                     _clock_tf(getattr(clocks, "entry_tf", ""),
                               "M15")]
    else:
        panel_tfs = ["H4", "H1", "M15"]
    roles = ["trade", "context", "entry"]

    def _win(w, default):
        # exact int only: a lying __int__/__eq__ object claimed
        # window=1 through int(w) == w and shrank the panel to
        # a single bar the record then attested
        v = _exact_int(w)
        if v is None and _fin(w) is not None \
                and _fin(w) == int(_fin(w)):
            v = int(_fin(w))
        return min(v, 10000) if v is not None and v > 0 else default

    wins = [_win(window, 120), _win(h4_window, 60),
            _win(entry_window, 60)]
    frames = _frames_map(frames)
    show_zone = [False, True, False]
    geo = panel_geometry_blueprint()
    panels = []
    for i, (role, tf, win, sz) in enumerate(
            zip(roles, panel_tfs, wins, show_zone)):
        frame = frames.get(tf)
        if frame is None or not hasattr(frame, "iloc") \
                or len(frame) == 0:
            continue
        view = frame.iloc[-win:]
        if _sound_bounds(view) is None:
            continue  # unavailable panel, not a fabricated axis
        qm_extra = []
        if i == 2 and type(qm_pattern) is dict:
            qm_extra = [v for v in (_price(qm_pattern.get(k))
                                    for k in ("head", "neckline",
                                              "level"))
                        if v is not None and v > 0]
        ylim = _mt5_panel_ylim(
            view, entry=_price(entry), stop=_price(stop),
            broker_stop=_price(broker_stop),
            targets=[v for v in (_price(t) for t in
                                 (targets[:1000] if type(
                                     targets) in (list, tuple)
                                  else ()))
                     if v is not None],
            fill_price=_price(fill_price),
            zone=zone if sz else None,
            extra=qm_extra)
        panels.append(panel_record(role, tf, ylim,
                                   geo["height_px"], frame))
    return panels


# ------------------------------------------------------- the review
def review_chart(record: dict, *, frames, signal,
                 _restore14=None) -> dict:
    """Review one artifact record.  Never raises: a record that
    cannot be checked is REJECTED with the reason named.

    REJECTS on: a refused (unsourceable) object; an object with
    no source observation id at all; an object on an unknown
    panel; a bar-sourced level whose source bar has aged
    out of its own timeframe's owned frame (judged against the
    SOURCE timeframe's frame, never the panel's — an H4 zone on an
    M5 panel is legitimate); a price-anchored object outside its
    panel's ylim (drawn, clipped, never admitted — off-screen);
    an edge-label stack the engine's own de-collision cannot
    separate inside the axis; a trade level that does not match
    the signal (entry / stop / each shown target, one tick).
    Situation-sourced objects are exempt from the stale rule, by
    design: they derive from the whole situation, not one bar.
    """
    (_restore14 or _restore14_canonical)()
    defects: list[dict] = []

    def defect(kind, detail, obj=None):
        if len(defects) >= 500:
            return
        d = {"kind": _text(kind, 64),
             "detail": _text(detail, 512)}
        if obj is not None:
            d["object"] = _text(obj, 256)
        defects.append(d)

    try:
        if type(record) is not dict or not record:
            raise ValueError("empty artifact record")
        # Exact schema: an extra field (a smuggled verdict /
        # score) or a missing identity field is not a record
        # the builder emitted, however honest its hash is —
        # the hash is recomputable, the schema is the contract.
        if set(record) != {"chart_id", "instrument", "playbook",
                           "tf", "as_of", "renderer",
                           "provenance", "objects", "refused",
                           "panels", "record_sha"}:
            raise ValueError("record schema is not the artifact "
                             "record schema")
        for _f in ("chart_id", "instrument", "playbook", "tf",
                   "as_of", "renderer"):
            if not _text(record.get(_f), 512) \
                    or record.get(_f) != _text(record.get(_f), 512):
                raise ValueError(f"record {_f} is corrupt")
        if _parse_iso_clock(record.get("as_of")) is None:
            raise ValueError("record as_of is not a real clock")
        # restore shapes the writer cannot produce (chart10a):
        # a claim instrument/playbook/renderer whose sha was
        # recomputed is still not the builder's record
        _inst = record.get("instrument")
        _folded = "".join(ch for ch in _inst.translate(
            str.maketrans({"0": "O", "1": "I", "3": "E",
                           "4": "A", "5": "S", "7": "T"}))
            if ch.isalnum())
        if _inst != "UNKNOWN" and (
                not re.fullmatch(
                    r"[A-Z0-9]{2,15}(?:[._/-][A-Z0-9]{1,10})?",
                    _inst)
                or any(w in _folded for w in (
                    "TAKE", "LIVE", "PASS", "BUY", "SELL",
                    "SIGNAL", "ENTERNOW", "EXECUTENOW",
                    "EXITNOW", "GOLONG", "GOSHORT", "EKAT",
                    "EVIL", "LANGIS"))):
            raise ValueError("record instrument is corrupt")
        if record.get("playbook") != _text(
                record.get("playbook")) \
                or record.get("renderer") != _text(
                    record.get("renderer"), 64):
            raise ValueError("record playbook/renderer corrupt")
        if type(record.get("provenance")) is not dict:
            raise ValueError("record provenance is corrupt")
        if record["provenance"] != _bounded_json(
                record["provenance"]):
            # The builder bounds provenance before hashing; a
            # hand-inflated provenance whose hash was recomputed
            # over the bounded form is not the builder's record
            # (and its sidecar is unbounded).
            raise ValueError("record provenance is not bounded")
        objects = record.get("objects")
        refused = record.get("refused")
        panel_list = record.get("panels")
        if type(objects) is not list or not objects \
                or len(objects) > 2000:
            raise ValueError("record carries no objects")
        if type(panel_list) is not list or not panel_list \
                or len(panel_list) > 16:
            raise ValueError("record carries no panels")
        # canonical TF map, first key wins -- the collector's
        # own reading; a respelled duplicate frame must not
        # replace the owned one at review time (chart8a)
        frames = _frames_map(frames)
        _sha = record.get("record_sha")
        if type(_sha) is not str or _sha != record_sha(record):
            # A missing hash is tampering too: deleting the
            # field must not skip the integrity check.
            defect("record-sha",
                   "record_sha is missing or does not match the "
                   "record body — the record was tampered with "
                   "after hashing")
        if type(refused) is not list or len(refused) > 2000:
            raise ValueError(
                "record refused list is corrupt")
        if _dissent12(record.get("provenance"),
                      ("commit", "dirty_tree", "run_id",
                       "renderer", "chart_id", "record_sha"),
                      budget=4096):
            defect("dissent",
                   "phrase or twin dissent beside the "
                   "record provenance")
        if type(signal) is dict and _dissent12(
                signal, ("entry", "stop", "direction",
                         "targets", "fill_price", "fill",
                         "broker_stop", "exit_price", "exit",
                         "entry_zone", "zone", "kind",
                         "score", "atr"), budget=4096):
            defect("dissent",
                   "phrase or twin dissent beside the "
                   "signal geometry")
        if _scan14(record.get("provenance")) or (
                type(signal) is dict and _scan14(signal)) \
                or any(_dissent_text14(record.get(_f14))
                       for _f14 in ("chart_id",
                                    "instrument",
                                    "playbook",
                                    "renderer")):
            defect("dissent",
                   "encoded dissent, synonym authority "
                   "or secret dress beside the record")
        if type(signal) is dict and (
                _price(signal.get("exit_price")) is not None
                or _price(signal.get("exit")) is not None
                ) and _price(signal.get(
                    "fill_price")) is None and _price(
                        signal.get("fill")) is None:
            defect("dissent",
                   "exit without fill — NOT TAKEN")
        _restore14_canonical()
        panels = {}
        for panel in panel_list:
            if type(panel) is not dict \
                    or set(panel) != {"role", "tf", "ylim",
                                      "height_px", "frame_start",
                                      "frame_end"} \
                    or panel.get("role") not in (
                        "trade", "context", "entry") \
                    or not _text(panel.get("tf"), 32) \
                    or panel.get("tf") != _text(panel.get("tf"), 32) \
                    or type(panel.get("ylim")) is not list \
                    or len(panel.get("ylim")) != 2 \
                    or type(panel.get("frame_start")) is not str \
                    or type(panel.get("frame_end")) is not str:
                raise ValueError("record panel is corrupt")
            if panel["role"] in panels:
                defect("duplicate-panel",
                       f"panel {panel['role']} is described twice")
                continue
            ylim = panel.get("ylim")
            # builder geometry is plain floats: a Decimal /
            # Fraction ylim is not the builder's record
            lo = ylim[0] if type(ylim[0]) is float else None
            hi = ylim[1] if type(ylim[1]) is float else None
            if lo is not None and not math.isfinite(lo):
                lo = None
            if hi is not None and not math.isfinite(hi):
                hi = None
            height = panel.get("height_px") \
                if type(panel.get("height_px")) is float else None
            if height is not None and not math.isfinite(height):
                height = None
            if lo is None or hi is None or hi <= lo or hi <= 0 \
                    or lo < -0.5 * hi or hi > 1e12 \
                    or height is None or not 0 < height <= 2500:
                # height_px is scaffold geometry (~400-1200px);
                # a forged 100000px panel made any label stack
                # "fit" and minted the PASS
                raise ValueError(
                    f"panel {panel.get('role')} geometry is corrupt")
            _fs, _fe = panel["frame_start"], panel["frame_end"]
            if _fs or _fe:
                _fst = _parse_iso_clock(_fs) if _fs else None
                _fet = _parse_iso_clock(_fe) if _fe else None
                if (_fs and _fst is None) or (_fe and _fet is None) \
                        or (_fst is not None and _fet is not None
                            and _fst > _fet):
                    raise ValueError(
                        f"panel {panel.get('role')} frame span "
                        "is corrupt")
            panels[panel["role"]] = panel
        _known_kinds = {
            "trade-level", "entry-zone", "zone-band", "zone-level",
            "fib-level", "ote-band", "qm-head", "qm-neckline",
            "qm-level", "marker", "pool", "htf-level",
            "swing-marker", "structure-event", "session-level",
            "session-range", "expected-path"}
        _known_roles = {
            "entry", "stop", "fill", "broker-stop",
            "broker-stop-now", "partial", "exit", "2r",
            "entry-ref", "stop-ref", "entry-zone", "zone", "fvg",
            "ob", "support", "resistance", "fib", "ote", "qm-head",
            "qm-neckline", "qm-level", "qm-touch", "formed",
            "first-touch", "bsl", "ssl", "htf", "swing",
            "session-high", "session-low", "session-range",
            "expected-path", "break", "failed_break", "sweep",
            "bos", "choch"}
        _singleton = {
            "entry", "stop", "fill", "broker-stop",
            "broker-stop-now", "exit", "2r", "entry-ref",
            "stop-ref", "entry-zone", "zone", "ote", "qm-head",
            "qm-neckline", "qm-level", "qm-touch", "formed",
            "first-touch", "session-range", "expected-path"}
        # The collector's kind/role/source-kind matrix: a pool
        # is situation-sourced, a swing is bar-sourced, a trade
        # level is the signal's own — any other pairing is a
        # source the collector never emits.
        _matrix = {
            "trade-level": (
                {"entry", "stop", "broker-stop", "2r",
                 "entry-ref", "stop-ref"}, {"signal"}),
            "entry-zone": ({"entry-zone"}, {"signal"}),
            "zone-band": ({"zone"}, {"signal"}),
            "zone-level": ({"support", "resistance"}, {"bar"}),
            "fib-level": ({"fib"}, {"bar"}),
            "ote-band": ({"ote"}, {"bar"}),
            "qm-head": ({"qm-head"}, {"bar", "signal"}),
            "qm-neckline": ({"qm-neckline"}, {"bar", "signal"}),
            "qm-level": ({"qm-level"}, {"bar", "signal"}),
            "marker": ({"qm-touch", "formed", "first-touch"},
                       {"bar"}),
            "pool": ({"bsl", "ssl"}, {"situation"}),
            "htf-level": ({"htf"}, {"situation"}),
            "swing-marker": ({"swing"}, {"bar"}),
            "structure-event": (
                {"break", "failed_break", "sweep", "bos",
                 "choch"}, {"bar"}),
            "session-level": ({"session-high", "session-low"},
                              {"situation"}),
            "session-range": ({"session-range"},
                              {"bar", "situation"}),
            "expected-path": ({"expected-path"}, {"situation"}),
        }
        _event_roles = {"fill": "fill",
                        "broker-stop-now": "sl",
                        "partial": "partial", "exit": "exit"}
        _seen_exact = set()
        _seen_single = set()
        _signal_ids = set()
        for o in objects:
            if type(o) is not dict or set(o) != {
                    "kind", "role", "panel", "tf", "ts", "price",
                    "label", "source_obs_id", "source_kind",
                    "edge_label"}:
                raise ValueError(
                    "record object is corrupt")
            kind, role = o.get("kind"), o.get("role")
            _core = role[7:-4] if type(role) is str \
                and role.startswith("target-") \
                and role.endswith("-ref") else \
                role[7:] if type(role) is str \
                and role.startswith("target-") else ""
            # Canonical ASCII rank only: target-01 / target-<arabic
            # digit> are respelled duplicates of target-1.
            _target_role = bool(_core) and _core.isascii() \
                and _core.isdigit() and len(_core) <= 6 \
                and str(int(_core)) == _core and int(_core) >= 1
            if type(kind) is not str or type(role) is not str \
                    or kind not in _known_kinds or not (
                        role in _known_roles or _target_role):
                defect("unknown-object",
                       f"object kind {kind!r} role {role!r} is not "
                       f"a chart object the collector emits",
                       _text(o.get("source_obs_id"), 256))
            elif _target_role:
                if kind != "trade-level" \
                        or o.get("source_kind") != "signal":
                    defect("unverifiable-source",
                           f"target {role!r} is not a "
                           f"signal-sourced trade level",
                           _text(o.get("source_obs_id"), 256))
            elif role in _event_roles:
                if kind != "trade-level" or o.get(
                        "source_kind") not in ("signal", "event"):
                    defect("unverifiable-source",
                           f"trade level {role!r} is sourced "
                           f"from {o.get('source_kind')!r}",
                           _text(o.get("source_obs_id"), 256))
            elif kind == "zone-band" and role in ("fvg", "ob"):
                if o.get("source_kind") != "bar":
                    defect("unverifiable-source",
                           "zone band is not bar-sourced",
                           _text(o.get("source_obs_id"), 256))
            else:
                _roles_ok, _src_ok = _matrix.get(
                    kind, (set(), set()))
                if role not in _roles_ok \
                        or o.get("source_kind") not in _src_ok:
                    defect("unverifiable-source",
                           f"object {kind!r}/{role!r} sourced "
                           f"from {o.get('source_kind')!r} is not "
                           f"a collector object",
                           _text(o.get("source_obs_id"), 256))
            if type(o.get("edge_label")) is not bool \
                    or not _text(o.get("tf"), 32) \
                    or o.get("tf") != _text(o.get("tf"), 32) \
                    or not _text(o.get("label"), 512) \
                    or o.get("label") != _text(o.get("label"), 512) \
                    or not _text(o.get("ts"), 64) \
                    or o.get("ts") != _text(o.get("ts"), 64) \
                    or type(o.get("source_obs_id")) is not str \
                    or len(o.get("source_obs_id")) > 512 \
                    or type(o.get("panel")) is not str:
                defect("corrupt-object",
                       f"object {role!r} carries junk "
                       f"tf/ts/label/edge_label fields",
                       _text(o.get("source_obs_id"), 256))
            price = o.get("price")
            if price is not None and type(price) is not float:
                defect("corrupt-price",
                       f"object {role!r} price is not the "
                       f"builder's plain float",
                       _text(o.get("source_obs_id"), 256))
                price = None
            if price is None:
                if kind != "marker":
                    defect("corrupt-price",
                           f"object {role!r} has no price but is "
                           f"not a marker",
                           _text(o.get("source_obs_id"), 256))
            elif _price(price) is None:
                defect("corrupt-price",
                       f"object {role!r} price {price!r} is not a "
                       f"usable positive price",
                       _text(o.get("source_obs_id"), 256))
            # The label must name the price the object sits at:
            # a label claiming 9999 (integer, fullwidth, or
            # scientific respelling) on a 2,000.0 line is a
            # fabricated level however honest the price field
            # is. Rank/strength/age/volume numbers are not
            # prices and are excluded by context.
            if _price(price) is not None and kind in (
                    "trade-level", "session-level", "zone-level",
                    "htf-level", "pool", "qm-head", "qm-neckline",
                    "qm-level", "session-range", "entry-zone",
                    "zone-band"):
                _label = _text(o.get("label"), 512)
                _nums = []
                for _m in re.finditer(
                        r"(?<![A-Za-z0-9_.])-?\d[\d,]*"
                        r"(?:\.\d+)?(?:[eE][-+]?\d+)?",
                        _label):
                    _tok = _m.group(0)
                    _before = _label[:_m.start()].rstrip()
                    _after = _label[_m.end():].lstrip()
                    if _before.endswith(("T", "x", "X")) \
                            or _after.startswith(
                                ("b ", "b)", "%", "R ", "R)")):
                        continue
                    if "@" in _label and _m.start() < \
                            _label.index("@"):
                        continue  # partial volume, not the price
                    try:
                        _nums.append(float(
                            _tok.replace(",", "")))
                    except ValueError:
                        continue
                if kind in ("entry-zone", "zone-band"):
                    # Range label: price is the band midpoint.
                    if len(_nums) >= 2 and abs(
                            0.5 * (_nums[0] + _nums[1])
                            - _price(price)) > 0.06:
                        defect("label-price",
                               f"object {role!r} label range "
                               f"does not midpoint at its price",
                               _text(o.get("source_obs_id"), 256))
                    elif kind == "entry-zone" and len(_nums) < 2:
                        defect("label-price",
                               "entry-zone label names no range",
                               _text(o.get("source_obs_id"), 256))
                elif role == "2r":
                    pass  # label is " 2R ", checked vs signal
                elif not _nums or any(
                        abs(_n - _price(price)) > 0.06
                        for _n in _nums):
                    defect("label-price",
                           f"object {role!r} label "
                           f"{o.get('label')!r} does not name "
                           f"the price the object sits at",
                           _text(o.get("source_obs_id"), 256))
            if kind in ("fib-level", "ote-band", "swing-marker",
                        "structure-event", "marker",
                        "expected-path"):
                _lab = _text(o.get("label"), 512).strip()
                _lab_ok = (
                    bool(re.fullmatch(r"[0-2]\.\d{3}", _lab))
                    if kind == "fib-level" else
                    _lab == "OTE" if kind == "ote-band" else
                    _lab in ("H", "L", "HH", "LH", "HL", "LL",
                             "EH", "EL")
                    if kind == "swing-marker" else
                    _lab in ("break", "failed_break", "sweep",
                             "bos", "choch")
                    if kind == "structure-event" else
                    _lab in ("QM TOUCH", "FORMED", "FIRST TOUCH")
                    if kind == "marker" else
                    _lab == "EXPECTED")
                if not _lab_ok:
                    defect("label-price",
                           f"object {role!r} label "
                           f"{o.get('label')!r} is not a label "
                           "the collector emits for its kind",
                           _text(o.get("source_obs_id"), 256))
            if kind == "zone-band" and role == "zone":
                _nums = re.findall(
                    r"\d[\d,]*(?:\.\d+)?",
                    _text(o.get("label"), 512))
                if len(_nums) < 2:
                    defect("label-price",
                           "zone-band label names no range",
                           _text(o.get("source_obs_id"), 256))
            # A verdict word in a label is a claim no collector
            # label makes (chart8a).
            if re.search(r"\b(TAKE|LIVE|PASS)\b",
                         _text(o.get("label"), 512).upper()):
                defect("label-price",
                       f"object {role!r} label carries a "
                       f"verdict word the collector never emits",
                       _text(o.get("source_obs_id"), 256))
            # No lookahead: an object timestamped after the
            # record's as_of was drawn from the future.
            try:
                _asof_ts = _parse_iso_clock(record.get("as_of"))
                _obj_ts = _parse_iso_clock(o.get("ts"))
                if _asof_ts is None or _obj_ts is None:
                    raise ValueError("na ts")
                if _asof_ts.tzinfo is None:
                    _asof_ts = _asof_ts.tz_localize("UTC")
                if _obj_ts.tzinfo is None:
                    _obj_ts = _obj_ts.tz_localize("UTC")
                if _obj_ts > _asof_ts + pd.Timedelta(seconds=300):
                    defect("lookahead",
                           f"object {role!r} ts {o.get('ts')!r} "
                           f"is after the record as_of "
                           f"{record.get('as_of')!r}",
                           _text(o.get("source_obs_id"), 256))
            except (TypeError, ValueError, OverflowError):
                defect("corrupt-object",
                       f"object {role!r} ts/as_of is not a real "
                       f"timestamp",
                       _text(o.get("source_obs_id"), 256))
            _exact = (o.get("kind"), o.get("role"),
                      o.get("panel"), o.get("tf"), o.get("ts"),
                      _price(o.get("price")),
                      _text(o.get("label"), 512),
                      _text(o.get("source_obs_id"), 512),
                      o.get("source_kind"),
                      o.get("edge_label"))
            if _exact in _seen_exact:
                defect("duplicate-object",
                       f"object {role!r} on panel "
                       f"{o.get('panel')!r} is duplicated exactly",
                       _text(o.get("source_obs_id"), 256))
            _seen_exact.add(_exact)
            if role in _singleton or _target_role:
                _key = (o.get("panel"), role)
                if _key in _seen_single:
                    defect("duplicate-object",
                           f"singleton role {role!r} appears twice "
                           f"on panel {o.get('panel')!r}",
                           _text(o.get("source_obs_id"), 256))
                _seen_single.add(_key)
            if o.get("source_kind") == "signal" \
                    and _text(o.get("source_obs_id"), 256):
                _signal_ids.add(o["source_obs_id"])
        if len(_signal_ids) > 1:
            defect("inconsistent-source",
                   "signal-sourced objects name different signals: "
                   + ", ".join(sorted(_signal_ids)[:4]))
        for r in refused:
            if type(r) is not dict or set(r) != {
                    "kind", "role", "price", "reason"}:
                raise ValueError(
                    "record refused entry is corrupt")
        for r in refused:
            defect("refused-object",
                   f"{r.get('kind', '?')} "
                   f"{r.get('role', '?')} at "
                   f"{r.get('price', '?')}: {r.get('reason', '')}")
        # ---- stale levels + off-screen + unknown panel
        off_screen: set = set()
        for i, o in enumerate(objects):
            panel = panels.get(o.get("panel"))
            if panel is None:
                defect("unknown-panel",
                       f"object {o.get('role', '?')} on panel "
                       f"{o.get('panel', '?')}, which the record "
                       f"does not describe",
                       o.get("source_obs_id", ""))
                continue
            if not o.get("source_obs_id"):
                defect("missing-source",
                       f"{o.get('kind', '?')} "
                       f"{o.get('role', '?')} at "
                       f"{o.get('price', '?')} carries no source "
                       f"observation id — the chart plots it but "
                       f"nothing attests it",
                       o.get("role", ""))
            _sk = o.get("source_kind")
            _sid = o.get("source_obs_id")
            _role = o.get("role")
            if _sid:
                if _sk not in ("bar", "signal", "event",
                               "situation") \
                        or not isinstance(_sid, str) \
                        or not _sid.startswith(f"{_sk}:"):
                    defect("unverifiable-source",
                           f"object {_role!r} source kind {_sk!r} "
                           f"does not match source id {_sid!r}",
                           _text(_sid, 256))
                elif _sk == "signal":
                    _parts = _sid.split(":", 2)
                    _asof = _text(record.get("as_of"), 64)
                    if len(_parts) != 3 or not _parts[1] \
                            or not _parts[2] \
                            or (_asof and _parts[2] != _asof):
                        defect("unverifiable-source",
                               f"signal source {_sid!r} does not "
                               f"name this record's as_of",
                               _sid)
                elif _sk == "event":
                    _parts = _sid.split(":", 2)
                    _ep = None
                    if len(_parts) == 3 and _parts[1] in (
                            "fill", "sl", "partial", "exit"):
                        try:
                            _ep = _epoch(float(_parts[2]))
                        except (TypeError, ValueError):
                            _ep = None
                    if _ep is None or _parts[2] != f"{_ep:.3f}":
                        defect("unverifiable-source",
                               f"event source {_sid!r} is not a "
                               f"valid event observation id", _sid)
                    elif _event_roles.get(_role) != _parts[1]:
                        defect("unverifiable-source",
                               f"event-sourced object {_role!r} "
                               f"rides a {_parts[1]!r} event",
                               _sid)
                    elif _text(o.get("ts"), 64) \
                            and o["ts"] != _iso_from_epoch(_ep) \
                            and not _ts_within_ms(o["ts"], _ep):
                        defect("unverifiable-source",
                               f"event-sourced object {_role!r} "
                               f"ts {o['ts']!r} does not match its "
                               f"event source {_sid!r}", _sid)
                elif _sk == "situation" and not _sid[10:]:
                    defect("unverifiable-source",
                           "situation source names no situation",
                           _sid)
            if o.get("source_kind") == "bar":
                parsed = _parse_bar_obs(o.get("source_obs_id", ""))
                if parsed is None:
                    defect("unverifiable-source",
                           f"bar-sourced object "
                           f"{o.get('role', '?')} carries an "
                           f"unparsable source id "
                           f"{o.get('source_obs_id', '')}",
                           o.get("source_obs_id", ""))
                else:
                    tf, ts = parsed
                    try:
                        _ots = _parse_iso_clock(o.get("ts"))
                        if _ots is None:
                            raise ValueError("na ts")
                        if _ots.tzinfo is None:
                            _ots = _ots.tz_localize("UTC")
                        _sts = ts if ts.tzinfo is not None \
                            else ts.tz_localize("UTC")
                        if _ots != _sts:
                            defect("unverifiable-source",
                                   f"bar-sourced object "
                                   f"{o.get('role', '?')} ts "
                                   f"{o.get('ts')!r} does not "
                                   f"match its source bar "
                                   f"{ts.isoformat()}",
                                   o.get("source_obs_id", ""))
                    except (TypeError, ValueError,
                            OverflowError):
                        _ots = None  # corrupt ts defected above
                    frame = frames.get(tf)
                    if frame is None or not hasattr(frame, "index") \
                            or len(frame) == 0:
                        defect("unverifiable-source",
                               f"bar-sourced object "
                               f"{o.get('role', '?')} names TF {tf} "
                               f"but no {tf} frame was supplied",
                               o.get("source_obs_id", ""))
                    else:
                        try:
                            _idx = frame.index
                            _lo_ts, _hi_ts = _idx.min(), _idx.max()
                            _exact = ts in _idx
                        except Exception:
                            _exact = False
                            _lo_ts = _hi_ts = None
                        if _exact and o.get("kind") in (
                                "swing-marker", "session-range",
                                "structure-event"):
                            # The price must be one this bar (or,
                            # for a structure event, a bar up to
                            # it) actually printed.
                            try:
                                _pos = frame.index.get_loc(ts)
                            except (TypeError, ValueError,
                                    KeyError):
                                _pos = None
                            _price_v = _price(o.get("price"))
                            _ok = False
                            if type(_pos) is int \
                                    and _price_v is not None:
                                if o.get("kind") == \
                                        "swing-marker":
                                    _lab = _text(
                                        o.get("label"), 16).strip()
                                    _col = "high" if _lab in (
                                        "H", "HH", "LH", "EH") \
                                        else "low"
                                    _ok = _attained(
                                        frame.iloc[_pos:_pos + 1],
                                        _price_v) and abs(
                                        _price_v - float(
                                            frame[_col].iloc[_pos])
                                    ) <= max(1e-9, _price_v * 1e-12) \
                                        if list(frame.columns).count(
                                            _col) == 1 else False
                                elif o.get("kind") == \
                                        "session-range":
                                    _ok = _attained(
                                        frame.iloc[_pos:_pos + 1],
                                        _price_v)
                                else:
                                    _ok = _attained(
                                        frame.iloc[:_pos + 1],
                                        _price_v)
                            if not _ok:
                                defect(
                                    "unverifiable-source",
                                    f"bar-sourced object "
                                    f"{o.get('role', '?')} price "
                                    f"{o.get('price')!r} never "
                                    f"printed at its source bar",
                                    o.get("source_obs_id", ""))
                        if not _exact:
                            if _lo_ts is not None and not (
                                    _lo_ts <= ts <= _hi_ts):
                                defect("stale-level",
                                       f"{o.get('kind', '?')} "
                                       f"{o.get('role', '?')} at "
                                       f"{o.get('price', '?')}: source bar "
                                       f"{ts.isoformat()} is outside the "
                                       f"{tf} owned frame "
                                       f"{_lo_ts} .. {_hi_ts}",
                                       o.get("source_obs_id", ""))
                            else:
                                defect("unverifiable-source",
                                       f"bar-sourced object "
                                       f"{o.get('role', '?')} names "
                                       f"{ts.isoformat()}, which is "
                                       f"not a bar in the {tf} frame",
                                       o.get("source_obs_id", ""))
            price = _price(o.get("price"))
            if price is not None:
                lo, hi = panel["ylim"]
                if price < lo - 1e-9 or price > hi + 1e-9:
                    off_screen.add(i)
                    defect("off-screen",
                           f"{o.get('kind', '?')} "
                           f"{o.get('role', '?')} at {price} sits "
                           f"outside the {o.get('panel', '?')} "
                           f"panel ylim [{lo:.1f}, {hi:.1f}] — "
                           f"drawn, clipped, never admitted",
                           o.get("source_obs_id", ""))
        # ---- overlapping labels, per panel, replayed through the
        # engine's own de-collision on the recorded geometry.
        for role, panel in panels.items():
            lo, hi = panel["ylim"]
            height = float(panel["height_px"])
            span = hi - lo
            if span <= 0 or height <= 0:
                continue
            members = [(i, o) for i, o in enumerate(objects)
                       if o.get("panel") == role
                       and o.get("edge_label") is True
                       and _price(o.get("price")) is not None
                       and i not in off_screen]
            if len(members) < 2:
                continue
            orig = [((_price(o["price"]) - lo) / span) * height
                    for _i, o in members]
            adj = decollide_label_ys(
                orig, min_gap=MIN_LABEL_GAP_PX,
                top=height - 4.0, bottom=4.0)
            bottom, top = 4.0, height - 4.0
            bad = []
            for (i, o), a_px in zip(members, adj):
                if a_px < bottom - 1e-9 or a_px > top + 1e-9:
                    bad.append((o, a_px))
            if bad:
                names = ", ".join(
                    f"'{_text(o.get('label'), 512).strip() or o.get('role', '?')}'"
                    f" at {a:.1f}px" for o, a in bad)
                defect("overlapping-labels",
                       f"{role} panel: the label stack cannot fit "
                       f"in {height:.0f}px — {names} fall outside "
                       f"the axis [{bottom:.0f}, {top:.0f}]px after "
                       f"de-collision")
                continue
            order = sorted(range(len(members)),
                           key=lambda k: adj[k])
            for a, b in pairwise(order):
                if adj[b] - adj[a] < MIN_LABEL_GAP_PX - 1e-9:
                    oa, ob = members[a][1], members[b][1]
                    defect("overlapping-labels",
                           f"{role} panel: labels "
                           f"'{_text(oa.get('label'), 512).strip() or oa.get('role', '?')}'"
                           f" and "
                           f"'{_text(ob.get('label'), 512).strip() or ob.get('role', '?')}'"
                           f" sit {adj[b] - adj[a]:.1f}px apart "
                           f"after de-collision — under the "
                           f"{MIN_LABEL_GAP_PX:.0f}px minimum")
                    break
        # ---- signal mismatch (one tick)
        if type(signal) is not dict or not signal:
            # No signal to check against is not a pass: the
            # trade levels would be unattested fabrications.
            defect("signal-mismatch",
                   "no signal supplied — trade levels cannot be "
                   "checked against the signal they claim")
        if type(signal) is dict and signal:
            tol = SIGNAL_MISMATCH_TOL + 1e-9
            by_role = {}
            for o in objects:
                if o.get("panel") == "trade":
                    by_role.setdefault(o.get("role"), o)

            def _sig_price(key, *aliases):
                for k in (key,) + aliases:
                    if k in signal and signal[k] is not None:
                        v = _price(signal[k])
                        if v is None:
                            defect("signal-mismatch",
                                   f"{key}: signal value "
                                   f"{signal[k]!r} is not a usable "
                                   f"price — the chart cannot be "
                                   f"checked against it")
                        return v
                return None

            # A partial signal attests nothing: entry, stop,
            # direction and targets are the signal's geometry,
            # and a chart checked against half of it passes
            # fabricated levels on the unchecked half.
            for _req in ("entry", "stop", "direction",
                         "targets"):
                if _req not in signal or signal[_req] is None:
                    defect("signal-mismatch",
                           f"{_req}: signal does not carry it — "
                           f"the chart cannot be checked")
            entry = _sig_price("entry")
            stop = _sig_price("stop")
            fill_sig = _sig_price("fill_price", "fill")
            broker_sig = _sig_price("broker_stop")
            exit_sig = _sig_price("exit_price", "exit")
            direction = _direction(signal.get("direction"))
            if "direction" in signal \
                    and signal["direction"] is not None \
                    and direction == 0:
                defect("signal-mismatch",
                       f"direction: signal value "
                       f"{signal['direction']!r} is not an "
                       f"exact +/-1 direction")
            if entry is not None and stop is not None \
                    and direction in (1, -1) \
                    and (stop - entry) * direction >= 0:
                defect("signal-mismatch",
                       f"stop {stop:.2f} is not on the loss side "
                       f"of entry {entry:.2f} for direction "
                       f"{direction:+d}")
            if entry is not None and stop is not None \
                    and direction in (1, -1) \
                    and abs(entry - stop) <= SIGNAL_MISMATCH_TOL:
                # epsilon risk (stop a microtick from entry,
                # both labels printing the same price) minted
                # a PASS for a trade with no loss distance the
                # chart can even name (chart7a)
                defect("signal-mismatch",
                       f"stop {stop:.6g} is within one tick of "
                       f"entry {entry:.6g} — epsilon risk is "
                       f"not a trade geometry")
            _targets_raw = signal.get("targets")
            targets = []
            if _targets_raw is not None:
                _targets_raw = list(_targets_raw[:10001]) \
                    if type(_targets_raw) in (list, tuple) \
                    else _targets_raw
                if type(_targets_raw) not in (list, tuple) \
                        or len(_targets_raw) > 10000:
                    defect("signal-mismatch",
                           "targets: signal targets are not a "
                           "bounded list of prices")
                else:
                    for _t in _targets_raw:
                        _v = _price(_t)
                        if _v is None:
                            defect("signal-mismatch",
                                   f"targets: signal target "
                                   f"{_t!r} is not a usable price")
                        else:
                            targets.append(_v)
            shown, _total = chart_targets(
                targets, entry=entry, direction=direction)
            if entry is not None:
                for _rank, _t in shown:
                    if abs(_t - entry) <= SIGNAL_MISMATCH_TOL:
                        defect("signal-mismatch",
                               f"target-{_rank} {_t:.6g} is "
                               f"within one tick of entry "
                               f"{entry:.6g} — epsilon reward "
                               f"is not a trade geometry")
            shown_ranks = {rank: t for rank, t in shown}

            def _check(role, expected, what):
                o = by_role.get(role)
                if expected is None:
                    return o
                if o is None:
                    defect("signal-mismatch",
                           f"{what}: chart shows no such level, "
                           f"signal says {expected:.2f}")
                elif _price(o.get("price")) is None or abs(
                        _price(o["price"]) - expected) > tol:
                    defect("signal-mismatch",
                           f"{what}: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{expected:.2f}")
                return o

            if entry is not None:
                e = by_role.get("entry")
                if e is not None:
                    if _price(e.get("price")) is None or abs(
                            _price(e["price"]) - entry) > tol:
                        defect("signal-mismatch",
                               f"entry: chart shows "
                               f"{e.get('price')!r}, signal "
                               f"says {entry:.2f}")
                else:
                    # a fill line does not substitute for the
                    # entry level the signal claims (chart8a)
                    defect("signal-mismatch",
                           "entry: chart shows no entry level, "
                           "signal says "
                           f"{entry:.2f}")
            if stop is not None:
                _check("stop", stop, "stop")
            for rank, t in shown:
                _check(f"target-{rank}", t, f"target-{rank}")
            # Extra / wrong-side / ladder-capped-out targets and
            # refs on any panel are fabricated planned levels.
            for o in objects:
                role = o.get("role")
                if not isinstance(role, str) \
                        or not role.startswith("target-"):
                    continue
                core = role[7:-4] if role.endswith("-ref") \
                    else role[7:]
                if not core.isdigit() \
                        or int(core) not in shown_ranks:
                    defect("signal-mismatch",
                           f"{role}: chart shows a planned target "
                           f"the signal ladder does not show "
                           f"(wrong side, beyond the ladder cap, "
                           f"or not in the signal)",
                           _text(o.get("source_obs_id"), 256))
                elif _price(o.get("price")) is None or abs(
                        _price(o["price"])
                        - shown_ranks[int(core)]) > tol:
                    defect("signal-mismatch",
                           f"{role}: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{shown_ranks[int(core)]:.2f}",
                           _text(o.get("source_obs_id"), 256))
            # Entry/stop refs on other panels match too.
            for o in objects:
                if o.get("role") == "entry-ref" \
                        and entry is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - entry) > tol):
                    defect("signal-mismatch",
                           f"entry-ref: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{entry:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "stop-ref" \
                        and stop is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - stop) > tol):
                    defect("signal-mismatch",
                           f"stop-ref: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{stop:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "fill" \
                        and fill_sig is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - fill_sig) > tol):
                    defect("signal-mismatch",
                           f"fill: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{fill_sig:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") in ("broker-stop",
                                     "broker-stop-now") \
                        and broker_sig is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - broker_sig)
                            > tol):
                    defect("signal-mismatch",
                           f"broker-stop: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{broker_sig:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "exit" \
                        and exit_sig is not None and (
                            _price(o.get("price")) is None or abs(
                                _price(o["price"]) - exit_sig)
                            > tol):
                    defect("signal-mismatch",
                           f"exit: chart shows "
                           f"{o.get('price')!r}, signal says "
                           f"{exit_sig:.2f}",
                           _text(o.get("source_obs_id"), 256))
                if o.get("role") == "entry-zone" and type(
                        signal.get("entry_zone")) in (list, tuple):
                    _ez = signal["entry_zone"]
                    _za = _price(_ez[0]) if len(_ez) >= 2 else None
                    _zb = _price(_ez[1]) if len(_ez) >= 2 else None
                    if _za is None or _zb is None or _za == _zb \
                            or _price(o.get("price")) is None \
                            or abs(_price(o["price"])
                                   - 0.5 * (_za + _zb)) > tol:
                        defect("signal-mismatch",
                               "entry-zone: chart zone does not "
                               "match the signal zone",
                               _text(o.get("source_obs_id"), 256))
                if o.get("role") == "2r":
                    if entry is None or stop is None \
                            or direction not in (1, -1):
                        defect("signal-mismatch",
                               "2r: chart shows a 2R level with "
                               "no exact direction/entry/stop to "
                               "derive it from",
                               _text(o.get("source_obs_id"), 256))
                    else:
                        _2r = entry + direction * 2.0 * abs(
                            entry - stop)
                        if _price(o.get("price")) is None or abs(
                                _price(o["price"]) - _2r) > tol:
                            defect("signal-mismatch",
                                   f"2r: chart shows "
                                   f"{o.get('price')!r}, derived "
                                   f"2R is {_2r:.2f}",
                                   _text(o.get("source_obs_id"),
                                         256))
    except Exception as exc:
        # cannot be checked is REJECTED, never an exception into
        # the chart path
        defects.append({"kind": "unverifiable-record",
                        "detail": _text(
                            f"review failed: {exc}", 512)})
    if defects:
        return {"verdict": "REJECT", "defects": defects}
    return {"verdict": "PASS", "defects": []}


# ------------------------------------------------------- PNG helpers
def stamp_chart_png(png: bytes, record: dict,
                    _restore14=None) -> bytes:
    """Stamp the artifact record into a PNG's tEXt metadata:
    Chart-Record (the record hash), Chart-Commit and Chart-Run
    (P0 provenance).  The stamp is the chart's own claim about
    itself; the sidecar JSON carries the full record."""
    (_restore14 or _restore14_canonical)()
    if type(record) is not dict:
        record = {}
    prov = record.get("provenance")
    if type(prov) is not dict:
        prov = {}
    _sha = record.get("record_sha")
    def _stamp_id(v, pattern):
        # provenance ids only, in the shapes the runner mints
        # (commit hex, run uuid-hex): an arbitrary token-shaped
        # string in commit/run_id is a secret riding PNG
        # metadata that leaves with every forwarded chart
        t = _text(v, 128)
        return t if re.fullmatch(pattern, t) else ""
    stamps = {
        "Chart-Record": _sha if type(_sha) is str
        and re.fullmatch(r"[0-9a-f]{64}", _sha) else "",
        "Chart-Commit": _stamp_id(
            prov.get("commit"), r"[0-9a-f]{7,64}"),
        "Chart-Run": _stamp_id(
            prov.get("run_id"),
            r"[0-9a-f]{8,64}|[0-9a-f]{8}-[0-9a-f]{4}-"
            r"[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    }
    return stamp_png_text(png, stamps)


def png_pixel_diff(a: bytes, b: bytes) -> dict:
    """Pixel difference between two PNGs, decoded to RGB arrays.

    ``mean_abs`` is the mean absolute per-channel difference
    (0-255); ``max_abs`` the largest single-channel difference;
    ``changed_frac`` the fraction of pixels with any channel
    differing by more than 10.  Raises ValueError on a size or
    mode mismatch — a shape change is a render change, not a
    small diff."""
    import matplotlib.image as mpimg

    if type(a) not in (bytes, bytearray) \
            or type(b) not in (bytes, bytearray) \
            or not a or not b \
            or len(a) > 64_000_000 or len(b) > 64_000_000 \
            or not _complete_png(bytes(a)) \
            or not _complete_png(bytes(b)):
        raise ValueError("not a readable PNG: junk, truncated, "
                         "or oversize input")
    for _png in (a, b):
        # Dimensions from the IHDR header BEFORE decoding: a
        # small compressed PNG can expand to gigapixels, and
        # the post-decode size check runs too late to bound it.
        if len(_png) < 33 or _png[:8] != b"\x89PNG\r\n\x1a\n" \
                or _png[12:16] != b"IHDR":
            raise ValueError("not a readable PNG: bad signature")
        _w = int.from_bytes(_png[16:20], "big")
        _h = int.from_bytes(_png[20:24], "big")
        if _w == 0 or _h == 0 or _w * _h > 12_000_000:
            raise ValueError(
                f"PNG dimensions are not usable: {_w}x{_h}")
    try:
        arr_a = mpimg.imread(io.BytesIO(a))
        arr_b = mpimg.imread(io.BytesIO(b))
    except Exception as exc:
        raise ValueError(f"not a readable PNG: {exc}") from exc
    if arr_a.shape != arr_b.shape:
        raise ValueError(
            f"PNG shape mismatch: {arr_a.shape} vs {arr_b.shape}")
    if arr_a.ndim not in (2, 3) or arr_a.size == 0 \
            or arr_a.size > 100_000_000:
        raise ValueError(f"PNG shape is not usable: {arr_a.shape}")
    # alpha is a channel: a fully transparent forgery with the
    # same RGB is not the same chart
    # chunked float32: a whole-frame float64 diff of a
    # 12M-pixel forgery allocated gigabytes (chart8a)
    flat_a = arr_a.reshape(-1, arr_a.shape[2]) \
        if arr_a.ndim == 3 else arr_a.reshape(-1, 1)
    flat_b = arr_b.reshape(-1, arr_b.shape[2]) \
        if arr_b.ndim == 3 else arr_b.reshape(-1, 1)
    total = 0.0
    peak = 0.0
    changed = 0
    for start in range(0, len(flat_a), 262144):
        diff = np.abs(
            flat_a[start:start + 262144].astype(np.float32)
            - flat_b[start:start + 262144].astype(
                np.float32)) * 255.0
        total += float(diff.sum(dtype=np.float64))
        peak = max(peak, float(diff.max()))
        changed += int((diff.max(axis=1) > 10).sum())
    return {
        "mean_abs": total / flat_a.size,
        "max_abs": peak,
        "changed_frac": changed / len(flat_a),
        "shape": list(arr_a.shape),
    }


def read_chart_stamps(png: bytes,
                      _restore14=None) -> dict:
    """The Chart-* tEXt stamps carried by a stamped PNG."""
    (_restore14 or _restore14_canonical)()
    text = read_png_text(png)
    return {k: v for k, v in text.items()
            if k.startswith("Chart-")
            and all(32 <= ord(c) < 127 for c in k)}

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

for _fn14 in (collect_chart_objects, build_artifact_record,
              review_chart):
    _fn14.__kwdefaults__ = {
        **(_fn14.__kwdefaults__ or {}),
        "_restore14": _restore14_canonical}
for _fn14 in (stamp_chart_png, read_chart_stamps):
    _fn14.__defaults__ = (_restore14_canonical,)
_CANONICAL14_FUNCS.update({
    _name: (_value, _value.__code__,
            _value.__defaults__, _value.__kwdefaults__)
    for _name, _value in list(globals().items())
    if callable(_value) and hasattr(_value, "__code__")
    and getattr(_value, "__module__", None) == __name__})
