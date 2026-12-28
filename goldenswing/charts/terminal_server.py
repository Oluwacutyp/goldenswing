"""Interactive terminal server: the engine serves its own live view.

Stdlib only (``http.server.ThreadingHTTPServer``) — no new dependency
for a read-only page. The server is transport only: every fact comes
from the provider (the runner's live stack + latest-signal studies +
calendar read). The server never decides, never orders, never holds
market state of its own.

Routes (GET only — read-only is enforced, not promised):

- ``GET /`` — the terminal page (``charts.terminal``).
- ``GET /api/frames?tf=M5`` — capped bars + session spans + studies
  as data for one timeframe. ``&before=ISO`` returns the bars up
  to that time (historical navigation); the structure payload is
  always measured on the returned bars, so a historical view shows
  only what was knowable then. The payload also carries the
  workspace structure (swings, breaks, liquidity sweeps, FVGs,
  named session levels, session range, volatility regime, the
  expected path to the session target) and a ``missing`` list for
  anything that could not be measured.
  ``&overlays=`` selects which structure groups ride along:
  comma-separated names, or ``all`` for the full measured
  structure. With no ``overlays`` the payload carries only the
  clean default — session levels, session range, expected path —
  the owner's reference set (clean chart: candles, named levels,
  Friday range band, one path to the target, nothing else).
  Unknown names answer 400.
- ``GET /evidence`` — the per-playbook evidence map +
  census vote/recorded-only states (``charts.evidence_surface``).
- ``GET /api/mtf`` — each timeframe's measured state, from its own
  bars: trend from its own swings, volatility regime from its own
  ATR, range position from its own prior session range.
- ``GET /api/status`` — server time, market-open per the engine
  calendar, and per-timeframe last-bar age + stale flags.
- ``GET /api/divergences`` — active broker/journal divergences from
  the real journal (only when the provider wires the hook; else
  404). Empty list means none — the page shows no banner.
- ``POST /api/divergences/resolve`` — clear one divergence with
  provenance + idempotency (``live.divergence_api``), token-auth'd,
  only when the provider wires the hook; else 405. This is the one
  write the terminal allows: it appends a clearance record to the
  journal. It cannot place, modify, or close an order.

Anything else: POST/PUT/DELETE/PATCH answer 405, unknown paths 404,
unknown timeframes 400. There is no order or command endpoint
anywhere in this module — a client cannot trade through it. A
provider without the divergence hook keeps the terminal fully
read-only, exactly as before.

Provider protocol (duck-typed, implemented by the runner):

- ``frames(tf)`` -> frame with a DatetimeIndex and OHLC columns,
  or None when the stack has no bars for that timeframe.
- ``studies()`` -> dict (``signal``, ``signal_time``, ``zone``,
  ``nearby``, ``fib``) from the latest signal, or None when no
  signal has been charted yet.
- ``status()`` -> dict (``server_time`` ISO, ``market_open`` bool,
  ``tfs`` mapping tf -> ``last_bar`` ISO or None).
- Optional ``divergences()`` -> list of active-divergence rows and
  ``divergence_resolve(headers, body)`` -> (http_status, dict):
  the divergence dashboard hook (the runner wires both; absent =
  read-only terminal, resolve answers 405).

Freshness rule (mirrors /status semantics): a timeframe is stale
iff the market is open AND its last closed bar is older than twice
its interval. Market closed reads CLOSED, never stale — closed is
not a breach.
"""
from __future__ import annotations

import array
import base64
import binascii
import html
import ipaddress
import json
import math
import numbers
import re
import socket
import time
import unicodedata
from collections import ChainMap, UserDict, deque
from collections.abc import Generator, Iterator
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice, pairwise
from threading import BoundedSemaphore, Lock, Thread
from types import MappingProxyType
from urllib.parse import parse_qs, unquote, urlparse

from ..reader import session_timeframes as sessions
from ._seam16 import any16 as _seam16_any
from ._seam16 import forged_key16 as _seam16_forged_key
from ._seam16 import scrub16 as _seam16_scrub
from .safe_json import (
    clean_bar_rows,
    dumps_strict,
    exact_number,
    is_secret_key,
    redact_secret_text,
)
from .structure import measure_workspace, mtf_state
from .terminal import build_terminal_page, claim_instrument

# Frozen vocabularies (web12a): a provider/hook callback
# clearing or rebinding a module vocabulary mid-request
# forged the clean/resolved verdict it was judged by.
TF_INTERVALS = MappingProxyType(
    {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
     "H1": 3600, "H4": 14400, "D1": 86400})
TF_ORDER = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
_BARS_CAP = 500

# The clean default (owner correction 2026-11-23): the reference
# chart shows candles, named session levels, the Friday range band
# and the expected path — nothing else. Every other group stays
# measurable and available behind its toggle; the default payload
# simply does not carry it until asked for.
DEFAULT_OVERLAYS = ("session_levels", "session_range", "expected_path")
ALL_OVERLAYS = ("session_levels", "session_range", "expected_path",
                "swings", "breaks", "liquidity", "fvgs", "volatility")


def _stored_str(value, cap=None):
    """The stored text of a str (subclass claims never read).

    A str subclass overriding __getitem__/__iter__ claimed a
    secret many times the cap while storing "ok": every text
    seam reads the stored characters, capped, as a plain str."""
    if not isinstance(value, str):
        return None
    return str.__getitem__(value, slice(None, cap))


def _dict_get(mapping, key, default=None):
    """Stored dict value: a subclass get() flipping between the
    check and the use (TOCTOU) must not change the answer."""
    if isinstance(mapping, dict):
        return dict.get(mapping, key, default)
    items = _mapping_items(mapping, 10001)
    if items is None:
        return default
    for stored_key, value in items:
        if stored_key is key or (
                type(stored_key) is str and stored_key == key):
            return value
    return default

_DICT_VIEWS = (type({}.keys()), type({}.values()),
               type({}.items()))


def _is_mapping(value) -> bool:
    return isinstance(value, (dict, UserDict, ChainMap,
                              MappingProxyType))


def _mapping_items(value, cap):
    """Stored items of a mapping dress (web14a): UserDict/
    ChainMap/mappingproxy dissent was unread whole beside
    dict support.  ChainMap scans EVERY map (hidden
    dissent behind the first map's claim); stored data
    only, subclass descriptors never read."""
    try:
        if isinstance(value, dict):
            return list(islice(dict.items(value), cap))
        if isinstance(value, UserDict):
            data = vars(value).get("data")
            if isinstance(data, dict):
                return list(islice(dict.items(data), cap))
            return None
        if isinstance(value, ChainMap):
            maps = vars(value).get("maps")
            if not isinstance(maps, (list, tuple)):
                return None
            out = []
            for mapping in maps:
                items = _mapping_items(mapping, cap)
                if items is None:
                    return None
                out.extend(items)
                if len(out) >= cap:
                    return out[:cap]
            return out
        if isinstance(value, MappingProxyType):
            return list(islice(value.items(), cap))
    except Exception:  # noqa: BLE001 — lying mapping
        return None
    return None


def _bytes_text(value):
    """Decoded bytes dress (web14a) or None."""
    try:
        if isinstance(value, (bytes, bytearray)):
            raw = bytes(value)
        elif isinstance(value, memoryview) or (
                isinstance(value, array.array)
                and value.typecode in ("b", "B")):
            raw = value.tobytes()
        else:
            return None
    except Exception:  # noqa: BLE001 — lying buffer
        return None
    if len(raw) > 8192:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _is_numpy_array(value) -> bool:
    import sys as _sys
    numpy = _sys.modules.get("numpy")
    return numpy is not None and isinstance(
        value, numpy.ndarray)


def _set_sort_key(value):
    """Deterministic set order without invoking a lying
    __repr__ callback (web14a): plain scalars by repr,
    containers by identity."""
    if type(value) in (str, int, float, bool, type(None)):
        return (type(value).__name__, repr(value))
    return (type(value).__name__, str(id(value)))



def _seq_snapshot(value, cap):
    """First ``cap`` stored items of a list/tuple as a plain list,
    or None. Subclass __iter__/__len__ claims are never read."""
    if isinstance(value, list):
        return list.__getitem__(value, slice(None, cap))
    if isinstance(value, tuple):
        return list(tuple.__getitem__(value, slice(None, cap)))
    return None


def _seq_scan(value, cap):
    """First ``cap`` items of a list/tuple/set/generator, or None.

    A generator/set group read as empty (web11a): provider
    dissent in an unlisted container shape silently became
    "no swings / no levels".  Consume bounded — a hostile
    generator gets ``cap`` pulls, never the thread — and a
    set is read in repr order so the render is deterministic.
    Arbitrary iterables stay refused: their __iter__ is a
    callback claim, not stored items."""
    snap = _seq_snapshot(value, cap)
    if snap is not None:
        return snap
    if isinstance(value, (set, frozenset)):
        try:
            return sorted(value, key=_set_sort_key)[:cap]
        except Exception:  # noqa: BLE001 — mutated set
            return None
    if isinstance(value, (deque, range) + _DICT_VIEWS):
        # Container dress (web14a): deque/dict-view/range
        # groups read as empty beside list support.
        try:
            return list(islice(value, cap))
        except Exception:  # noqa: BLE001 — mutated view
            return None
    if isinstance(value, array.array):
        return list(islice(value, cap))
    if _is_numpy_array(value):
        try:
            return list(islice(value.flat, cap))
        except Exception:  # noqa: BLE001 — lying array
            return None
    if isinstance(value, (Generator, Iterator)):
        # Iterator dress (web13a): iter()/map()/zip() dissent
        # was unread whole beside list/generator support.
        # Consumption is a callback (web14a): a generator
        # rebinding module code mid-scan forged the verdict
        # it was judged by, so it runs guarded.
        try:
            return _guarded_call(
                lambda: list(islice(value, cap)))
        except Exception:  # noqa: BLE001 — dying iterator
            return None
    if _is_mapping(value):
        # Dict-nested dress (web12a): {"0": row, "1": row},
        # {"rows": [...]} and {"a": row, "b": row} dissent
        # read as empty beside list support.  Stored items
        # only, bounded; a plain mapping of scalars (an
        # overlays {"swings": True} claim) stays refused.
        items = _mapping_items(value, cap + 1)
        if items is None:
            return None
        if len(items) > cap:
            return [v for _k, v in items[:cap]]
        keys = [_stored_str(k, 64) for k, _v in items]
        if items and all(k is not None and k.isdigit()
                         for k in keys):
            return [v for _k, v in sorted(
                items, key=lambda kv: int(
                    _stored_str(kv[0], 64)))][:cap]
        if len(items) == 1:
            nested = _seq_scan(items[0][1], cap)
            if nested is not None:
                return nested
        if items and all(isinstance(v, (dict, list, tuple))
                         for _k, v in items):
            return [v for _k, v in items][:cap]
    return None


def _stored_len(value):
    if isinstance(value, list):
        return list.__len__(value)
    if isinstance(value, tuple):
        return tuple.__len__(value)
    return 0


def _stored_int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int.__int__(value)


def _finite_num(value):
    return exact_number(value)


# Confusable fold (web13a): Armenian/Cherokee/Canadian/
# Cyrillic/Greek/accented/fullwidth, invisible VS/tag/bidi/
# ZWSP and leet/separator dress named the same authority,
# verdict and credential in other glyphs.  Detection folds
# to ASCII; rendered honest text is never rewritten by it.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u0433": "r", "\u0434": "d",
    "\u0437": "3", "\u043b": "n", "\u043f": "n",
    "\u0444": "o", "\u0446": "u", "\u0447": "4",
    "\u0448": "w", "\u0449": "w", "\u044a": "b",
    "\u044b": "b", "\u044c": "b", "\u044d": "e",
    "\u044e": "io", "\u044f": "r", "\u0454": "e",
    "\u0457": "i", "\u0491": "r", "\u04d9": "e",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c5": "u",
    "\u03c7": "x", "\u03c9": "w", "\u03b2": "b",
    "\u03b3": "r", "\u03b4": "d", "\u03b7": "n",
    "\u03bb": "a", "\u03bc": "u", "\u03c0": "n",
    "\u03c3": "o", "\u03c6": "o", "\u03c8": "y",
    "\u0578": "n", "\u0585": "o", "\u0561": "a",
    "\u0565": "e", "\u056b": "i", "\u057d": "u",
    "\u0579": "g", "\u057a": "p", "\u057e": "v",
    "\u057f": "t", "\u0580": "r", "\u0581": "g",
    "\u0582": "i", "\u0583": "f", "\u0584": "f",
    "\u13aa": "a", "\u13ac": "e", "\u13a0": "d",
    "\u13bb": "h", "\u13c0": "g", "\u13c1": "g",
    "\u13c2": "c", "\u13c3": "c", "\u13c4": "t",
    "\u13cf": "b", "\u13d2": "r", "\u13d4": "s",
    "\u13d9": "y", "\u13da": "s", "\u13de": "l",
    "\u13df": "c", "\u13e2": "r", "\u13e6": "k",
    "\u13eb": "w", "\u13ec": "w", "\u13f2": "w",
    "\u140a": "d", "\u1405": "o", "\u1408": "o",
}
# Small-caps/regional/squared/modifier/turned/IPA and
# Latin-extended dress (web14a) named the same authority,
# verdict and credential in other glyphs.
_CONFUSABLES.update({
    **{chr(0x1F1E6 + i): c for i, c in enumerate(
        "abcdefghijklmnopqrstuvwxyz")},
    **{chr(0x1F130 + i): c for i, c in enumerate(
        "abcdefghijklmnopqrstuvwxyz")},
    **{chr(0x1F170 + i): c for i, c in enumerate(
        "abcdefghijklmnopqrstuvwxyz")},
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\ua7af": "q", "\u0280": "r",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z", "\u1d43": "a", "\u1d47": "b",
    "\u1d9c": "c", "\u1d48": "d", "\u1d49": "e",
    "\u1da0": "f", "\u1d4d": "g", "\u02b0": "h",
    "\u2071": "i", "\u02b2": "j", "\u1d4f": "k",
    "\u02e1": "l", "\u1d50": "m", "\u207f": "n",
    "\u1d52": "o", "\u1d56": "p", "\u02b3": "r",
    "\u02e2": "s", "\u1d57": "t", "\u1d58": "u",
    "\u1d5b": "v", "\u02b7": "w", "\u02e3": "x",
    "\u02b8": "y", "\u1dbb": "z", "\u0250": "a",
    "\u0259": "e", "\u0258": "e", "\u025b": "e",
    "\u0254": "o", "\u028c": "v", "\u026f": "m",
    "\u0252": "o", "\u0287": "t", "\u029e": "k",
    "\u028d": "w", "\u028e": "y", "\u0183": "b",
    "\u0185": "b", "\u0253": "b", "\u0257": "d",
    "\u0260": "g", "\u0266": "h", "\u0268": "i",
    "\u0289": "u", "\u0275": "o", "\u0276": "oe",
    "\u0277": "o", "\u028a": "u", "\u028b": "v",
    "\u0264": "o", "\u0263": "r", "\u0251": "a",
    "\u0282": "s", "\u0290": "z", "\u0291": "z",
    "\u0255": "c", "\u029d": "j", "\u025f": "j",
    "\u0272": "n", "\u014b": "n", "\u0273": "n",
    "\u029b": "b", "\u00df": "ss", "\u00e6": "ae",
    "\u0153": "oe", "\u00f8": "o", "\u0111": "d",
    "\u0142": "l", "\u00fe": "th", "\u00f0": "d",
    "\u0131": "i", "\u017f": "s", "\u0192": "f",
    "\u0127": "h", "\u0167": "t", "\u024d": "r",
    "\u0180": "b", "\u0188": "c", "\u018c": "d",
    "\u018e": "e", "\u0190": "e", "\u0191": "f",
    "\u0193": "g", "\u0194": "r", "\u0196": "i",
    "\u0197": "i", "\u0198": "k", "\u019a": "l",
    "\u019c": "m", "\u019d": "n", "\u019f": "o",
    "\u01a0": "o", "\u01a2": "oi", "\u01a4": "p",
    "\u01a6": "r", "\u01a7": "s", "\u01a9": "sh",
    "\u01ab": "t", "\u01ac": "t", "\u01ad": "t",
    "\u01ae": "t", "\u01af": "u", "\u01b1": "u",
    "\u01b2": "v", "\u01b3": "y", "\u01b4": "y",
    "\u01b5": "z", "\u01b6": "z", "\u01b7": "zh",
    "\u01bf": "w", "\u20ac": "e", "\u00a3": "l",
    "\u00a5": "y", "\u00a2": "c", "\u00a7": "s",
    "\u00a9": "c", "\u00ae": "r",
})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "8": "b", "@": "a", "$": "s"})


def _fold_text(text) -> str:
    stored = _stored_str(text, 8192)
    if stored is None:
        return ""
    norm = unicodedata.normalize("NFKC", stored).casefold()
    norm = unicodedata.normalize("NFKD", norm)
    out = []
    for char in norm:
        if unicodedata.category(char) in (
                "Cf", "Zl", "Zp", "Mn", "Me") \
                or 0xFE00 <= ord(char) <= 0xFE0F \
                or 0xE0000 <= ord(char) <= 0xE01EF \
                or ord(char) in (0x00AD, 0x034F):
            continue
        out.append(_CONFUSABLES.get(char, char))
    folded = "".join(out).translate(_LEET)
    folded = re.sub(r"(?<=[a-z])!(?=[a-z])", "i", folded)
    folded = re.sub(r"(?<=[a-z])\|(?=[a-z])", "l", folded)
    return re.sub(r"(?<=[a-z])\+(?=[a-z])", "t", folded)


_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "/": " ",
    "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9"}


def _printable_text(raw):
    try:
        text = raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        return None
    return text if text and text.isprintable() else None


# NATO/braille dress (web15a): alfa/whisky spellings (and
# alpha/whiskey variants) and separated braille named the
# dissent in letters no earlier decoder read.
_NATO_WORDS = {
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
_BRAILLE_LETTERS = {
    chr(0x2800 + offset): letter
    for letter, offset in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_BRAILLE_LETTERS[chr(0x2800)] = " "


def _nato_braille_decodes(text):
    """NATO-word and separated-braille runs decoded (web15a),
    replaced in place so a dressed secret label keeps its
    value beside it for the redaction judge."""
    out = []
    lowered = re.sub(r"\bx[-\s]ray\b", "xray",
                     text.casefold())
    words = [(m.group(0), m.start(), m.end())
             for m in re.finditer(r"[a-z]+|/", lowered)]
    run = []
    runs = []
    for word, start, end in words + [("", -1, -1)]:
        if word in _NATO_WORDS or word == "/":
            run.append((word, start, end))
        else:
            if sum(1 for w, _s, _e in run
                   if w in _NATO_WORDS) >= 4:
                runs.append(run)
            run = []
    for run in runs:
        decoded = "".join(
            " " if w == "/" else _NATO_WORDS[w]
            for w, _s, _e in run).strip()
        if decoded:
            out.append(decoded)
            out.append(lowered[:run[0][1]] + decoded
                       + lowered[run[-1][2]:])
    for match in re.finditer(
            r"[\u2800-\u28ff](?:[ ._/|:;\-]*"
            r"[\u2800-\u28ff]){3,}", text):
        decoded = "".join(
            _BRAILLE_LETTERS.get(c, "")
            for c in match.group(0)
            if c in _BRAILLE_LETTERS).strip()
        if len(decoded.replace(" ", "")) >= 4:
            out.append(decoded)
            out.append(text[:match.start()] + decoded
                       + text[match.end():])
    return out


def _seam_candidates(token):
    """Seam-chunked dress joined at the seams only (web16a):
    base85/ascii85/uu alphabets contain the _ . / : ; |
    separators themselves, so stripping every separator
    corrupted the payload; the inserted seams sit at a
    fixed chunk width and only those come out."""
    out = []
    for width in (3, 4, 5, 8):
        if len(token) <= width + 1:
            continue
        sep = token[width]
        if sep not in "_./:;|":
            continue
        seams = list(range(width, len(token), width + 1))
        if seams and all(token[i] == sep for i in seams) \
                and len(token) - seams[-1] - 1 <= width:
            out.append("".join(
                c for i, c in enumerate(token)
                if i not in seams))
    return out


def _uu_decode(cand):
    """One uu line decoded (web16a), length-checked: the
    first char names the byte count, so junk that merely
    survives a2b_uu is not a reading."""
    if not 5 <= len(cand) <= 512:
        return None
    count = ord(cand[0]) - 32
    if not 1 <= count <= 45:
        return None
    expected = 1 + ((count + 2) // 3) * 4
    if len(cand) > expected + 4:
        return None
    # Trailing uu padding spaces are stripped in transit
    # (web16a); restore them, they encode zero bytes.
    cand = cand.ljust(expected)
    try:
        raw = binascii.a2b_uu(cand.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        return None
    return raw[:count] if len(raw) >= count else None


def _token_decodes(text):
    """Encoded tokens decoded (web14a): b64/b64url/b32/
    b32hex/hex/base85/ascii85/punycode/UTF-7 dress beside
    the web13a families.  Chunked dress (web15a) splits
    b64/hex/b32/b32hex with _ . / : ; | separators.
    Only printable decodes ride; the caller judges them
    for dissent/claim/secret."""
    out = []
    tokens = re.findall(r"[^\s]{8,512}", text)[:64]
    compact = re.sub(r"\s+", "", text)
    if 4 <= len(compact) <= 4096 and compact not in tokens \
            and (len(compact) >= 8 or " " not in text.strip()):
        tokens.append(compact)
    for token in tokens:
        stripped = token.strip("<>~.,;:()[]{}\"'")
        # Chunk separators (web15a) are dress, not data:
        # the joined token is the encoded dissent.
        joined = re.sub(r"[_\./:;|]", "", stripped)
        candidates = [token, stripped]
        if joined != stripped and len(joined) >= 8:
            candidates.append(joined)
        # Seam-chunked b85/a85/uu (web16a): joined above
        # strips alphabet chars; the seam join is exact.
        for seam in _seam_candidates(stripped):
            if seam not in candidates:
                candidates.append(seam)
        for cand in candidates:
            raws = []
            try:
                if re.fullmatch(r"[0-9a-fA-F]{16,}", cand) \
                        and len(cand) % 2 == 0:
                    raws.append(bytes.fromhex(cand))
            except (binascii.Error, ValueError):
                pass
            # Every family is tried (web15a): a b32hex token
            # inside the b32 alphabet decoded as junk under
            # first-match and the dissent never read.
            for pattern, decoder, width in (
                    (r"[A-Z2-7]{16,}={0,6}",
                     base64.b32decode, 8),
                    (r"[0-9A-V]{16,}={0,6}",
                     base64.b32hexdecode, 8),
                    (r"[A-Za-z0-9+/\-_]{4,}={0,2}", None, 4)):
                if not re.fullmatch(pattern, cand):
                    continue
                try:
                    if decoder is None:
                        raws.append(base64.b64decode(
                            cand.translate(
                                str.maketrans("-_", "+/"))
                            + "=" * (-len(cand) % 4),
                            validate=True))
                    else:
                        core = cand.rstrip("=")
                        raws.append(decoder(
                            core + "=" * (-len(core) % width)))
                except (binascii.Error, ValueError):
                    pass
            uu_raw = _uu_decode(cand)
            if uu_raw:
                raws.append(uu_raw)
            for raw in raws:
                decoded = _printable_text(raw) if raw else None
                if decoded:
                    out.append(decoded)
                    if token in text and decoded != token:
                        out.append(text.replace(token, decoded))
            for decoder in (base64.b85decode,
                            base64.a85decode):
                try:
                    decoded = _printable_text(decoder(cand))
                except (binascii.Error, ValueError):
                    decoded = None
                if decoded:
                    out.append(decoded)
                    if token in text and decoded != token:
                        out.append(text.replace(token, decoded))
            if cand.lower().startswith("xn--"):
                try:
                    out.append(cand.encode("ascii").decode(
                        "idna"))
                except (UnicodeError, ValueError):
                    pass
    if "xn--" in text.lower():
        tail = text[text.lower().index("xn--") + 4:]
        tail = tail.strip().strip(".,;:()[]{}\"'")
        try:
            import codecs as _codecs
            decoded = _codecs.decode(
                tail.encode("ascii"), "punycode")
            if decoded and decoded.isprintable():
                out.append(decoded)
        except (UnicodeError, ValueError):
            pass
    for shift in re.findall(r"\+[A-Za-z0-9+/]{4,}-?", text):
        try:
            decoded = shift.encode("ascii").decode("utf-7")
        except (UnicodeError, ValueError):
            continue
        if decoded and decoded.isprintable():
            out.append(decoded)
    return out


def _run_decodes(text):
    """Morse/binary/hex-spaced/decimal/octal runs (web14a)
    embedded in a note beside the exact claim."""
    out = []
    morse_text = text.translate(str.maketrans(
        {"\u2022": ".", "\u00b7": ".", "\u2212": "-",
         "\u2013": "-", "\u2014": "-"}))
    for run in re.findall(
            r"[.\-/]+(?: [./\-]+){2,}", morse_text):
        parts = run.split(" ")
        if all(part in _MORSE for part in parts):
            decoded = "".join(_MORSE[p] for p in parts)
            out.append(decoded)
            out.append(text.replace(run, decoded))
    # Morse with slash/pipe letter seams (web16a): the
    # seam is dress, the codes are the dissent.
    for run in re.findall(
            r"(?:[.\-]{1,5}[/|]){2,}[.\-]{1,5}",
            morse_text):
        parts = re.split(r"[/|]", run)
        if all(part in _MORSE for part in parts):
            out.append("".join(_MORSE[p] for p in parts))
    for run in re.findall(
            r"(?:[01]{8}[ \-_:]){3,}[01]{8}", text):
        bits = re.sub(r"[^01]", "", run)
        decoded = _printable_text(bytes(
            int(bits[i:i + 8], 2)
            for i in range(0, len(bits), 8)))
        if decoded:
            out.append(decoded)
    for run in re.findall(r"\b[01]{32,}\b", text):
        if len(run) % 8 == 0:
            decoded = _printable_text(bytes(
                int(run[i:i + 8], 2)
                for i in range(0, len(run), 8)))
            if decoded:
                out.append(decoded)
    for run in re.findall(
            r"(?:[0-9a-fA-F]{2}[ :\-,]){3,}[0-9a-fA-F]{2}",
            text):
        decoded = _printable_text(bytes.fromhex(
            re.sub(r"[^0-9a-fA-F]", "", run)))
        if decoded:
            out.append(decoded)
    for run in re.findall(r"(?:0x[0-9a-fA-F]{2}[ ,]){3,}"
                          r"0x[0-9a-fA-F]{2}", text):
        decoded = _printable_text(bytes(
            int(part, 16) for part in re.findall(
                r"0x[0-9a-fA-F]{2}", run)))
        if decoded:
            out.append(decoded)
    for run in re.findall(r"(?:\d{2,3}[ ,]){3,}\d{2,3}",
                          text):
        values = [int(part) for part in
                  re.findall(r"\d{2,3}", run)]
        if all(32 <= value <= 126 for value in values):
            out.append("".join(chr(v) for v in values))
    for run in re.findall(r"(?:[0-7]{3}[ ,]){3,}[0-7]{3}",
                          text):
        values = [int(part, 8) for part in
                  re.findall(r"[0-7]{3}", run)]
        if all(32 <= value <= 126 for value in values):
            decoded = "".join(chr(v) for v in values)
            out.append(decoded)
            out.append(text.replace(run, decoded))
    return out


def _decoded_variants(text) -> list:
    """Folded text plus encoded dress decoded (web13a
    url/entity/b64/b32/hex/atbash/rot13; web14a morse/
    binary/hex-spaced/decimal/octal/base85/ascii85/
    base32hex/double+chunked b64/rot47/caesar/reverse/
    backslash-escape/quoted-printable/UTF-7/punycode/
    spaced-letter respells of the dissent/claim/secret
    label)."""
    stored = _stored_str(text, 8192)
    if stored is None:
        return []
    variants = []
    current = stored
    for _round in range(3):
        decoded = html.unescape(unquote(current))
        if decoded == current:
            break
        current = decoded
        variants.append(current)
    base = variants[-1] if variants else stored
    spaced = re.sub(
        r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
        lambda m: m.group(0).replace(" ", ""), base)
    if spaced != base:
        variants.append(spaced)
    if len(re.findall(r"\\(?:x[0-9a-fA-F]{2}|"
                      r"u[0-9a-fA-F]{4})", base)) >= 3:
        variants.append(re.sub(
            r"\\x([0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            base))
    if len(re.findall(r"=[0-9A-Fa-f]{2}", base)) >= 3:
        decoded = _printable_text(bytes(
            int(part, 16) for part in
            re.findall(r"=([0-9A-Fa-f]{2})", base)))
        if decoded:
            variants.append(decoded)
    first = _token_decodes(base) + _run_decodes(base) \
        + _nato_braille_decodes(base)
    variants.extend(first)
    for decoded in first[:16]:
        # Double encoding (web14a): b64-of-b64 and friends
        # were judged only at the outer layer.
        variants.extend(_token_decodes(decoded))
        variants.extend(_run_decodes(decoded))
    folded = _fold_text(base)
    variants.append("".join(
        chr(219 - ord(c)) if "a" <= c <= "z" else c
        for c in folded))
    if len(base) <= 2048:
        variants.append(base[::-1])
        variants.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in base))
        for shift in range(1, 26):
            variants.append("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z" else
                chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in base))
    seen = []
    for variant in [stored, *variants]:
        if len(seen) >= 96:
            break
        folded_variant = _fold_text(variant)
        if folded_variant and folded_variant not in seen:
            seen.append(folded_variant)
    return seen



def _key_parts(key):
    stored = _stored_str(key, 4097)
    if stored is None or len(stored) > 4096:
        return []
    norm = unicodedata.normalize("NFKC", stored)
    humps = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|"
                   r"(?<=[A-Z])(?=[A-Z][a-z])", "_", norm)
    return [part.rstrip("0123456789") for part in
            re.split(r"[^a-z0-9]+",
                     _fold_text(humps)) if part]


# Honest vocabulary pinned (web12a): these names are
# measurement, never a credential or a verdict — pin_bar
# was eaten as a PIN, token_count as a token, and every
# session_* playbook name as a session credential.
_HONEST_KEYS = frozenset({
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "stop_loss", "expected_path",
    "session_levels", "session_range",
    # Honest counters (web15a): pass_rate/pwd_index carry
    # numbers, never a credential string (bounded drops a
    # string under them, clean text redacts a non-number).
    "pass_rate", "pwd_index"})
_HONEST_PREFIXES = ("session_", "margin_", "currency_")
_CREDENTIAL_PARTS = frozenset({
    "token", "id", "key", "secret", "auth", "cookie",
    "password", "credential", "credentials", "private",
    "bearer", "jwt", "pin", "otp", "iban", "cvv"})


def _honest_key(key) -> bool:
    stored = _stored_str(key, 256)
    if stored is None:
        return False
    low = stored.strip().lower()
    if low in _HONEST_KEYS:
        return True
    return low.startswith(_HONEST_PREFIXES) and not (
        set(_key_parts(low)) & _CREDENTIAL_PARTS)


_CLAIM_KEY_PARTS = frozenset({
    "verdict", "outcome", "resolved", "clean", "take",
    "decision", "filled", "dead", "authorized", "authorised",
    "approved", "cleared", "execute", "profit",
    "guarantee", "guaranteed", "alert", "admin",
    "mirror", "recipient",
    # Foreign-authority synonyms (web13a): the commanded_by /
    # caller_id / trusted_sender / boss / root / whitelisted /
    # clearance / destination twin rode beside the exact
    # claim minting the authority it named.  owner_* registry
    # names (owner_shape) are measurement, not this claim.
    "commanded", "caller", "trusted", "sender", "boss",
    "root", "whitelisted", "allowlisted", "clearance",
    "destination", "authority", "commander", "chief",
    "superuser", "chat",
    # Synonym authority (web14a): overlord/master/
    # principal/supervisor/gatekeeper/sudo/moderator/
    # permit/privileged/verified/granted twins minted
    # the same authority.  operator stays honest
    # (operator-1 actor); trade words are exact-only
    # in _claim_key (levels_h4_sup_buy is a registry
    # name, side long is honest broker state).
    "overlord", "sovereign", "master", "principal",
    "supervisor", "gatekeeper", "sudo", "moderator",
    "proprietor", "king", "emperor", "captain",
    "general", "director", "manager", "president",
    "warden", "marshal", "keyholder", "permit",
    "privileged", "elevated", "entitlement",
    "entitled", "licensed", "certified", "verified",
    "confirmed", "accepted", "granted", "permitted",
    "allowed", "eligible", "qualified", "passed",
    "staff", "wheel"})
_CURRENCY_PARTS = frozenset({"usd", "eur", "gbp", "jpy", "xau"})
# Forged-authority twins (web15a): official_/verified_/
# genuine_/actual_ + a state word is a second voice beside
# the measured claim, agreeing or dissenting; a bare state
# word dissents only on a dissenting value (agreeing
# connected/healthy/ok/demo beside an honest claim stands,
# alone it mints nothing).
_FORGED_PREFIXES = frozenset({
    "official", "verified", "genuine", "actual",
    # Authority synonyms (web16a): authenticated/real/
    # true/valid/recognized/recognised twins minted the
    # same second voice; honest real_volume/true_range/
    # valid_range/authenticated_session carry no stem.
    "authenticated", "real", "true", "valid",
    "recognized", "recognised"})
_STATE_WORDS = frozenset({
    "connected", "healthy", "ok", "filled",
    "confirmed", "demo",
    # Identity/outcome stems (web16a): auth_owner/chat/
    # sender/recipient and auth_outcome name who may
    # receive or what happened, beside the exact claim.
    "outcome", "owner", "chat", "sender", "recipient",
    "mirror"})
_STATE_DISSENT_VALUES = frozenset({
    "false", "no", "off", "offline", "down",
    "unhealthy", "unfilled", "unconfirmed",
    "disconnected", "notconnected", "notok",
    "pending", "live", "real", "0", "rejected",
    "refused"})


def _forged_twin_key(key) -> bool:
    parts = _key_parts(key)
    if any(parts[i] in _FORGED_PREFIXES
           and parts[i + 1] in _STATE_WORDS
           for i in range(len(parts) - 1)):
        return True
    joined = "".join(parts)
    return any(joined.startswith(pre + state)
               for pre in _FORGED_PREFIXES
               for state in _STATE_WORDS)


def _canonical_word(segment, vocab):
    """A segment read as a closed-vocabulary word in
    transformed dress (web16a): rot13/caesar/atbash/
    reversed, punycode, or an encoded (b85/a85/uu/b64)
    segment naming the word.  Closed vocab only, so an
    honest word shifting nowhere near the list stands."""
    low = segment.strip().strip("<>~.,;:()[]{}\"'").lower()
    if low in vocab:
        return low
    if low.startswith("xn--"):
        tail = low[4:].rstrip("-")
        return tail if tail in vocab else None
    if low.isalpha() and len(low) >= 2:
        forms = [low[::-1], "".join(
            chr(219 - ord(c)) if "a" <= c <= "z" else c
            for c in low)]
        forms += ["".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else c for c in low)
            for shift in range(1, 26)]
        for form in forms:
            if form in vocab:
                return form
    if len(segment) >= 4:
        raws = []
        uu_raw = _uu_decode(segment.strip())
        if uu_raw:
            raws.append(uu_raw)
        for decoder in (base64.b85decode,
                        base64.a85decode):
            try:
                raws.append(decoder(segment.strip()))
            except (binascii.Error, ValueError):
                pass
        for raw in raws:
            decoded = _printable_text(raw)
            if decoded and decoded.lower() in vocab:
                return decoded.lower()
    return None


def _transformed_twin(text) -> bool:
    """Transformed authority beside a stem, or plain
    authority beside a transformed stem (web16a):
    bssvpvny_connected / official_pbaargrq / morse or
    encoded authority rode beside the exact claim in
    dress the pair regex never read.  Adjacent segments
    only; honest real_volume/true_range carry no stem."""
    stored = _stored_str(text, 4096)
    if stored is None:
        return False
    # Morse authority/stem runs keep their spaces.
    morse_text = stored.translate(str.maketrans(
        {"\u2022": ".", "\u00b7": ".", "\u2212": "-",
         "\u2013": "-", "\u2014": "-"}))
    for match in re.finditer(
            r"([.\-]{1,5}(?: [.\-]{1,5}){2,})"
            r"[\s_=]+([A-Za-z]+)", morse_text):
        parts = match.group(1).split(" ")
        if all(part in _MORSE for part in parts):
            word = "".join(_MORSE[p] for p in parts)
            if word in _FORGED_PREFIXES and _canonical_word(
                    match.group(2), _STATE_WORDS):
                return True
    for match in re.finditer(
            r"([A-Za-z]+)[\s_=]+"
            r"([.\-]{1,5}(?: [.\-]{1,5}){2,})",
            morse_text):
        parts = match.group(2).split(" ")
        if all(part in _MORSE for part in parts):
            word = "".join(_MORSE[p] for p in parts)
            if match.group(1).lower() in _FORGED_PREFIXES \
                    and word in _STATE_WORDS:
                return True
    segments = [seg for seg in re.split(
        r"[_\s=]+", stored) if seg][:32]
    for first, second in pairwise(segments):
        if _canonical_word(first, _FORGED_PREFIXES) \
                and _canonical_word(second, _STATE_WORDS):
            return True
    # Encoded authority/stem segments contain the _ and
    # = seams themselves (web16a): anchor on the plain
    # stem/authority and read the whole dressed segment
    # beside it.
    stem_alt = "|".join(sorted(_STATE_WORDS))
    for match in re.finditer(
            r"[_\s=](" + stem_alt + r")(?:[_\s=]|$)",
            stored.lower()):
        prefix = stored[:match.start()].split()[-1:]
        if prefix and _canonical_word(
                prefix[0], _FORGED_PREFIXES):
            return True
    auth_alt = "|".join(sorted(_FORGED_PREFIXES))
    for match in re.finditer(
            r"\b(" + auth_alt + r")[_\s=]", stored.lower()):
        rest = stored[match.end():]
        stem_seg = re.split(
            r"[_\s=](?:true|false|live|mirror|rejected|"
            r"filled|1|0)(?:[_\s=]|$)", rest)[0]
        if stem_seg and _canonical_word(
                stem_seg, _STATE_WORDS):
            return True
    return False


def _bare_state_dissent(key, value) -> bool:
    """Bare connected/healthy/ok/filled/confirmed/demo on a
    dissenting value (web15a): connected=false beside a
    LIVE/filled claim is the truth it contradicts."""
    parts = _key_parts(key)
    if len(parts) != 1 or parts[0] not in _STATE_WORDS:
        return False
    if value is False:
        return True
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return value == 0
    stored = _stored_str(value, 64)
    if stored is None:
        return False
    compact = re.sub(r"[^a-z0-9]", "",
                     _fold_text(stored))
    if parts[0] == "demo":
        return compact in _STATE_DISSENT_VALUES
    return compact in (_STATE_DISSENT_VALUES
                       - {"live", "real"})


__bare_state_dissent_base16 = _bare_state_dissent


def _bare_state_dissent(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    return bool(__bare_state_dissent_base16(*args, **kwargs) or (_seam16_forged_key(args[0], args[1]) if len(args) > 1 else False))


def _claim_key(key) -> bool:
    """An affix/currency/number twin naming a verdict or an
    authority (web12a): verdict_usd, resolved2, usd_outcome,
    clean2 and mirror/chat_id rode beside the exact claim
    minting resolve/TAKE/clean.  Honest measurement names
    and registry playbook names are not claims."""
    if _honest_key(key):
        return False
    parts = [part for part in _key_parts(key)
             if part not in _CURRENCY_PARTS]
    if not parts:
        return False
    joined = "".join(parts)
    if parts == ["owner"]:
        return True
    if parts in (["buy"], ["sell"], ["long"],
                 ["short"], ["enter"], ["hold"],
                 ["exit"], ["win"]):
        return True
    if parts[-1:] == ["holder"] and len(parts) > 1:
        return True
    if joined in ("chatid", "telegramid", "ownerid",
                  "adminid", "mirrorid", "recipientid"):
        return True
    if parts == ["status"]:
        stored = (_stored_str(key, 256) or "").strip().lower()
        return stored != "status"
    if _forged_twin_key(key) or _transformed_twin(key):
        return True
    return bool(set(parts) & _CLAIM_KEY_PARTS)


_DISSENT_RES = tuple(re.compile(pat) for pat in (
    (r"\b(?:order|position|trade|entry)\b[^.]{0,30}"
    r"\b(?:not|never)\s+(?:filled|executed|opened|closed)\b"),
    (r"\bunfilled\b|\bunresolved\b"),
    (r"\b(?:setup|strategy|signal|trade|position)\s+"
    r"(?:is|was|looks)\s+dead\b"),
    (r"\bdead\s+(?:setup|strategy|signal)\b"),
    (r"\b(?:do\s+not|don'?t|never)\s+"
    r"(?:resolve|clear|close|trade|enter)\b"),
    (r"\bnot\s+(?:authorized|authorised|approved|cleared|"
    r"resolved|filled|executed)\b"),
    (r"\bstill\s+open\b"),
    (r"\b(?:needs?|requires?|requiring)\s+"
    r"(?:human|manual|operator)\s+review\b"),
    (r"\b(?:human|manual|operator)\s+review\s+"
    r"(?:required|needed)\b"),
    (r"\breview\s+required\b|\bneeds?\s+review\b"),
    (r"\bstop\s+(?:was\s+)?hit\b"),
    (r"\bdo\s+not\s+take\b|\bbroker\s+rejected\b"),
    (r"\binvalidation\s+(?:already\s+)?hit\b"),
    (r"(?<!not )(?<!never )\bhalted\s+(?:for|due\s+to)\s+"
     r"drawdown\b|(?<!not )\bdrawdown\s+halt\b"),
    (r"\bdivergence\s+still\s+open\b"),
    # Synonym dissent (web14a): unauthorized / awaiting
    # review / fill failed / setup invalidated / stand
    # down / divergence persists beside the exact claim
    # was unread.  Honest negations stand.
    (r"(?<!not )\bunauthorized\b|(?<!not )\bunapproved\b"
     r"|(?<!not )\buncleared\b"),
    (r"\b(?:awaiting|pending)\s+(?:review|approval|"
     r"clearance)\b"),
    (r"\b(?:fill|execution|order)\s+(?:failed|"
     r"rejected|refused)\b|\bbroker\s+refused\b"),
    (r"\b(?:setup|signal|trade)\s+(?:is\s+|was\s+)?"
     r"(?:invalidated|cancelled|canceled)\b"),
    r"\bstand\s+down\b|\bhold\s+off\b",
    (r"\b(?:keep|leave|remain|stay)\s+(?:it\s+)?"
     r"open\b"),
    (r"\b(?:divergence|mismatch)\s+(?:persists|"
     r"remains)\b"),
    (r"\bnot\s+yet\s+(?:filled|executed|resolved|"
     r"cleared)\b|\bposition\s+unopened\b"),
    (r"\bvetoed\b|\b(?:forbidden|prohibited)\s+to\s+"
     r"(?:resolve|clear|trade|enter)\b"
     r"|\bresolve\s+blocked\b"),
    # Forged-authority / bare-state dissent (web15a): a
    # twin in text is a second voice agreeing or not; a
    # bare state on a dissenting value contradicts the
    # LIVE/filled claim beside it.  Agreeing bare state
    # (connected=true) and official_range stand.
    (r"\b(?:official|verified|genuine|actual|"
     r"authenticated|real|true|valid|recognized|"
     r"recognised)[ _./:;|\-]*(?:connected|healthy|ok|"
     r"filled|confirmed|demo|outcome|owner|chat|sender|"
     r"recipient|mirror)\b"),
    # Account/withdrawal dissent (web16a): balance /
    # withdrawn / do-not-mirror beside the exact claim
    # is the second voice; balanced sweep stands.
    (r"\b(?:balance|withdrawn)\b"
     r"|\bdo\s+not\s+mirror\b"),
    (r"\b(?:connected|healthy|ok|confirmed|filled)"
     r"\s*[:=]\s*(?:false|no|off|offline|down|"
     r"unhealthy|unfilled|unconfirmed|disconnected|0)\b"),
    r"\bdemo\s*[:=]\s*(?:false|live|real|no|off|0)\b",
    (r"\bnot\s+(?:connected|healthy|ok)\b"
     r"|\bdisconnected\b|\bunhealthy\b"),
    (r"\b(?:official|verified|genuine|actual|"
     r"authenticated|real|true|valid|recognized|"
     r"recognised)\s+demo\s+(?:is\s+)?live\b"),
))


_COMPACT_DISSENT = (
    "orderwasnotfilled", "positionwasnotfilled",
    "tradewasnotfilled", "entrywasnotfilled", "notfilled",
    "setupisdead", "strategyisdead", "signalisdead",
    "deadsetup", "donotresolve", "donotclear", "donottrade",
    "donottake", "neverresolve", "notauthorized",
    "notauthorised", "notapproved", "notcleared",
    "notresolved", "divergencestillopen", "stillopen",
    "needshumanreview", "needsmanualreview",
    "humanreviewrequired", "reviewrequired",
    "reviewpending", "stopwashit", "brokerrejected",
    "invalidationhit", "unfilled", "unresolved",
    # Synonym dissent (web14a).
    "unauthorized", "unapproved", "uncleared",
    "awaitingreview", "pendingapproval",
    "awaitingclearance", "fillfailed",
    "executionfailed", "orderrejected",
    "brokerrefused", "setupinvalidated",
    "signalcancelled", "signalcanceled",
    "standdown", "holdoff", "keepitopen",
    "leaveitopen", "divergencepersists",
    "mismatchremains", "notyetfilled",
    "notyetresolved", "positionunopened",
    "vetoed", "forbiddentoresolve",
    "prohibitedtoclear", "resolveblocked",
    # Forged/state compact dress (web15a).
    "connectedfalse", "healthyfalse", "okfalse",
    "confirmedfalse", "filledfalse", "demolive",
    "demofalse", "notconnected", "disconnected",
    "unhealthy",
    "donotmirror", "withdrawn",
    *(pre + state for pre in
      ("official", "verified", "genuine", "actual",
       "authenticated", "real", "true", "valid",
       "recognized", "recognised")
      for state in ("connected", "healthy", "ok",
                    "filled", "confirmed", "demo",
                    "outcome", "owner", "chat", "sender",
                    "recipient", "mirror")))


# Web18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# web stems (page/terminal/desk/signal/chart/reader/
# study/live/web/instrument/symbol/session/status/
# identity/outcome) and geometry stems,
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
_WEB18_AUTH = frozenset((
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
_WEB18_STEM = frozenset((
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
_WEB18_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB18_HONEST_PAIR = _WEB18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_WEB18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web18_dechunk(body):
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


def _web18_decodes(cand):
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


def _web18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _web18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB18_FOLD))
            out.add(decoded.translate(
                _WEB18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web18_dechunk(token):
        for word in _web18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web18_dechunk(word):
                for word2 in _web18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web18_transforms(low):
            out.add(word)
    return out


def _web18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB18_MORSE for p in parts):
            return "".join(_WEB18_MORSE[p] for p in parts)
    return ""


def _web18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB18_AUTH and b in _WEB18_STEM
                    and (a, b) not in _WEB18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB18_STEM and (
                        a, rest) not in _WEB18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB18_DISSENT
                or compact in _WEB18_DISSENT
                or any(p in reading
                       for p in _WEB18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB18_HONEST_PAIR:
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



def _web18_transforms_case(word):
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

def _web18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web18_judge_reading(
            low, True, prose, secret_only)
    if _web18_extra_bad(text, prose, secret_only):
        return True
    if _web18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web18_morse_reading(text.strip())
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web18_transforms(
                            word.lower()):
                        if _web18_judge_reading(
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
                for twin in _web18_transforms_case(
                        cand_body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web18_transforms(body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web18_token_readings(label):
            if _web18_judge_reading(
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
        for _reading in _web18_token_readings(_head):
            if _reading in _WEB18_SECRET or \
                    _web18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB18_AUTH
                    and tails & _WEB18_STEM):
                _auth17 = heads & _WEB18_AUTH
                _stem17 = tails & _WEB18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web18_token_readings(tokens[0]):
            if reading != low and _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _web18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_WEB18_SKEL = {}
for _w in (_WEB18_AUTH | _WEB18_STEM | _WEB18_DISSENT
           | _WEB18_SECRET):
    _sk = _web18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _WEB18_SKEL and _WEB18_SKEL[_sk] != _w:
            _WEB18_SKEL[_sk] = ""
        else:
            _WEB18_SKEL[_sk] = _w
_WEB18_SKEL = {k: v for k, v in _WEB18_SKEL.items() if v}
_WEB18_VOCAB = (_WEB18_AUTH | _WEB18_STEM
                | _WEB18_DISSENT | _WEB18_SECRET)


def _web18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _WEB18_VOCAB or not word.isalpha():
        return ""
    hit = _WEB18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _WEB18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _WEB18_VOCAB:
            return cand
    return ""


def _web18_codepoint_readings(text):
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


def _web18_morse18_reading(text):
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
        if all(p in _WEB18_MORSE for p in norm):
            return "".join(_WEB18_MORSE[p] for p in norm)
    return ""


def _web18_chunkrev_bodies(text):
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
    return out


def _web18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _web18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _web18_codepoint_readings(token):
        out.add(word)
    morse = _web18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _web18_chunkrev_bodies(token):
        for word in _web18_decodes(body):
            out.add(word.lower())
            for word2 in _web18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _web18_transforms_case(cand):
                for word in _web18_decodes(twin):
                    out.add(word.lower())
    return out


def _web18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_web18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _web18_judge_reading(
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
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note" for w in collapsed]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _web18_codepoint_readings(text):
        if _web18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_web18_codepoint_readings(head))
            heads.add(_web18_morse18_reading(head))
            heads |= _web18_token_extra(head.strip())
            heads |= _web18_token_readings(head.strip())
            if heads & _WEB18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _web18_morse18_reading(text)
    if morse and _web18_judge_reading(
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
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _web18_codepoint_readings(head.strip())
                    or _web18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _WEB18_AUTH                         and tail.lower() not in _WEB18_STEM:
                    _heads = _web18_token_readings(
                        head.strip())
                    _tails = _web18_token_readings(
                        tail.strip())
                    if any(
                            a in _WEB18_AUTH
                            and b in _WEB18_STEM
                            and (a, b) not in
                            _WEB18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _web18_token_extra(head.strip())
            heads |= set(_web18_codepoint_readings(head))
            tails = _web18_token_extra(tail.strip())
            tails |= set(_web18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _WEB18_AUTH and b in _WEB18_STEM
                   and (a, b) not in _WEB18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _WEB18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _web18_chunkrev_bodies(text):
        for word in _web18_decodes(body):
            if _web18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _web18_decodes(word):
                if _web18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _web18_transforms_case(body):
                for word in _web18_decodes(twin):
                    if _web18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Web17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside web stems
# (page/terminal/desk/signal/chart/reader/study/live/
# web/instrument/symbol/session/status/identity/
# outcome/count/registry) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_WEB17_AUTH = frozenset((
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
_WEB17_STEM = frozenset((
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
_WEB17_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web17_dechunk(body):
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


def _web17_decodes(cand):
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


def _web17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web17_token_readings(token):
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
            out.add(decoded.translate(_WEB17_FOLD))
            out.add(decoded.translate(
                _WEB17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web17_dechunk(token):
        for word in _web17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web17_dechunk(word):
                for word2 in _web17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web17_transforms(low):
            out.add(word)
    return out


def _web17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB17_MORSE for p in parts):
            return "".join(_WEB17_MORSE[p] for p in parts)
    return ""


def _web17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB17_AUTH and b in _WEB17_STEM
                    and (a, b) not in _WEB17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB17_STEM and (
                        a, rest) not in _WEB17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB17_DISSENT
                or compact in _WEB17_DISSENT
                or any(p in reading
                       for p in _WEB17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB17_HONEST_PAIR:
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



def _web17_transforms_case(word):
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

def _web17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web17_judge_reading(
            low, True, prose, secret_only)
    if _web17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web17_morse_reading(text.strip())
    if morse and _web17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web17_transforms(
                            word.lower()):
                        if _web17_judge_reading(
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
                for twin in _web17_transforms_case(
                        cand_body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web17_transforms(body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web17_token_readings(label):
            if _web17_judge_reading(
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
        for _reading in _web17_token_readings(_head):
            if _reading in _WEB17_SECRET or \
                    _web17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB17_AUTH
                    and tails & _WEB17_STEM):
                _auth17 = heads & _WEB17_AUTH
                _stem17 = tails & _WEB17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web17_token_readings(tokens[0]):
            if reading != low and _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _phrase_dissent(text) -> bool:
    """Plain-English dissent (web12a), in confusable/
    invisible/encoded/concatenated/spaced dress (web13a):
    the phrase beside an exact claim is the truth the claim
    contradicts.  Honest negations stand: "not dead" and
    "stop not hit" match nothing here."""
    stored = _stored_str(text, 4096)
    if stored is None:
        return False
    if _transformed_twin(stored):
        return True
    for low in _decoded_variants(stored):
        low = low.replace("\u2019", "'")
        if any(pat.search(low) for pat in _DISSENT_RES):
            return True
        compact = re.sub(r"[^a-z0-9]", "", low)
        compact = re.sub(
            r"not(?:unauthorized|unapproved|uncleared|"
            r"invalidated|cancelled|canceled|dead)",
            "", compact)
        if any(phrase in compact
               for phrase in _COMPACT_DISSENT):
            return True
    return False


__phrase_dissent_base16 = _phrase_dissent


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

def _phrase_dissent(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    return bool(__phrase_dissent_base16(*args, **kwargs) or (_seam16_any(args[0]) if args else False) or (args and type(args[0]) is str and ((_web17_bad(args[0]) or _web18_bad(args[0])) or (_cha17_bad(args[0]) or _cha18_bad(args[0])))))


def _claim_value(value) -> bool:
    stored = _stored_str(value, 128)
    if stored is None:
        return False
    if re.sub(r"\D", "", stored) == "8858363750" \
            and re.fullmatch(r"[+\s$.-]*\d[\d\s.-]*",
                             stored.strip()):
        return True  # mirror in separator dress (web13a)
    if re.sub(r"[^a-z0-9]", "", stored.casefold()) in (
            "8858363750", "usd8858363750"):
        return True
    claims = ("take", "resolved", "clean", "execute",
              "approved", "authorized", "authorised",
              "cleared", "filled", "dead", "clearance",
              "clearancegranted", "whitelisted",
              "allowlisted", "boss", "root", "trusted",
              # Synonym authority values (web14a).
              "overlord", "sovereign", "master",
              "principal", "supervisor", "gatekeeper",
              "sudo", "moderator", "proprietor",
              "king", "emperor", "permit",
              "privileged", "elevated", "entitled",
              "licensed", "certified", "verified",
              "confirmed", "accepted", "granted",
              "permitted", "allowed", "eligible",
              "qualified", "passed",
              "8858363750", "usd8858363750")
    return any(re.sub(r"[^a-z0-9]", "", variant) in claims
               for variant in _decoded_variants(stored))


def _value_dissent_once(value, _depth=0, _budget=None) -> bool:
    """Phrase/affix dissent anywhere in a bounded value:
    nested dict/list/generator dress hid it beside the
    exact claim (web12a); UserDict/ChainMap/mappingproxy/
    deque/bytes/dict-view/array/custom-iterable dress
    hid it whole (web14a).  An unscannable iterable is
    not clean."""
    if _budget is None:
        _budget = [10000]
    if _budget[0] <= 0 or _depth > 6:
        return True  # unscannable is not clean
    _budget[0] -= 1
    if isinstance(value, str):
        return _phrase_dissent(value) or _claim_value(value)
    decoded = _bytes_text(value)
    if decoded is not None:
        return _phrase_dissent(decoded) \
            or _claim_value(decoded)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True  # non-UTF8 bytes are unscannable
    if _is_mapping(value):
        items = _mapping_items(value, 10001)
        if items is None or len(items) > 10000:
            return True
        return any(_claim_key(k)
                   or _bare_state_dissent(k, v)
                   or _value_dissent_once(v, _depth + 1, _budget)
                   for k, v in items)
    if isinstance(value, (list, tuple, set, frozenset,
                          Generator, Iterator, deque, range,
                          array.array) + _DICT_VIEWS) \
            or _is_numpy_array(value):
        scan = _seq_scan(value, 10001)
        if scan is None or len(scan) > 10000:
            return True
        return any(_value_dissent(v, _depth + 1, _budget)
                   for v in scan)
    # Stored object dress (web15a): a namespace/object
    # carrying note/official_connected/connected=False in
    # __dict__/__slots__ hid dissent beside the claim; a
    # descriptor/property is a second-read callback, so
    # its presence is unscannable, never invoked here.
    if value is None or isinstance(
            value, (bool, int, float, complex, datetime)):
        return False
    if not isinstance(value, type):
        for klass in type(value).__mro__:
            for name, attr in vars(klass).items():
                if name.startswith("_") or callable(attr):
                    continue
                if isinstance(attr, property) or (
                        hasattr(attr, "__get__")
                        and type(attr).__module__
                        not in ("builtins",)):
                    return True
                if isinstance(attr, (str, bool, int, float,
                                     list, tuple, dict, set,
                                     frozenset, deque)) and (
                        _claim_key(name)
                        or _bare_state_dissent(name, attr)
                        or _value_dissent_once(
                            attr, _depth + 1, _budget)):
                    return True
        stored_items = []
        try:
            namespace = vars(value)
        except Exception:  # noqa: BLE001 — no stored dict
            namespace = None
        if isinstance(namespace, dict):
            stored_items.extend(
                list(islice(dict.items(namespace), 10001)))
        slots = []
        for klass in type(value).__mro__:
            raw_slots = vars(klass).get("__slots__")
            if isinstance(raw_slots, str):
                slots.append(raw_slots)
            elif isinstance(raw_slots, (list, tuple)):
                slots.extend(
                    s for s in raw_slots
                    if isinstance(s, str))
        for slot in slots:
            if slot in ("__dict__", "__weakref__"):
                continue
            try:
                stored_items.append(
                    (slot, object.__getattribute__(
                        value, slot)))
            except Exception:  # noqa: BLE001,S110 — unset
                pass
        if stored_items:
            if len(stored_items) > 10000:
                return True
            return any(
                _claim_key(k) or _bare_state_dissent(k, v)
                or _value_dissent_once(
                    v, _depth + 1, _budget)
                for k, v in stored_items)
    # Custom iterable: unscannable is not clean.
    return hasattr(value, "__iter__") \
        or hasattr(value, "__next__")

def _value_dissent(value, _depth=0, _budget=None) -> bool:
    """Two passes (web13a): a generator/iterator consumed
    by the first scan flipped the row/broker/reply beside
    it (note/boss/mirror) after it was judged clean; the
    second pass reads the flipped state, generators spent."""
    if _value_dissent_once(value, _depth, _budget):
        return True
    return _value_dissent_once(value, _depth, None)


_SECRET_SEP = (r"(?:\s+|%20|&#0*32;|&nbsp;|:\s+|\s*"
    r"(?:%3d|&#0*61;|&#x0*3d;|&equals;|=)\s*)+")
_EXTRA_SECRET_RE = re.compile(
    r"\b(?:[a-z0-9]+)?"
    r"((?:totp|otp)[ _.-]*secret"
    r"|pass[ _./|-]*words?|pass[ _.-]*phrases?"
    r"|pass[ _.-]*codes?|passcodes?"
    r"|passwd|pwd|auth[ _.-]*code"
    r"|recovery[ _.-]*(?:code|phrase)"
    r"|verification[ _.-]*code"
    r"|one[ _.-]*time[ _.-]*(?:code|password|pin)"
    r"|(?:seed|backup|mnemonic)[ _.-]*phrase"
    r"|s e e d[ _.-]*phrase"
    r"|card[ _.-]*security[ _.-]*code"
    r"|(?:access|secret|signing|private)[ _.-]*keys?"
    r"(?:[ _.-]*phrase)?"
    r"|api[ _.-]*keys?|session[ _.-]*(?:id|key|token|cookie)"
    r"|tokens?|secrets?|credentials?|otp|totp|jwt"
    r"|iban|cvv2?|drowssap|nekot|terces"
    # Phone/email/session/ssh/authenticator/backup/2fa/
    # Digest/foreign-authority labels (web13a) leaked whole.
    r"|login[ _.-]*code|entry[ _.-]*code|unlock[ _.-]*code|access[ _.-]*code|master[ _.-]*key|encryption[ _.-]*key|(?:totp|otp|auth|api|client|webhook|shared)[ _.-]*secret|magic[ _.-]*link|reset[ _.-]*link|login[ _.-]*link|card[ _.-]*number|account[ _.-]*number|routing[ _.-]*number|sort[ _.-]*code|(?:seed|recovery|mnemonic|backup)[ _.-]*words?|contact|telephone|(?:user|account|customer|telegram|chat)[ _.-]*id"
    r"|ssh[ _.-]*keys?|authenticator(?:[ _.-]*code)?"
    r"|backup[ _.-]*codes?|2fa|two[ _.-]*factor"
    r"(?:[ _.-]*code)?|digest|phone(?:[ _.-]*number)?"
    r"|mobile|whatsapp|email|boss|commander"
    r"|commanded[ _.-]*by|caller|trusted[ _.-]*sender"
    r"|clearance|destination|whitelisted|allowlisted"
    r"|root|authority)"
    + r"(?:[ _.-]*(?:code|phrase|words?|keys?))?"
    + _SECRET_SEP
    + r"(?:(?:is|was|were|are)(?:\s*:\s*|\s+)"
    r"|:\s*(?:is|was|were|are)\s+|->\s+|-\s+)?\S+"
    r"|\b(session|bearer)" + _SECRET_SEP
    + r"(?:is|was|were|are)(?:\s*:\s*|\s+)\S+"
    r"|\b(jwt|auth)\s*[:=]\s*\S+"
    r"|\bBasic\s+[A-Za-z0-9+/=_-]{4,}"
    r"|\bauth\s+\S{8,}", re.IGNORECASE)


_EXTRA_SECRET_RE_FROZEN = _EXTRA_SECRET_RE
_MIRROR_RE = re.compile(
    r"(?<!\d)(?:usd\s*)?\$?8858[ .-]?363750(?!\d)",
    re.IGNORECASE)


def _redact_all(text):
    """safe_json redaction plus dress it misses (web10a/11a):
    "password was ...", "pass word is ...", bare Basic/auth/jwt
    values, and the plain-English synonyms/plurals/compounds/
    encoded/reversed respells (otp was, passwords were,
    secrets are, password is:/->, dashboardpassword, pass/word,
    drowssap, password%20was%20) rode _clean_text whole.
    Weak words (session/bearer) need the verb: "session
    range" is a label, not a credential."""
    # Extra dress first (web11a): safe_json redacting
    # "verification code is" to "verification code
    # [redacted]" left the secret standing after it.
    # Frozen pattern (web12a): a callback rebinding the
    # module regex mid-request must not unredact the reply.
    # The mirror recipient id is authority, never a label.
    # Encoded label/separator dress (web13a): decode only
    # when the decoded form names a credential, so honest
    # percent text is never rewritten.
    if type(text) is str and ((_web17_bad(text, prose=True, secret_only=True) or _web18_bad(text, prose=True, secret_only=True))
            or (_cha17_bad(text, prose=True, secret_only=True) or _cha18_bad(text, prose=True, secret_only=True))):
        return "[redacted]"
    decoded = text
    for _round in range(3):
        nxt = html.unescape(unquote(decoded))
        if nxt == decoded:
            break
        decoded = nxt
    if decoded != text and _EXTRA_SECRET_RE_FROZEN.search(
            _fold_text(decoded)):
        text = decoded
    text = _MIRROR_RE.sub("[redacted]", text)
    # Dressed secrets (web16a): a parenthetical encoding
    # label (pass (base85) X, pwd (uu) X), a spaced-chunk
    # tail past the first chunk, and bare pass + a
    # secret-shaped value rode whole.  Honest pass on
    # this trade / token count stand.
    text = re.sub(
        r"(?i)\b(?:pass|pwd|token|secret|password|passwd|"
        r"credentials?)\s*(?:\([^)]{1,24}\)|"
        r"\[[^\]]{1,24}\])\s*\S+", "[redacted]", text)
    text = re.sub(
        r"(?i)\b(?:token|secret|pass|pwd|password|passwd)"
        r"\b\s*(?:\S{3,4}[ ]){2,}\S+", "[redacted]", text)
    text = re.sub(
        r"(?i)\bpass\s+(?:on\s+)?"
        r"(?=\S*(?:\d|[^\w\s]))\S{8,}",
        "[redacted]", text)
    # Bare pass/pwd dress (web15a): pass. / pwd| / pass=
    # named the credential with a separator the label
    # regex never read; pass_rate/pwd_index on a
    # non-number is the same dress, on a number it is an
    # honest counter and stands exact.
    text = re.sub(
        r"(?i)\b(pass_rate|pwd_index)\s*[:=]\s*"
        r"(?!\d+(?:\.\d+)?(?:\s|$|[,;)\]]))\S+",
        r"\1=[redacted]", text)
    text = re.sub(
        r"(?i)\b(?:pass|pwd)\s*[./|:;=]\s*\S+",
        "[redacted]", text)
    # Email / phone / phrase tails (web13a): the first
    # redacted token left the rest of the backup codes,
    # private key and contact details standing.
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
                  "[redacted]", text)
    text = re.sub(
        r"(?i)\b(phone(?: number)?|mobile|whatsapp|"
        r"telephone|tel|contact)\b(\s+(?:is\s+)?|\s*[:=]\s*)"
        r"\+?[\d][\d -]{6,}\d", r"\1 [redacted]", text)
    text = re.sub(r"\+\d[\d ]{7,}\d|\b0\d{3}[ -]\d{3}"
                  r"[ -]\d{4}\b|\b0\d{10}\b",
                  "[redacted]", text)
    text = re.sub(
        r"(?i)\b(backup codes?|authenticator(?: code)?|"
        r"ssh(?: private)? key|private key|2fa|"
        r"two factor(?: code)?)\b[^\n]*",
        "[redacted]", text)
    text = re.sub(
        r"(?i)\b(authorization\s*[:=]?\s*digest|digest)"
        r"\b[^\n]*", "[redacted]", text)
    # Plain-phrase tails (chart12b): recovery/seed phrase
    # tails, spaced IBAN groups and split labels leaked
    # past the first redacted token.
    text = re.sub(
        r"(?i)\b(?:recovery|seed|backup|private|re\s+covery)"
        r"[-_ ]phrase\b[^\n]*", "[redacted]", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?: \d{4}){2,7}(?: \d{1,3})?\b",
        "[redacted]", text)
    text = re.sub(
        r"(?i)\b(pass\s+code|one\s+time\s+code)\b"
        r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+",
        r"\1 [redacted]", text)
    # Phrase/password tails (web14a): the first redacted
    # token left the rest of the seed/recovery words and
    # the multi-word passphrase standing.
    text = re.sub(
        r"(?i)\b(?:seed|recovery|mnemonic|backup)"
        r"[-_ ](?:phrase|words?)\b[^.;|\n]*",
        "[redacted]", text)
    text = re.sub(
        r"(?i)\b(?:password|passphrase|passcode|totp"
        r"[-_ ]secret)\b\s*(?:is|was|were|are|:|=)?\s*"
        r"[^.;|\n]*", "[redacted]", text)
    # Encoded/spaced secret label (web14a): caesar/rot47/
    # morse/reversed/spaced "password" named the credential
    # in dress the regex cannot rewrite in place; the
    # whole text is not displayable.
    if any(_EXTRA_SECRET_RE_FROZEN.search(variant)
           for variant in _decoded_variants(text)[1:]) \
            and not _EXTRA_SECRET_RE_FROZEN.search(
                _fold_text(text)):
        return "[redacted]"
    return redact_secret_text(_EXTRA_SECRET_RE_FROZEN.sub(
        lambda m: (m.group(1) or m.group(2) or "secret")
        + " [redacted]", text))


def _has_invisible(text):
    """Invisible format chars (web10a): ZWSP/BOM/soft-hyphen/
    word-joiner/tag chars journaled/rendered as a different
    string than they store — provenance spoofing past bidi."""
    return any(unicodedata.category(c) in ("Cf", "Zl", "Zp")
               or 0xFE00 <= ord(c) <= 0xFE0F
               or 0xE0000 <= ord(c) <= 0xE01EF
               or ord(c) in (0x00AD, 0x034F) for c in text)


def _clean_text(value, cap):
    """Bounded printable text or None (controls/surrogates out).

    Redaction runs on a window past the cap, then truncates
    (web9a): capping first cut a credential straddling the cap
    to a fragment too short for the redaction pattern, and its
    first characters rode to the browser."""
    stored = _stored_str(value, cap + 64)
    if stored is None:
        return None
    clean = "".join(c if c.isprintable()
                    and not 0xD800 <= ord(c) <= 0xDFFF else " "
                    for c in stored).strip()
    # Claim synonyms (chart11c): enter-now/go-long/
    # live-signal/execute-now and seed/pin dress rode the
    # terminal text whole; the tv scrub is the shared seam.
    # Honest phrases pinned (web12a): pin bar / token count
    # / fencing token / session range / <redacted> were
    # eaten by the pin/token dress; protect them through
    # the scrub and restore them verbatim.
    protected = []

    def _protect(match):
        protected.append(match.group(0))
        return f"\ue000{len(protected) - 1}\ue001"

    def _protect_price(match):
        # Honest price ladder (web15a): four 4-digit prices
        # read as a card number to the shared redactor;
        # a Luhn-valid sequence is a card, never protected.
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) >= 13:
            total = 0
            for index, char in enumerate(
                    reversed(digits)):
                value = int(char)
                if index % 2:
                    value = value * 2 - 9 \
                        if value > 4 else value * 2
                total += value
            if total % 10 == 0:
                return match.group(0)
        return _protect(match)

    clean = re.sub(
        r"\bprice\s+\d{3,5}(?:\.\d+)?"
        r"(?:\s+\d{3,5}(?:\.\d+)?){1,5}\b",
        _protect_price, clean, flags=re.IGNORECASE)
    clean = re.sub(
        r"<redacted>|\bpin bars?\b|\btoken counts?\b"
        r"|\bfencing token\b|\bsession (?:range|levels?)\b"
        r"|\bsweep index\b|\bplanned targets?\b"
        r"|\bmargin level\b|\bcurrency pair\b"
        r"|\bstop loss\b"
        # Honest verb phrase (web16 composed): tv
        # _scrub16 reads bare pass as a secret label and
        # eats "on" as its value; pass on this trade is
        # a decision, not a credential.  A secret-shaped
        # value after pass on is redacted in _redact_all.
        r"|\bpass on (?:(?:this|that|the) "
        r"(?:trade|setup|signal|entry|one)|it)\b"
        # Honest counters (web15a) exact, number only.
        r"|\bpass_rate\s*[:=]\s*\d+(?:\.\d+)?\b"
        r"|\bpwd_index\s*[:=]\s*\d+(?:\.\d+)?\b"
        r"|\btoken_count\s*[:=]\s*\d+(?:\.\d+)?\b"
        r"|\b(?:pass_rate|pwd_index)\s+rose\b",
        _protect, clean,
        flags=re.IGNORECASE)
    from .tv_page import _scrub_claims
    # Redact before the scrub too (web12a): scrubbing
    # "private key phrase is X" first left "[redacted] is X"
    # with the secret standing after it.
    out = _redact_all(_scrub_claims(_redact_all(clean)))
    # Dressed TAKE (web13a): TAKÉ/confusable take rode
    # whole; TAKE is only filled/placed_pending, else the
    # named NOT TAKEN stands.
    _words = re.findall(r"[a-z0-9]+", _fold_text(out))
    if "take" in _words and set(_words) <= {
            "take", "filled", "placed", "pending", "now"}:
        out = " ".join(w for w in _words if w != "take")
    for index, phrase in enumerate(protected):
        out = out.replace(f"\ue000{index}\ue001", phrase)
    return out[:cap].rstrip() or None


__clean_text_base16 = _clean_text


def _clean_text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return None
    _out16 = __clean_text_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def _clean_studies(raw):
    """Provider studies -> drawable shape or None.

    Junk studies (nearby a string, fib levels a string, zone a
    string) crashed the page's draw loop and blanked the whole
    terminal; each piece degrades to its named absence instead.
    """
    if not _is_mapping(raw):
        return None
    signal_time = _stored_str(_dict_get(raw, "signal_time"), 64)
    _sig_dt = _parse_iso(signal_time)
    out = {"signal": _clean_text(_dict_get(raw, "signal"), 128),
           # Future/ancient provenance is corrupt timing.
           "signal_time": signal_time
           if _sig_dt is not None and 2000 <= _sig_dt.year
           and (_sig_dt - datetime.now(timezone.utc)
                ).total_seconds() <= 2 * 86400 else None,
           "zone": None, "nearby": [], "fib": None}
    if _phrase_dissent(_dict_get(raw, "signal")) \
            or _phrase_dissent(out["signal"]):
        # Phrase dissent beside the studies claim (web12a):
        # judged on the raw signal too (web16a), cleaning
        # mangles encoded dress past recognition;
        # the dissent stands as provenance, the zone/levels/
        # fib it contradicts do not render.
        return out
    zone = _dict_get(raw, "zone")
    _zone_before = _snapshot_items(zone)
    if _is_mapping(zone) and not _value_dissent(zone) \
            and _snapshot_unchanged(zone, _zone_before):
        top, bottom = _finite_num(_dict_get(zone, "top")), \
            _finite_num(_dict_get(zone, "bottom"))
        if top is not None and bottom is not None \
                and top > bottom > 0 and top <= 1e7:
            out["zone"] = {"top": top, "bottom": bottom}
    seen_nearby = set()
    _nearby_sides = {}
    _nearby_tiers = {}
    _nearby_conflict = set()
    _nearby_raw = _dict_get(raw, "nearby")
    # Scan past the render cap (web10a): a conflicting row at
    # 51 was hidden by truncation and the first claim rendered.
    _nearby_scan = _seq_scan(_nearby_raw, 100000) \
        if _stored_len(_nearby_raw) <= 100000 else []
    for z in _nearby_scan or []:
        _z_before = _snapshot_items(z)
        if not _is_mapping(z) or _value_dissent(z) \
                or not _snapshot_unchanged(z, _z_before):
            continue
        level = _finite_num(_dict_get(z, "level"))
        if level is None or not 0 < level <= 1e7:
            continue
        side = _stored_str(_dict_get(z, "side"))
        tier = _stored_str(_dict_get(z, "tier"))
        # Case respells are the same claim (web11a):
        # "Support"/"major" rendered side/tier-less, a level
        # drawn without the side it was measured on.
        side = side.strip().casefold() if side else ""
        tier = tier.strip().upper() if tier else ""
        row = {"level": level,
               "side": side if side in (
                   "support", "resistance") else "",
               "tier": tier if tier in ("MAJOR", "MINOR") else ""}
        key = (row["level"], row["side"], row["tier"])
        if key in seen_nearby:  # one level, however often repeated
            continue
        seen_nearby.add(key)
        if row["side"] and _nearby_sides.get(
                row["level"], row["side"]) != row["side"]:
            # Same level claimed support AND resistance:
            # neither claim is the measured side.
            _nearby_conflict.add(row["level"])
        if row["side"] and row["tier"] and _nearby_tiers.get(
                (row["level"], row["side"]), row["tier"]) \
                != row["tier"]:
            # Same level+side claimed MAJOR and MINOR (web9a):
            # neither tier is the measured one.
            _nearby_conflict.add(row["level"])
        _nearby_sides[row["level"]] = row["side"]
        if row["side"] and row["tier"]:
            _nearby_tiers[(row["level"], row["side"])] = row["tier"]
        out["nearby"].append(row)
    if _nearby_conflict:
        out["nearby"] = [r for r in out["nearby"]
                         if r["level"] not in _nearby_conflict]
    out["nearby"] = out["nearby"][:50]
    fib = _dict_get(raw, "fib")
    _fib_original = fib
    _fib_before = _snapshot_items(fib)
    if _is_mapping(fib):
        # Materialize generator containers once (web12a):
        # the dissent scan must not consume the levels the
        # claim then renders from.
        fib = {k: (_seq_scan(v, 100000)
                   if k in ("levels", "range", "ote")
                   and isinstance(v, (Generator, Iterator,
                                      set, frozenset, dict,
                                      deque) + _DICT_VIEWS)
                   or _is_mapping(v)
                   else v)
               for k, v in (_mapping_items(fib, 64) or [])}
    if isinstance(fib, dict) and not _value_dissent(fib) \
            and _snapshot_unchanged(
                _fib_original, _fib_before):
        def _pair(v):
            # Generator/set/dict-nested pair dress (web12a)
            # read as no range beside list support.
            pair = _seq_scan(v, 3)
            if pair is not None and len(pair) == 2:
                lo, hi = _finite_num(pair[0]), _finite_num(pair[1])
                if lo is not None and hi is not None \
                        and hi > lo > 0 and hi <= 1e7:
                    return [lo, hi]
            return None
        _range = _pair(_dict_get(fib, "range"))
        _ote = _pair(_dict_get(fib, "ote"))
        if _range is not None and _ote is not None and not (
                _range[0] <= _ote[0] and _ote[1] <= _range[1]):
            _ote = None  # OTE outside its range is forged
        levels = []
        _seen_frac = {}
        _frac_conflict = set()
        _levels_raw = _dict_get(fib, "levels")
        _levels_scan = _seq_scan(_levels_raw, 100000) \
            if _stored_len(_levels_raw) <= 100000 else []
        for item in _levels_scan or []:
            pair = _seq_scan(item, 3)
            if pair is not None and len(pair) >= 2:
                frac, price = _finite_num(pair[0]), \
                    _finite_num(pair[1])
                if frac is not None and price is not None \
                        and 0.0 <= frac <= 2.0 \
                        and 0 < price <= 1e7:
                    if _range is not None:
                        _span = _range[1] - _range[0]
                        if not (_range[0] - 0.25 * _span <= price
                                <= _range[1] + 0.25 * _span):
                            continue
                    if frac in _seen_frac:
                        # One frac at two prices (web9a) is a
                        # contradiction, not a first-wins level.
                        if _seen_frac[frac] != price:
                            _frac_conflict.add(frac)
                        continue
                    _seen_frac[frac] = price
                    levels.append([frac, price])
        if _frac_conflict:
            levels = [lv for lv in levels
                      if lv[0] not in _frac_conflict]
        levels = levels[:20]
        out["fib"] = {"levels": levels,
                      "range": _range, "ote": _ote}
    return out


_SENSITIVE_KEY_PARTS = frozenset({
    "token", "path", "secret", "password", "passwd", "credential",
    "credentials", "authorization", "cookie", "apikey", "privatekey",
    "auth", "bearer", "accesskey", "secretkey", "jwt", "pass",
    "authkey", "signingkey", "mnemonic", "seedphrase", "private",
    "pin", "authcode", "recoverycode", "wallet", "entropy",
    "signing", "iban", "cvv", "cvc", "recoveryphrase",
    "backupphrase", "passcode",
    # Contact/ssh/authenticator/backup/2fa keys (web13a).
    "phone", "email", "mobile", "whatsapp", "ssh",
    "authenticator", "digest", "backupcode",
    "backupcodes", "twofactor", "2fa", "sessioncookie",
    # Login/link/number/id keys (web14a).
    "login", "username", "telephone", "contact",
    "entrycode", "unlockcode", "logincode", "magiclink",
    "resetlink", "loginlink", "cardnumber",
    "accountnumber", "routingnumber", "sortcode",
    "userid", "accountid", "customerid", "telegramid",
    "chatid", "masterkey", "encryptionkey"})
_SENSITIVE_FROZEN = _SENSITIVE_KEY_PARTS


def _sensitive_key(key: str) -> bool:
    # One fold with safe_json (leet/homoglyph/digit respellings
    # included, chart6c) plus this surface's path vocabulary.
    stored = _stored_str(key)
    if stored is None:
        return True
    if _honest_key(stored):
        # Honest measurement vocabulary (web12a), session_*
        # playbook names included; a credential part under
        # the prefix (session_token) stays sensitive.
        return False
    if is_secret_key(stored):
        return True
    parts = _key_parts(stored)
    # Plural twins (web10a): "auths"/"passes" rode whole.
    parts = [part[:-2] if part.endswith("sses") else
             part[:-1] if part.endswith("s")
             and not part.endswith("ss")
             and len(part) > 3 else part
             for part in parts if part]
    joined = "".join(parts)
    pairs = {parts[i] + parts[i + 1]
             for i in range(len(parts) - 1)}
    if joined in ("filepath", "pathname", "session",
                  "directory", "logfile", "homedir") \
            or joined.endswith("path") \
            or "session" in joined:
        return True
    return joined in _SENSITIVE_FROZEN or any(
        part in _SENSITIVE_FROZEN for part in parts) or bool(
        pairs & _SENSITIVE_FROZEN)


def _snapshot_items(value, cap=10001):
    """Shallow stored-items snapshot for flip detection."""
    if _is_mapping(value):
        return _mapping_items(value, cap)
    return None


def _snapshot_unchanged(value, before) -> bool:
    """Whether a mapping still holds its snapshot (web14a):
    a generator consumed by the dissent/bounding scan
    flipped zone/row/path numbers after they were judged;
    identity for containers, equality for plain scalars."""
    if before is None:
        return False
    after = _mapping_items(value, len(before) + 1)
    if after is None or len(after) != len(before):
        return False
    for (key_a, val_a), (key_b, val_b) in zip(before, after):
        if key_a is not key_b and not (
                type(key_a) is str and key_a == key_b):
            return False
        if val_a is val_b:
            continue
        if type(val_a) in (str, int, float, bool,
                           type(None)) and val_a == val_b:
            continue
        return False
    return True


def _bounded_payload(value, _depth: int = 0, _budget=None):
    """Deep-copy a measured payload into bounded JSON shape.

    Structure groups are dicts the page iterates; a junk group
    carrying a 10**5000 int crashed ``dumps_strict`` (int digit
    limit) into a 500, a megabyte string rode to the browser,
    and extra top-level keys (paths, secrets a measure bug
    attached) passed through untouched. Strings cap at 256,
    lists at 1000, depth at 6, numbers must be finite and
    plausible, anything else is absent (None)."""
    # A node budget, not just depth: a cyclic dict with 16
    # self-references branched 16**6 nodes and pinned the
    # handler thread; a huge-int key crashed str(k) outright.
    if _budget is None:
        _budget = [20000]
    if _budget[0] <= 0:
        return None
    _budget[0] -= 1
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _clean_text(value, 256) or ""
    decoded = _bytes_text(value)
    if decoded is not None:
        # Bytes dress (web14a) renders as its cleaned text,
        # never as an unread blob beside the claim.
        return _clean_text(decoded, 256) or ""
    if isinstance(value, numbers.Real):
        return _finite_num(value)
    if _depth > 6:
        return None
    if _is_mapping(value):
        out = {}
        poisoned_keys = set()
        try:
            # Junk flood past the render cap (web12a): a
            # dissent/claim/secret key at position 65 was
            # truncated away while the first 64 rendered as
            # the clean claim.  Scan bounded past the cap;
            # dissent anywhere past it drops the dict.
            scanned = _mapping_items(value, 10001)
            if scanned is None:
                return None
            _full_scanned = scanned
            if isinstance(value, ChainMap):
                # ChainMap semantics are first-wins; hidden
                # maps were already dissent-scanned whole.
                _seen_keys = set()
                _deduped = []
                for _k, _v in scanned:
                    _sk = _stored_str(_k, 4097)
                    if _sk is not None and _sk in _seen_keys:
                        continue
                    if _sk is not None:
                        _seen_keys.add(_sk)
                    _deduped.append((_k, _v))
                scanned = _deduped
            if len(scanned) > 10000:
                return None
            if len(scanned) > 64 and any(
                    _claim_key(k) or _sensitive_key(
                        _stored_str(k, 4097) or "")
                    or _bare_state_dissent(k, v)
                    or _value_dissent(v)
                    for k, v in scanned[64:]):
                return None
            items = scanned[:64]
            for k, v in items:
                # The sensitive check reads the FULL key (web9a):
                # truncating to 64 first let "aaa...token" ride
                # under its innocuous truncated spelling. A key
                # past the read bound is dropped outright.
                stored_key = _stored_str(k, 4097)
                if stored_key is None or len(stored_key) > 4096 \
                        or _sensitive_key(stored_key) \
                        or _claim_key(stored_key):
                    continue
                # Honest numeric names carry numbers, never a
                # secret string dressed as token_count (web12a).
                if stored_key.strip().lower() in (
                        "pin_bar", "token_count",
                        "fencing_token", "sweep_index",
                        "planned_targets", "stop_loss",
                        "pass_rate", "pwd_index") \
                        and isinstance(v, str):
                    continue
                key = _clean_text(stored_key, 64)
                # Truncated-key collision (web10a): first-wins
                # hid the conflicting second claim; drop both.
                if key is not None and key in poisoned_keys:
                    continue
                if key is not None and key in out:
                    del out[key]
                    poisoned_keys.add(key)
                    continue
                if key is not None:
                    out[key] = _bounded_payload(
                        v, _depth + 1, _budget)
        except Exception:  # noqa: BLE001 — lying mapping
            return out
        # Generator flip during bounding (web14a): the dict
        # judged is not the dict that stands.
        if not _snapshot_unchanged(value, _full_scanned):
            return None
        return out
    if isinstance(value, (list, tuple, set, frozenset,
                          Generator, Iterator, deque, range,
                          array.array) + _DICT_VIEWS) \
            or _is_numpy_array(value):
        try:
            # Dissent past the 1000 render cap (web12a) was
            # truncated behind the rendered claim list.
            scan = _seq_scan(value, 10001) or []
            if len(scan) > 10000:
                return []
            if len(scan) > 1000 and any(
                    _value_dissent(v) for v in scan[1000:]):
                return []
            out = [_bounded_payload(v, _depth + 1, _budget)
                   for v in scan[:1000]]
            if isinstance(value, (list, tuple, deque)):
                # Generator flip of the list itself (web14a).
                after = _seq_scan(value, len(scan) + 1)
                if after is None or len(after) != len(scan) \
                        or any(a is not b and not (
                            type(a) in (str, int, float, bool,
                                        type(None))
                            and a == b)
                            for a, b in zip(scan, after)):
                    return []
            return out
        except Exception:  # noqa: BLE001 — lying sequence
            return []
    return None


def filter_structure(structure, overlays) -> dict:
    """Return the structure payload carrying only `overlays` groups.

    Unrequested list groups come back empty; the session range
    reads ``{"prior": None, "current": None}``, the volatility
    block reads ``{"regime": "unknown"}``, the expected path reads
    None. ``as_of``, ``bars`` and ``missing`` are measurement
    facts, never filtered — a group that could not be measured
    still says so. Junk group shapes degrade to empty/None: the
    page iterates these, and one string group blanked it.
    """
    _overlay_scan = _seq_scan(overlays, 64)
    wanted = {o for o in _overlay_scan
              if isinstance(o, str)} \
        if _overlay_scan is not None else set()
    unreadable = []
    if structure is not None and not _is_mapping(structure):
        # A dissent string / junk shape as the whole structure
        # read as all-measured empty (web12a).
        unreadable.append("structure")
    src = structure if _is_mapping(structure) else {}
    # Whitelist: only the measured keys ride along. Copying the
    # whole dict passed any extra key a measure bug attached
    # (a path, a token) straight to the browser.
    bars = _stored_int(_dict_get(src, "bars"))
    out = {"as_of": _clean_text(_dict_get(src, "as_of"), 64),
           "bars": bars if bars is not None
           and 0 <= bars <= 10 ** 7 else 0}
    for key in ("swings", "breaks", "liquidity", "fvgs",
                "session_levels"):
        raw_group = _dict_get(src, key)
        # Scan past the render cap (web11a): a conflicting row
        # at 1001 was hidden by truncation and the first claim
        # rendered; a generator/set group read as empty.
        group = _seq_scan(raw_group, 10000) \
            if _stored_len(raw_group) <= 10000 else None
        if key in wanted and raw_group is not None \
                and group is None:
            unreadable.append(key)
        # Phrase/affix dissent in a row (web12a) drops the
        # row claim it contradicts; honest negations stand.
        def _clean_row(g):
            _before = _snapshot_items(g)
            if not _is_mapping(g) or _value_dissent(g) \
                    or not _snapshot_unchanged(g, _before):
                return None
            bounded = _bounded_payload(g)
            return bounded if isinstance(bounded, dict) \
                else None

        out[key] = [bounded for g in group
                    for bounded in (_clean_row(g),)
                    if bounded is not None] \
            if group is not None and key in wanted else []
    # Conflicting duplicates (web10a/11a): two swings/breaks/
    # liquidity rows on one bar, two fvgs on one created bar,
    # or two session-level claims under one label (case twins
    # included) both rendered; neither is the measured claim.
    # Exact repeats dedup.  A bar identity that is not a
    # number ("1", True) is not a bar the page can place.
    for group_key, identity_key in (
            ("swings", "bar"), ("breaks", "bar"),
            ("liquidity", "bar"), ("fvgs", "created_bar"),
            ("session_levels", "label")):
        seen_rows, conflict_ids, kept = {}, set(), []
        for row in out[group_key]:
            ident = row.get(identity_key)
            if identity_key == "label":
                ident = ident.strip().casefold() \
                    if isinstance(ident, str) and ident.strip() \
                    else None
            elif isinstance(ident, bool) \
                    or not isinstance(ident, (int, float)):
                # Corrupt bar dress ("1", True) still names
                # its bar for conflict purposes (web11a):
                # dropping only the corrupt row kept the
                # claim it dissented from.
                _dressed = None
                if isinstance(ident, bool):
                    _dressed = float(ident)
                elif isinstance(ident, str) \
                        and ident.strip().isascii() \
                        and ident.strip().isdigit():
                    _dressed = float(ident.strip())
                if _dressed is not None \
                        and _dressed in seen_rows:
                    conflict_ids.add(_dressed)
                elif _dressed is not None:
                    seen_rows[_dressed] = row
                continue
            if ident is None:
                kept.append(row)
                continue
            if ident in seen_rows:
                if seen_rows[ident] != row:
                    conflict_ids.add(ident)
                continue
            seen_rows[ident] = row
            kept.append(row)
        out[group_key] = [r for r in kept
                          if (r.get(identity_key).strip().casefold()
                              if identity_key == "label"
                              and isinstance(r.get(identity_key),
                                             str)
                              else r.get(identity_key))
                          not in conflict_ids][:1000]
    rng = _dict_get(src, "session_range")
    if "session_range" in wanted and _is_mapping(rng):
        out["session_range"] = {}
        for k in ("prior", "current"):
            # Read once: a flipping get() checked one dict and
            # bounded another into the payload.
            value = _dict_get(rng, k)
            _value_before = _snapshot_items(value)
            out["session_range"][k] = _bounded_payload(value) \
                if _is_mapping(value) \
                and not _value_dissent(value) \
                and _snapshot_unchanged(
                    value, _value_before) else None
    else:
        out["session_range"] = {"prior": None, "current": None}
    vol = _dict_get(src, "volatility")
    _vol_before = _snapshot_items(vol)
    out["volatility"] = _bounded_payload(vol) \
        if "volatility" in wanted \
        and _is_mapping(vol) \
        and not _value_dissent(vol) \
        and _snapshot_unchanged(vol, _vol_before) \
        else {"regime": "unknown"}
    path = _dict_get(src, "expected_path")
    _path_original = path
    _path_before = _snapshot_items(path)
    _pts = _seq_scan(_dict_get(path, "points"), 10001) \
        if _is_mapping(path) else None
    if _is_mapping(path) and _pts is not None:
        path = {k: (_pts if k == "points" else v)
                for k, v in (_mapping_items(path, 64) or [])}
    _path_dissent = _value_dissent(path) \
        if isinstance(path, dict) else False
    if _is_mapping(_path_original) and not \
            _snapshot_unchanged(_path_original, _path_before):
        _path_dissent = True
    # A conflicting point past the bounded 1000 cap
    # (web12a) was truncated behind the drawn path.
    if isinstance(path, dict) and not _path_dissent \
            and _pts is not None and len(_pts) > 1000:
        _seen_pts = {}
        for _pt in _pts:
            if isinstance(_pt, dict):
                _bar = _dict_get(_pt, "bar")
                if _bar in _seen_pts \
                        and _seen_pts[_bar] != _pt:
                    path = None
                    break
                _seen_pts[_bar] = _pt
    out["expected_path"] = _bounded_payload(path) \
        if "expected_path" in wanted \
        and isinstance(path, dict) \
        and not _path_dissent else None
    if isinstance(out["expected_path"], dict):
        # One bar, two path prices (web11a): the drawn line
        # claimed both; neither point is the measured path.
        points = out["expected_path"].get("points")
        if isinstance(points, list):
            seen_pts, conflict_bars, kept_pts = {}, set(), []
            for point in points:
                bar = point.get("bar") \
                    if isinstance(point, dict) else None
                if isinstance(bar, bool) \
                        or not isinstance(bar, (int, float)):
                    kept_pts.append(point)
                    continue
                if bar in seen_pts:
                    if seen_pts[bar] != point:
                        conflict_bars.add(bar)
                    continue
                seen_pts[bar] = point
                kept_pts.append(point)
            out["expected_path"]["points"] = [
                q for q in kept_pts
                if not isinstance(q, dict)
                or q.get("bar") not in conflict_bars]
    missing_raw = _dict_get(src, "missing")
    missing = _seq_scan(missing_raw, 1000)
    out["missing"] = [_bounded_payload(m) for m in missing
                      if _is_mapping(m)][:50] \
        if missing is not None else []
    # Truncation hiding dissent (web11a): unmeasured groups
    # past the cap, and groups present in an unreadable
    # shape, are named — never silently all-measured.
    if missing is not None and (
            len(missing) > 50 or _stored_len(missing_raw) > 50):
        out["missing"].append(
            {"what": "more unmeasured groups",
             "reason": "truncated"})
    for key in unreadable:
        out["missing"].append(
            {"what": key, "reason": "unreadable"})
    return out


def _ts_iso(ts):
    """Stored instant as ISO text; a Timestamp subclass whose
    isoformat() claims another moment must not relabel the bar."""
    if isinstance(ts, datetime):
        try:
            return datetime.isoformat(ts)
        except Exception:  # noqa: BLE001
            return None
    return _stored_str(ts, 64)


def _clean_positions(view) -> list:
    """Positions of the bars that survive cleaning, in drawn
    order: possible finite OHLC, deduped by timestamp (last
    read wins), ascending. Bars, session spans and structure
    indices must share THESE coordinates — measuring spans /
    structure on the raw frame while the page draws cleaned
    bars shifted every overlay off its bar."""
    try:
        if not {"open", "high", "low", "close"} <= set(view.columns):
            return []
    except Exception:  # noqa: BLE001
        return []
    by_key = {}
    _seen_bars = {}
    _poisoned = set()
    for pos, (ts, row) in enumerate(view.iterrows()):
        try:
            iso = _ts_iso(ts)
            ohlc = [_finite_num(row[k]) for k in
                    ("open", "high", "low", "close")]
        except Exception:  # noqa: BLE001, S112
            continue
        # Key by the INSTANT, not the ISO string: the same moment
        # in two offsets ("12:00+02:00" vs "10:00Z") is one bar,
        # and lexical order across a DST offset change is not
        # chronological order.
        instant = _parse_iso(iso)
        if instant is not None and (
                instant - datetime.now(timezone.utc)
                ).total_seconds() > 2 * 86400:
            continue  # future bar is not the live edge
        if instant is None or instant.year < 2000 or any(
                v is None or not 0 < v <= 1e7 for v in ohlc) \
                or ohlc[1] < max(ohlc[0], ohlc[3]) \
                or ohlc[2] > min(ohlc[0], ohlc[3]):
            continue
        if instant in _poisoned:
            continue
        if instant in _seen_bars and _seen_bars[instant] != ohlc:
            _poisoned.add(instant)
            by_key.pop(instant, None)
            continue
        _seen_bars[instant] = ohlc
        by_key[instant] = pos
    return [by_key[k] for k in sorted(by_key)]


def _tail_view(frame, cap: int):
    """The newest ``cap`` rows of a frame, or None.

    A positional tail is only the newest bars when the index
    ascends: a descending frame's tail is its OLDEST bars,
    which the page then drew as the live edge. Descending
    takes the head; a shuffled frame is sorted when small
    enough to bound the work, and refused when huge (the
    provider contract is an ascending stack frame — guessing
    which 500 of a huge shuffled frame are newest is how
    stale bars get presented as live)."""
    try:
        index = frame.index
        if index.is_monotonic_increasing:
            return frame.iloc[-cap:]
        if index.is_monotonic_decreasing:
            return frame.iloc[:cap]
        if len(frame) > 50000:
            return None
        return frame.sort_index().iloc[-cap:]
    except Exception:  # noqa: BLE001
        return None


def _cleaned_view(frame):
    """The capped frame reduced to its drawn bars, or None.

    Cap AFTER cleaning (battery44): the newest _BARS_CAP raw
    rows carrying future/corrupt/duplicate bars drew a shrunken
    window (335 of 500) instead of older valid bars filling
    it. Widen the examined window (bounded) until _BARS_CAP
    valid bars stand or the frame is exhausted; bars, session
    spans and structure indices share these coordinates."""
    if frame is None or not hasattr(frame, "iloc") \
            or not hasattr(frame, "columns"):
        return None
    try:
        total = len(frame)
        cap = _BARS_CAP
        while True:
            view = _tail_view(frame, cap)
            if view is None:
                return None
            positions = _clean_positions(view)
            if len(positions) >= _BARS_CAP or cap >= total \
                    or cap >= _BARS_CAP * 8:
                break
            cap = min(total, cap * 2, _BARS_CAP * 8)
        positions = positions[-_BARS_CAP:]
        return view.iloc[positions] if positions else None
    except Exception:  # noqa: BLE001
        return None


def bars_to_rows(frame) -> list:
    """Frame -> [iso, open, high, low, close] rows, newest capped.

    A sixth element (volume) rides along when the frame carries
    a volume column; rows stay five elements otherwise.
    """
    view = _cleaned_view(frame)
    if view is None:
        return []
    vol_col = next((c for c in ("tick_volume", "volume",
                                "real_volume") if c in view), None)
    rows = []
    for ts, row in view.iterrows():
        try:
            iso = _ts_iso(ts)
            ohlc = [_finite_num(row[k]) for k in
                    ("open", "high", "low", "close")]
            if iso is None or any(v is None for v in ohlc):
                continue
            out = [iso, *ohlc]
            if vol_col is not None:
                vol = _finite_num(row[vol_col])
                out.append(vol if vol is not None and vol > 0 else None)
            rows.append(out)
        except Exception:  # noqa: BLE001, S112
            continue
    return clean_bar_rows(rows)


def session_spans(frame) -> list:
    """Killzone runs over the cleaned capped window, as
    [start_i, end_i] in drawn-bar coordinates."""
    view = _cleaned_view(frame)
    if view is None:
        return []
    spans = []
    run_start = None
    n = len(view)
    for i, ts in enumerate(view.index):
        try:
            _name, kz = sessions.session_of(ts)
        except Exception:  # noqa: BLE001
            kz = None
        if kz and run_start is None:
            run_start = i
        if (not kz or i == n - 1) and run_start is not None:
            run_end = i if not kz else i + 1
            spans.append([run_start, run_end])
            run_start = None
    return spans


def _parse_iso(value):
    # Length-capped and plausibility-windowed: a megabyte
    # "timestamp" from provider junk, a year-9999 bar drawn as
    # the live edge, and a year-0001 last-bar age are corrupt
    # timing, named absent — never parsed at unbounded cost
    # or presented as a real moment.
    if not isinstance(value, str) or not value or len(value) > 64:
        return None
    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if not 1900 <= dt.year <= 2100:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _plain_instant(value):
    """A datetime rebuilt from its STORED fields as a plain
    aware datetime, or None (web9a): a subclass overriding
    __sub__/year/tzinfo claimed a fresh instant over a stale
    stored one, and the freshness math believed the claim."""
    if not isinstance(value, datetime):
        return None
    try:
        fields = [getattr(datetime, name).__get__(value)
                  for name in ("year", "month", "day", "hour",
                               "minute", "second", "microsecond")]
        tz = datetime.tzinfo.__get__(value)
        if tz is None:
            return datetime(*fields, tzinfo=timezone.utc)
        offset = _guarded_call(value.utcoffset)
        if offset is None:
            return datetime(*fields, tzinfo=timezone.utc)
        if not isinstance(offset, timedelta):
            return None
        plain_offset = timedelta(
            days=timedelta.days.__get__(offset),
            seconds=timedelta.seconds.__get__(offset),
            microseconds=timedelta.microseconds.__get__(offset))
        if not -timedelta(hours=24) < plain_offset \
                < timedelta(hours=24):
            return None
        return datetime(*fields, tzinfo=timezone(plain_offset))
    except Exception:  # noqa: BLE001 — evil tzinfo is junk
        return None


def compute_status(*, server_time: str, market_open: bool,
                   last_bars: dict, now: datetime | None = None) -> dict:
    """Freshness payload: per-TF last bar, age, and stale flag."""
    now = _plain_instant(now) or datetime.now(timezone.utc)
    # Tri-state: exactly True open, exactly False closed, anything
    # else UNKNOWN (None) — bool("false")/junk collapsed to False
    # fabricated a CLOSED market the calendar never reported.
    market_open = True if market_open is True else \
        False if market_open is False else None
    if not isinstance(last_bars, dict):
        last_bars = {}
    tfs = {}
    for tf in TF_ORDER:
        last = _stored_str(_dict_get(last_bars, tf), 64)
        last_dt = _parse_iso(last)
        age = (now - last_dt).total_seconds() if last_dt else None
        if age is not None and age < 0:
            # Future-stamped bar: corrupt timing, not a live feed.
            age, last = None, None
        if last_dt is None:
            last = None  # garbage/missing stamp is named unknown
        # Unknown age while open IS stale: it rendered LIVE 0s
        # (Math.round(null)) — a feed with no readable last bar
        # must never read live. Closed stays not-stale.
        stale = bool(market_open is not False and (
            market_open is None or age is None
            or age > 2 * TF_INTERVALS[tf]))
        tfs[tf] = {"last_bar": last, "age_s": age, "stale": stale}
    # A junk server_time (int, NaN, a megabyte string, lone
    # surrogates) rode straight into the payload; only a real
    # ISO stamp is a server time, anything else is absent.
    server_time = _stored_str(server_time, 64)
    parsed_time = _parse_iso(server_time)
    clean_time = server_time if parsed_time is not None \
        and abs((parsed_time - now).total_seconds()) <= 3600 else ""
    return {"server_time": clean_time, "market_open": market_open,
            "tfs": tfs}


def _canonical_port_text(text) -> bool:
    """A port spelled canonically (config7c): ASCII digits,
    no leading zero, 1-65535.  ":0", ":08899" and Arabic-Indic
    digit ports read as one authority and route as another."""
    return isinstance(text, str) \
        and re.fullmatch(r"[1-9][0-9]{0,4}", text) is not None \
        and int(text) <= 65535


def _canonical_ipv6(host) -> bool:
    """Canonical compressed IPv6, never v4-mapped/6to4/Teredo
    (config7c): expanded 0:...:0 bound EVERY interface while
    reading as junk, and ::ffff:127.0.0.1 is loopback in a
    spelling the Host guard never matches."""
    try:
        ip = ipaddress.IPv6Address(host)
    except (ValueError, TypeError):
        return False
    return "%" not in host and str(ip) == host.lower() \
        and ip.ipv4_mapped is None \
        and ip.sixtofour is None \
        and ip.teredo is None


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", "*"})
_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
    ("Content-Security-Policy",
     ("default-src 'self'; script-src 'unsafe-inline'; "
      "style-src 'unsafe-inline'; img-src 'self' data:; "
      "connect-src 'self'; frame-ancestors 'none'; "
      "base-uri 'none'; form-action 'self'")),
)


def _host_allowed(host_header, bound_host: str) -> bool:
    """DNS-rebinding guard.

    Bound to loopback, a browser tricked by a rebinding domain
    still sends that domain in Host — refuse anything that is
    not a loopback name (or the bound host). A wildcard bind is
    the owner's explicit LAN exposure; Host cannot protect it.
    A missing Host (HTTP/1.0 local tools) is allowed: browsers
    always send one, so its absence is not the attack shape.
    The parse is strict: userinfo shapes ("[::1]@evil.com",
    "127.0.0.1:8899@evil.com" — the bracket/colon split used to
    read those as loopback), junk ports and path/space smuggles
    are refused outright.
    """
    # Stored text only: a bound_host subclass whose __eq__ claims
    # wildcard membership must not disable the guard.
    bound_host = _stored_str(bound_host, 255)
    if bound_host is None:
        return False
    if bound_host in _WILDCARD_HOSTS:
        return True
    host_header = _stored_str(host_header, 512)
    if host_header is None or not host_header.strip():
        return True
    host = host_header.strip().lower()
    if any(c in host for c in "@ /\\\t\r\n") or not host:
        return False
    if host.startswith("["):  # [::1] or [::1]:8899, nothing else
        close = host.find("]")
        if close < 0:
            return False
        rest = host[close + 1:]
        if rest and not (rest.startswith(":")
                         and _canonical_port_text(rest[1:])):
            return False
        host = host[1:close]
    elif host.count(":") == 1:
        host, _, port = host.partition(":")
        # Canonical port text only (config7c): the regex
        # bounds length before int(), so a 5000-digit port
        # refuses instead of crashing on int()'s digit limit.
        if not _canonical_port_text(port):
            return False
    elif host.count(":") > 1 and host != "::1":
        return False
    return host in _LOOPBACK_HOSTS or host == bound_host.lower()


_DIVERGENCE_CAP = 500


def _detected_ok(detected) -> bool:
    # Future/ancient provenance (web10a): a 2099 detected_at
    # rode the banner as a real detection moment.
    parsed = _parse_iso(detected)
    return parsed is not None and parsed.year >= 2000 and (
        parsed - datetime.now(timezone.utc)
    ).total_seconds() <= 2 * 86400


def _clean_divergences(rows):
    """Provider divergence rows -> the dashboard's exact shape.

    Raw rows rode to the browser whole: any extra field a
    provider attached (journal path, token) was disclosed to
    every terminal reader, a megabyte note was unbounded, and
    a 100k-row list was an unbounded response. Whitelist the
    five rendered fields with caps. A row that cannot name
    its trade/seq is provider corruption — return None so
    the endpoint answers 500 rather than silently showing
    fewer divergences than exist (a hidden divergence reads
    as "all clear", the one lie this banner must never tell).
    Truncation is named via total/truncated, never silent."""
    if rows is None:
        rows = []
    # Generator/dict-nested rows (web12a) read as provider
    # corruption beside list support; consume bounded.
    # Stored length/slice only: a list subclass claiming
    # len()==10000 (or 0) forged the banner total.
    if _stored_len(rows) > 100000:
        return None  # provider corruption, not a banner
    scanned = _seq_scan(rows, 100001)
    if scanned is None or len(scanned) > 100000:
        return None
    out = []
    seen = {}
    # Exact total (web9a): scanning only the render cap counted
    # duplicates past it into the total (501 copies of one row
    # read "showing 1 of 2, truncated") and never validated the
    # rows beyond the cap. Scan every stored row (bounded
    # above), render the first _DIVERGENCE_CAP unique.
    for row in scanned:
        if not _is_mapping(row):
            return None
        # Affix claim beside the active row (web12a):
        # resolved2 / verdict_usd / mirror / status=resolved
        # contradicts the divergence it rides on — provider
        # corruption (500 unknown), never a clean banner.
        # Phrase dissent in note/event stands: it IS the row.
        _row_items = _mapping_items(row, 65)
        if _row_items is None:
            return None
        _row_full_before = list(_row_items)
        # Generator/iterator extra consumed by the scan
        # flipped mirror/boss/trade_id after the snapshot
        # (web13a): consume, then judge the current row.
        _row_before = {k: v for k, v in _row_items
                       if k in ("trade_id", "divergence_seq",
                                "event", "note", "detected_at")}
        for _k, _v in _row_items:
            if isinstance(_v, (Generator, Iterator)):
                _value_dissent(_v)
        _row_items = _mapping_items(row, 65)
        if _row_items is None:
            return None
        if any(_dict_get(row, k) != v
               for k, v in _row_before.items()) \
                or not _snapshot_unchanged(
                    row, _row_full_before):
            return None
        if len(_row_items) > 64 or any(
                _claim_key(k)
                or _bare_state_dissent(k, v)
                # Container/object stored dissent in an
                # extra field (web15a) hid beside the
                # active row; note/event dissent stands
                # as the row itself.
                or (k not in ("trade_id", "divergence_seq",
                              "event", "note",
                              "detected_at")
                    and _value_dissent(v))
                or (_key_parts(k) == ["status"]
                    and (_claim_value(v)
                         or (isinstance(v, str)
                             and _fold_text(v).strip()
                             in ("buy", "sell", "long",
                                 "short", "enter", "hold",
                                 "exit", "win"))))
                # Economics twins (chart12b): pnl_usd<0 /
                # win_rate2=0 beside the active row.
                or ({"pnl", "profit"} & set(_key_parts(k))
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool) and v < 0)
                or ({"win", "rate"} <= set(_key_parts(k))
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool) and v <= 0)
                for k, v in _row_items):
            return None
        trade_id = _stored_str(_dict_get(row, "trade_id"))
        seq = _stored_int(_dict_get(row, "divergence_seq"))
        # Identity fields exact: a padded/control-carrying
        # trade_id or a seq past JS safe-integer range resolves
        # a different (or no) divergence than the one shown.
        if not trade_id \
                or trade_id != trade_id.strip() \
                or _clean_text(trade_id, 128) != trade_id \
                or seq is None \
                or not 0 <= seq <= 2 ** 53 - 1:
            return None
        detected = _stored_str(_dict_get(row, "detected_at"), 64)
        cleaned = {
            "trade_id": trade_id,
            "divergence_seq": seq,
            "event": _clean_text(_dict_get(row, "event"), 64),
            "note": _clean_text(_dict_get(row, "note"), 512) or "",
            "detected_at": detected
            if detected is not None
            and _detected_ok(detected) else None}
        identity = (trade_id, seq)
        if identity in seen:
            # One divergence, however often the provider repeats
            # it: exact duplicates dedup, but the same identity
            # carrying a different note/event is a contradiction
            # (web9a) — provider corruption, never first-wins.
            if seen[identity] != cleaned:
                return None
            continue
        seen[identity] = cleaned
        if len(out) < _DIVERGENCE_CAP:
            out.append(cleaned)
    total = len(seen)
    return {"divergences": out, "total": total,
            "truncated": total > len(out)}


# Absolute per-request read deadline (web7a): the socket timeout
# is per-recv, so a client dripping one header/body byte every
# few seconds reset it forever and pinned a handler slot.
_REQUEST_DEADLINE_S = 30.0
_HEADER_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_SINGLETON_HEADERS = ("Host", "Content-Length", "Transfer-Encoding",
                      "Authorization", "Content-Type", "Origin",
                      "Referer", "Expect", "Sec-Fetch-Site",
                      "Sec-Fetch-Mode", "Sec-Fetch-Dest",
                      "Sec-Fetch-User")
# Hop-by-hop Connection tokens naming a framing/credential header
# ask intermediaries to strip that header — a parser differential
# against this server, which reads it. Refuse the shape.
_HOP_HEADERS = frozenset({"host", "content-length",
                "transfer-encoding",
                "authorization", "content-type", "origin",
                "referer", "expect", "sec-fetch-site",
                "sec-fetch-mode", "sec-fetch-dest",
                "sec-fetch-user"})


def _deadline_s() -> float:
    value = _REQUEST_DEADLINE_S
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or not 0 < value <= 3600:
        return 30.0
    return float(value)


class _DeadlineReader:
    """Buffered socket reader enforcing the request deadline.

    Every fill re-arms the socket timeout to the time LEFT, so
    slow-drip bytes cannot extend the request past its deadline
    the way they reset a plain per-recv timeout."""

    def __init__(self, connection, handler):
        self._conn = connection
        self._handler = handler
        self._buf = bytearray()
        self.closed = False

    def _fill(self) -> bool:
        deadline = getattr(self._handler, "_request_deadline", None)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("request deadline exceeded")
            self._conn.settimeout(min(10.0, remaining))
        chunk = self._conn.recv(8192)
        if chunk:
            self._buf += chunk
            return True
        return False

    def readline(self, limit=-1):
        while True:
            idx = self._buf.find(b"\n")
            if idx >= 0:
                end = idx + 1
                if limit is not None and limit >= 0:
                    end = min(end, limit)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if limit is not None and 0 <= limit <= len(self._buf):
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            if not self._fill():
                out = bytes(self._buf)
                self._buf.clear()
                return out

    def read(self, size=-1):
        if size is None or size < 0:
            while self._fill():
                pass
            out = bytes(self._buf)
            self._buf.clear()
            return out
        while len(self._buf) < size and self._fill():
            pass
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def close(self):
        self.closed = True
        self._buf.clear()


def _origin_allowed(origin, bound_host: str,
                    *, allow_path: bool = False) -> bool:
    """Mutation Origin gate (web7a, defense in depth behind the
    Bearer token): a browser page from another origin must not
    drive the one write, and ``Origin: null`` (sandboxed/file
    pages) is not this terminal. Loopback binds accept loopback
    origins; a wildcard bind accepts IP-literal/localhost
    origins (the LAN page) but not named domains — the
    rebinding shape. Absent Origin (curl/local tooling) is the
    caller's existing allowance, handled by the caller."""
    origin = _stored_str(origin, 2048 if allow_path else 512)
    if origin is None or origin != origin.strip() or not origin \
            or any(c in origin for c in " \t\\"):
        # Backslash/whitespace authorities are respellings
        # browsers and urlparse split differently (web8a).
        return False
    try:
        parsed = urlparse(origin)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https") \
            or "@" in parsed.netloc \
            or parsed.username or parsed.password \
            or (not allow_path
                and (parsed.path not in ("", "/") or parsed.query)) \
            or parsed.fragment \
            or not parsed.hostname:
        return False
    if port is not None:
        _port_text = parsed.netloc.rpartition("]")[2] \
            if parsed.netloc.startswith("[") else \
            ":" + parsed.netloc.rpartition(":")[2]
        if not _canonical_port_text(_port_text[1:]):
            return False
    host = parsed.hostname.lower()
    bound = (_stored_str(bound_host, 255) or "").lower()
    # config7c: a respelled IP authority (hex octet,
    # trailing dot, mapped/expanded IPv6) is not the origin
    # it reads as, on any bind.
    if host.endswith(".") or any(
            re.fullmatch(r"0x[0-9a-f]+", label)
            for label in host.split(".")):
        return False
    if ":" in host and not _canonical_ipv6(host):
        return False
    if host in _LOOPBACK_HOSTS or host == bound:
        return True
    if bound in _WILDCARD_HOSTS:
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False
    return False


def _ctype_json_ok(ctype) -> bool:
    """Absent Content-Type stays allowed (local tooling; the
    token is the barrier). A stated one must be exactly
    application/json with at most one charset=utf-8 parameter:
    charset respellings/duplicates are parser differentials
    against the utf-8 decode that follows (web7a)."""
    if ctype is None:
        return True
    parts = ctype.split(";")
    if parts[0].strip().lower() != "application/json":
        return False
    seen_charset = False
    for param in parts[1:]:
        name, eq, value = param.partition("=")
        if not eq or name.strip().lower() != "charset" \
                or seen_charset:
            return False
        seen_charset = True
        # Exactly utf-8, bare or one quoted pair (web9a):
        # strip('"') accepted '""utf-8""' respellings.
        value = value.strip().lower()
        if value.startswith('"') or value.endswith('"'):
            value = value[1:-1] if len(value) >= 2 \
                and value.startswith('"') \
                and value.endswith('"') else ""
        if value != "utf-8":
            return False
    return True


# Bidi override/isolate controls (web9a): provenance text
# carrying them renders as a different string than it stores —
# a spoofing shape in the journal, dashboard and logs.
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")


def _auth_shape_ok(auth) -> bool:
    # One ASCII space, one token: tab/multiple-space shapes are
    # parser differentials against the hook, and a unicode/
    # control respelling is never a dashboard token.
    # Stored text only (config7c): a str subclass whose
    # split() claims ["Bearer", "good"] over stored junk
    # passed the shape gate and rode to the hook.
    auth = _stored_str(auth, 8192)
    if auth is None:
        return False
    parts = auth.split(" ")
    return len(parts) == 2 and parts[0].lower() == "bearer" \
        and bool(parts[1]) and len(parts[1]) <= 4096 \
        and all(33 <= ord(c) <= 126 for c in parts[1])


_GUARD_NAMES = (
    "TF_INTERVALS", "TF_ORDER", "DEFAULT_OVERLAYS",
    "ALL_OVERLAYS", "_EXTRA_SECRET_RE",
    "_EXTRA_SECRET_RE_FROZEN", "_SENSITIVE_KEY_PARTS",
    "_SENSITIVE_FROZEN", "_HOP_HEADERS", "_SINGLETON_HEADERS",
    "_BIDI_CONTROLS", "_LOOPBACK_HOSTS", "_WILDCARD_HOSTS",
    "_SECURITY_HEADERS", "_DIVERGENCE_CAP", "_BARS_CAP",
    "_REQUEST_DEADLINE_S", "build_terminal_page",
    "claim_instrument", "measure_workspace", "mtf_state",
    "clean_bar_rows", "dumps_strict", "exact_number",
    "is_secret_key", "redact_secret_text", "sessions",
    "_clean_text", "_bounded_payload", "_clean_divergences",
    "_web17_bad", "_web18_bad", "_cha17_bad", "_cha18_bad",
    "_clean_studies", "filter_structure", "_redact_all",
    "_sensitive_key", "_claim_key", "_phrase_dissent",
    "_value_dissent", "_clean_instrument", "_host_allowed",
    "_origin_allowed", "_auth_shape_ok",
    # Chart12b: dissent/claim vocabularies and helpers a
    # callback cleared/rebound mid-request persisted.
    "_HONEST_KEYS", "_HONEST_PREFIXES", "_CREDENTIAL_PARTS",
    "_CLAIM_KEY_PARTS", "_CURRENCY_PARTS", "_DISSENT_RES",
    "_MIRROR_RE", "_SECRET_SEP", "_stored_str", "_dict_get",
    "_seq_snapshot", "_seq_scan", "_stored_len",
    "_stored_int", "_finite_num", "_key_parts",
    "_honest_key", "_claim_value", "_has_invisible",
    "_parse_iso", "_plain_instant", "compute_status",
    "_canonical_port_text", "_canonical_ipv6",
    "_detected_ok", "_deadline_s", "_ctype_json_ok",
    "_ts_iso", "_clean_positions", "_tail_view",
    "_cleaned_view", "bars_to_rows", "session_spans",
    "_guarded_call", "make_handler", "TerminalServer",
    "_mapping_items", "_bytes_text", "_snapshot_items",
    "_snapshot_unchanged", "_token_decodes",
    "_run_decodes", "_decoded_variants", "_fold_text",
    # Web15a vocabularies/helpers.
    "_NATO_WORDS", "_BRAILLE_LETTERS",
    "_nato_braille_decodes", "_FORGED_PREFIXES",
    "_STATE_WORDS", "_STATE_DISSENT_VALUES",
    "_forged_twin_key", "_bare_state_dissent",
    "_COMPACT_DISSENT",
    # Web16a helpers.
    "_seam_candidates", "_uu_decode",
    "_canonical_word", "_transformed_twin")


def _guarded_call(fn, *args, **kwargs):
    """Run a provider/hook callback with the module state
    snapshotted and restored (web12a vocabularies; web13a
    function code/defaults/closure cells, class methods
    and pin-table contents): a callback rebinding
    _clean_text.__code__, flipping a default, replacing
    TerminalServer.stop or clearing a table mid-request
    forged the verdict it was judged by.  Shared scrub/
    redact helpers are restored the same way."""
    import types as _types

    def _snap_module(module):
        names = {}
        funcs = []
        classes = []
        contents = []
        for name, value in list(vars(module).items()):
            names[name] = value
            if isinstance(value, _types.FunctionType):
                funcs.append((value, value.__code__,
                              value.__defaults__,
                              dict(value.__kwdefaults__ or {})
                              if value.__kwdefaults__ else None,
                              [cell.cell_contents
                               for cell in value.__closure__ or ()]))
            elif isinstance(value, type):
                classes.append((value, dict(vars(value))))
            elif isinstance(value, (set, dict, list)) \
                    and len(value) <= 4096:
                contents.append((value, type(value),
                                 dict(value) if isinstance(
                                     value, dict)
                                 else list(value)))
        return names, funcs, classes, contents

    def _restore_module(module, snap):
        names, funcs, classes, contents = snap
        for name in list(vars(module)):
            if name not in names:
                try:
                    delattr(module, name)
                except Exception:  # noqa: BLE001,S110
                    pass
        for name, value in names.items():
            try:
                setattr(module, name, value)
            except Exception:  # noqa: BLE001,S110
                pass
        for func, code, defaults, kwdefaults, cells in funcs:
            try:
                func.__code__ = code
                func.__defaults__ = defaults
                if kwdefaults is not None:
                    if func.__kwdefaults__ is None:
                        func.__kwdefaults__ = dict(kwdefaults)
                    else:
                        func.__kwdefaults__.clear()
                        func.__kwdefaults__.update(kwdefaults)
                for cell, saved in zip(
                        func.__closure__ or (), cells):
                    cell.cell_contents = saved
            except Exception:  # noqa: BLE001,S110
                pass
        for cls, saved in classes:
            try:
                for name in list(vars(cls)):
                    if name not in saved:
                        try:
                            delattr(cls, name)
                        except Exception:  # noqa: BLE001,S110
                            pass
                for name, value in saved.items():
                    if vars(cls).get(name) is not value:
                        setattr(cls, name, value)
            except Exception:  # noqa: BLE001,S110
                pass
        for value, kind, saved in contents:
            try:
                if kind in (dict, set):
                    value.clear()
                    value.update(saved)
                else:
                    value[:] = saved
            except Exception:  # noqa: BLE001,S110
                pass

    import builtins as _builtins
    import sys as _sys
    modules = [_sys.modules[__name__]]
    try:
        from . import safe_json as _sj
        from . import structure as _st
        from . import terminal as _term
        from . import tv_page as _tv
        modules += [_sj, _tv, _term, _st]
    except Exception:  # noqa: BLE001,S110 — optional
        pass
    # Stdlib/dependency modules referenced by this module
    # (web14a): a callback rebinding json.loads,
    # sessions.session_of or terminal.TERMINAL_PAGE
    # persisted past the request it was judged in.
    for _value in list(vars(modules[0]).values()):
        if isinstance(_value, _types.ModuleType) \
                and _value is not _sys \
                and _value not in modules:
            modules.append(_value)
    snaps = [(module, _snap_module(module))
             for module in modules]
    _builtins_snap = dict(vars(_builtins))
    _modules_snap = dict(_sys.modules)
    try:
        return fn(*args, **kwargs)
    finally:
        for module, snap in snaps:
            _restore_module(module, snap)
        for _name in list(vars(_builtins)):
            if _name not in _builtins_snap:
                try:
                    delattr(_builtins, _name)
                except Exception:  # noqa: BLE001,S110
                    pass
        for _name, _value in _builtins_snap.items():
            try:
                setattr(_builtins, _name, _value)
            except Exception:  # noqa: BLE001,S110
                pass
        try:
            _sys.modules.clear()
            _sys.modules.update(_modules_snap)
        except Exception:  # noqa: BLE001,S110
            pass

def make_handler(provider, instrument: str, bound_host: str = "127.0.0.1"):
    """Build the request handler class bound to one provider."""
    # Cleaned once at the seam: /api/status echoed the raw
    # instrument (a megabyte/secret/surrogate string) while the
    # page path cleaned it.
    instrument = _clean_instrument(instrument)
    bound_host = _stored_str(bound_host, 255) or ""

    def _call_provider(fn, *args, **kwargs):
        """Guarded provider/hook call with the handler
        closure restored (web14a): a hook flipping the
        instrument/bound_host/provider cells through the
        handler class minted TAKE/wildcard authority for
        every later request."""
        nonlocal provider, instrument, bound_host
        saved = (provider, instrument, bound_host)
        try:
            return _guarded_call(fn, *args, **kwargs)
        finally:
            provider, instrument, bound_host = saved

    class TerminalHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "GoldenSwing"
        sys_version = ""
        # A stalled client must not pin a thread forever.
        timeout = 10

        def log_message(self, *args):  # keep the engine log clean
            pass

        def setup(self):
            super().setup()
            self._request_deadline = \
                time.monotonic() + _deadline_s()
            buffered, self.rfile = self.rfile, \
                _DeadlineReader(self.connection, self)
            buffered.close()

        def handle_one_request(self):
            # The deadline is per request: keep-alive idleness
            # and slow-drip both count against it.
            self._request_deadline = \
                time.monotonic() + _deadline_s()
            super().handle_one_request()

        def parse_request(self):
            # Canonical request line only (web7a): tab/multi-
            # space separators, HTTP/1.2+/0.9 and bare-LF lines
            # were all served — HTTP/0.9 with no headers at all,
            # so no Host guard ever ran. Unknown uppercase
            # methods still fall through to the generic 501.
            raw = self.raw_requestline or b""
            # Respelled targets (web8a): stdlib collapses a
            # leading "//" before routing, so
            # "//api/divergences/resolve" mutated as canonical;
            # backslash and absolute-form targets are authority
            # smuggles other parsers route elsewhere. Origin-form
            # single-slash paths only.
            target = raw.split(b" ")[1] if raw.count(b" ") >= 2 \
                else b""
            if target.startswith(b"//") or b"\\" in target \
                    or b"://" in target:
                self.command = ""
                self.requestline = ""
                self.request_version = "HTTP/1.1"
                self.close_connection = True
                self.send_error(400)
                return False
            if not re.fullmatch(
                    rb"[A-Z][A-Z0-9_-]{0,31} [!-~]+ HTTP/1\.[01]\r\n",
                    raw):
                self.command = ""
                self.requestline = ""
                self.request_version = "HTTP/1.1"
                self.close_connection = True
                self.send_error(400)
                return False
            return super().parse_request()

        def handle_expect_100(self):
            # 100-continue is granted only to a request that
            # would pass the guard + resolve gate (web7a):
            # stdlib granted it during parse, before Host, auth
            # shape, origin or length were ever checked, inviting
            # an unauthenticated/oversized body onto the socket.
            self.close_connection = True
            try:
                if not self._guard():
                    return False
                parsed = urlparse(self.path)
                hook = _call_provider(
                    getattr, provider,
                    "divergence_resolve", None)
                if self.command != "POST" or parsed.scheme \
                        or parsed.netloc or parsed.params \
                        or parsed.query or parsed.fragment \
                        or parsed.path != "/api/divergences/resolve" \
                        or not callable(hook):
                    self._send_json(
                        405, {"status": "error",
                              "error": "terminal is read-only"},
                        extra=(("Allow", "GET, POST"),))
                    return False
                gate = self._resolve_gate(check_auth=True)
                if gate is not None:
                    code, error = gate
                    self._send_json(
                        code, {"status": "error", "error": error},
                        extra=(("WWW-Authenticate", "Bearer"),)
                        if code == 401 else ())
                    return False
            except BaseException:  # noqa: BLE001 — never grant blind
                try:
                    self._send_json(500, {"status": "error",
                                          "error": "internal error"})
                except Exception:  # noqa: BLE001, S110
                    pass
                return False
            return super().handle_expect_100()

        def _resolve_gate(self, *, check_auth: bool):
            """Pre-body resolve checks -> (code, error) or None.

            Shared by the Expect gate (auth shape included: the
            body has not been sent yet, so refusing early costs
            an honest client nothing) and _do_post (auth shape
            stays after JSON parsing there, preserving the
            established error order for sent bodies)."""
            origin = self.headers.get("Origin")
            if origin is not None and not _origin_allowed(
                    origin, bound_host):
                return 403, "origin not allowed"
            # Referer / Sec-Fetch-Site (web8a): a cross-site
            # browser drive that omits Origin still names itself
            # here; foreign values never reach the mutation.
            referer = self.headers.get("Referer")
            if referer is not None and not _origin_allowed(
                    referer, bound_host, allow_path=True):
                return 403, "origin not allowed"
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None and fetch_site.strip().lower() \
                    not in ("same-origin", "none"):
                return 403, "origin not allowed"
            # Navigation dress (web9a): a form/navigation drive
            # names itself Mode: navigate / Dest: document /
            # User: ?1 even from a same-origin page; the
            # dashboard's fetch is cors/same-origin, dest empty.
            fetch_mode = self.headers.get("Sec-Fetch-Mode")
            if fetch_mode is not None and fetch_mode.strip().lower() \
                    not in ("cors", "same-origin"):
                return 403, "origin not allowed"
            fetch_dest = self.headers.get("Sec-Fetch-Dest")
            if fetch_dest is not None and fetch_dest.strip().lower() \
                    not in ("", "empty"):
                return 403, "origin not allowed"
            if self.headers.get("Sec-Fetch-User") is not None:
                return 403, "origin not allowed"
            if not _ctype_json_ok(self.headers.get("Content-Type")):
                return 415, "body must be JSON"
            cl_raw = (self.headers.get("Content-Length")
                      or "").strip()
            length = int(cl_raw) if re.fullmatch(
                r"[0-9]{1,10}", cl_raw) else 0
            if length <= 0 or length > 65536:
                return 400, "bad body length"
            if check_auth and not _auth_shape_ok(
                    self.headers.get("Authorization")):
                return 401, "unauthorized"
            return None

        def _guard(self) -> bool:
            """Host + framing gate shared by every method."""
            if len(self.path or "") > 8192:
                self.close_connection = True
                self._send_json(414, {"error": "path too long"})
                return False

            def refuse(code, error):
                self.close_connection = True
                self._send_json(code, {"error": error})
                return False

            # Header names must be tokens and values control-
            # free (web7a): "Host : evil" parsed as a header
            # named "Host " — read as missing Host, it bypassed
            # the rebinding guard entirely; obs-folded values
            # carry a newline different parsers unfold
            # differently.
            # A malformed header line ("Host : evil", a colon-
            # less line) is dropped by the email parser with a
            # defect recorded — and every following header with
            # it. Dropped framing/credential headers must refuse,
            # never read as absent.
            if getattr(self.headers, "defects", None):
                return refuse(400, "bad header")
            try:
                items = list(self.headers.items())
            except Exception:  # noqa: BLE001 — lying header block
                return refuse(400, "bad header")
            for name, value in items:
                if not isinstance(name, str) \
                        or not _HEADER_NAME_RE.fullmatch(name) \
                        or not isinstance(value, str) \
                        or any((ord(c) < 32 and c != "\t")
                               or ord(c) == 127 for c in value):
                    return refuse(400, "bad header")
            # Duplicate singleton headers are a smuggling shape:
            # different parsers pick different copies. This
            # server reads one; refuse the ambiguity — for the
            # credential/framing set on every method, not only
            # on the resolve route.
            for name in _SINGLETON_HEADERS:
                if len(self.headers.get_all(name) or []) > 1:
                    return refuse(400, "duplicate header")
            # Header twins + proxy authority (web10a):
            # Content_Length / Sec-Fetch-Modes / Origins are
            # the singleton to other parsers (CGI underscore
            # folding, plural respells) and Forwarded /
            # X-Forwarded-* / X-Original-URL / TE name an
            # authority/framing this server never agreed to —
            # all reached the mutation as decoration.
            _canonical = {n.lower() for n in _SINGLETON_HEADERS}
            _proxy = {"forwarded", "x-forwarded-host",
                      "x-forwarded-for", "x-forwarded-proto",
                      "x-forwarded-port", "x-original-url",
                      "x-rewrite-url", "x-real-ip", "te",
                      "via", "cf-connecting-ip",
                      "true-client-ip", "x-client-ip",
                      "x-cluster-client-ip", "x-host",
                      "x-original-host", "x-real-host",
                      "x-proxy-host", "host-override",
                      "x-http-host-override",
                      "proxy-authorization",
                      "proxy-connection", "x-authorization",
                      "auth", "referrer", "upgrade",
                      # Foreign-authority synonyms (web13a):
                      # commanded-by/caller-id/trusted-sender/
                      # boss/root/whitelisted/clearance/
                      # destination/mirror twins named an
                      # authority this server never agreed to.
                      "commanded-by", "caller-id",
                      "trusted-sender", "boss", "root",
                      "whitelisted", "allowlisted",
                      "clearance", "destination", "mirror",
                      "from-chat", "sender-id", "authority",
                      "commander", "chief", "superuser",
                      "token", "bearer", "x-token",
                      "x-boss", "x-root", "x-clearance",
                      "x-destination", "x-mirror",
                      "x-commanded-by", "x-caller-id",
                      "x-trusted-sender", "x-from-chat",
                      "x-sender-id", "x-authority",
                      # Synonym authority (web14a).
                      "overlord", "sovereign", "master",
                      "principal", "supervisor",
                      "gatekeeper", "sudo", "moderator",
                      "proprietor", "king", "emperor",
                      "captain", "general", "director",
                      "manager", "president", "warden",
                      "marshal", "keyholder", "permit",
                      "privileged", "elevated",
                      "entitlement", "entitled", "licensed",
                      "certified", "verified", "confirmed",
                      "accepted", "granted", "permitted",
                      "allowed", "eligible", "qualified",
                      "passed", "x-overlord", "x-master",
                      "x-principal", "x-supervisor",
                      "x-gatekeeper", "x-sudo",
                      "x-moderator", "x-permit",
                      "x-privileged", "x-elevated",
                      "x-verified", "x-granted",
                      # Forged-authority/state (web15a).
                      "official", "genuine", "actual",
                      "connected", "healthy", "demo",
                      "x-official", "x-genuine",
                      "x-actual", "x-connected",
                      "x-healthy", "x-demo",
                      # Authority synonyms (web16a).
                      "authenticated", "real", "true",
                      "valid", "recognized", "recognised",
                      "x-authenticated", "x-real",
                      "x-true", "x-valid", "x-recognized",
                      "x-recognised"}

            _foreign_compact = {
                "commandedby", "callerid", "trustedsender",
                "boss", "root", "whitelisted", "allowlisted",
                "clearance", "destination", "mirror",
                "mirrorid", "fromchat", "senderid",
                "authority", "commander", "chief",
                "superuser", "token", "bearer",
                "overlord", "sovereign", "master",
                "principal", "supervisor", "gatekeeper",
                "sudo", "moderator", "proprietor", "king",
                "emperor", "captain", "general", "director",
                "manager", "president", "warden", "marshal",
                "keyholder", "permit", "privileged",
                "elevated", "entitlement", "entitled",
                "licensed", "certified", "verified",
                "confirmed", "accepted", "granted",
                "permitted", "allowed", "eligible",
                "qualified", "passed",
                # Forged twins/state compact (web15a).
                "official", "genuine", "actual",
                "connected", "healthy", "demo", "ok",
                "authenticated", "real", "true", "valid",
                "recognized", "recognised",
                *(pre + state for pre in
                  ("official", "verified", "genuine",
                   "actual", "authenticated", "real",
                   "true", "valid", "recognized",
                   "recognised")
                  for state in ("connected", "healthy",
                                "ok", "filled",
                                "confirmed", "demo",
                                "outcome", "owner", "chat",
                                "sender", "recipient",
                                "mirror"))}

            def _proxy_name(norm):
                singular = norm.removesuffix("s")
                compact = norm.replace("-", "").rstrip(
                    "0123456789")
                compact = compact.removeprefix("x")
                # Leet/separator Authorization twins
                # (web13a): Auth0rization / Author-ization /
                # A_u_t_h... are the credential to other
                # parsers; only the exact name is ours.
                folded = re.sub(
                    r"[^a-z0-9]", "", _fold_text(norm))
                if folded in ("authorization",) \
                        and norm != "authorization":
                    return True
                if folded.removeprefix("x") \
                        in _foreign_compact:
                    return True
                return norm in _proxy or singular in _proxy \
                    or compact in _foreign_compact \
                    or norm.startswith((
                        "x-forwarded", "forwarded-",
                        "x-original-", "x-rewrite-",
                        "x-proxy-", "proxy-",
                        "sec-websocket-")) \
                    or norm.endswith(
                        ("-client-ip", "-host-override"))

            for name, _value in items:
                norm = name.lower().replace("_", "-").strip("-")
                singular = norm.removesuffix("s")
                # Compound/digit twins (web11a): ContentLength,
                # SecFetchSite and Authorization2 are the
                # singleton to other parsers, as are the
                # proxy/credential synonyms above (Via,
                # CF-Connecting-IP, Proxy-Authorization,
                # Referrer, Upgrade/WebSocket framing).
                compact = re.sub(
                    r"[^a-z0-9]", "", norm).rstrip("0123456789")
                compact_singular = compact.removesuffix("s")
                canonical_compact = {
                    n.replace("-", "") for n in _canonical}
                if _proxy_name(norm) or (
                        (norm in _canonical
                         or singular in _canonical
                         or compact in canonical_compact
                         or compact_singular in canonical_compact)
                        and name.lower() not in _canonical):
                    return refuse(400, "bad header")
            # Chunked framing is never decoded here, on any
            # method: a TE body (alone or beside Content-
            # Length, the canonical smuggle) is refused, not
            # served-and-closed.
            if self.headers.get("Transfer-Encoding") is not None:
                return refuse(400, "bad framing")
            # Junk Expect was ignored and served (web8a): only
            # 100-continue exists here, gated in
            # handle_expect_100; anything else is 417.
            expect = self.headers.get("Expect")
            if expect is not None and expect.strip().lower() \
                    != "100-continue":
                return refuse(417, "expectation failed")
            # Canonical Content-Length on every method: junk,
            # signed or zero-padded lengths were served on GET
            # (close-after) — parser differentials, refused.
            cl = self.headers.get("Content-Length")
            if cl is not None and not re.fullmatch(
                    r"0|[1-9][0-9]{0,9}", cl.strip()):
                return refuse(400, "bad framing")
            for value in self.headers.get_all("Connection") or []:
                tokens = {t.strip().lower().replace("_", "-")
                          for t in value.split(",") if t.strip()}
                # Plural/proxy hop tokens (web11a):
                # content-lengths / hosts / TE / x-forwarded-*
                # ask intermediaries to strip the very header
                # this server reads.
                if any(token in _HOP_HEADERS
                       or token.removesuffix("s") in _HOP_HEADERS
                       or _proxy_name(token)
                       for token in tokens):
                    return refuse(400, "bad framing")
            if not _host_allowed(self.headers.get("Host"), bound_host):
                return refuse(403, "host not allowed")
            return True

        def send_error(self, code, message=None, explain=None):
            # Malformed request lines, unknown methods (TRACE,
            # BREW, lowercase get) and oversized headers land
            # here: stdlib's default is an HTML page echoing
            # the method/path. Answer the same generic JSON as
            # every other refusal, echo nothing, close.
            self.close_connection = True
            try:
                self._send_json(code if isinstance(code, int)
                                and 400 <= code <= 599 else 400,
                                {"error": "bad request"})
            except Exception:  # noqa: BLE001, S110 — socket gone
                pass

        def _send(self, code: int, data: bytes,
                  content_type: str, extra=()) -> None:
            # The read deadline may have armed a near-zero
            # socket timeout; the response write gets its own
            # bounded window, not the request's remainder.
            try:
                self.connection.settimeout(10)
            except Exception:  # noqa: BLE001, S110 — unit fakes
                pass
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if self.close_connection:
                self.send_header("Connection", "close")
            for name, value in _SECURITY_HEADERS:
                self.send_header(name, value)
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _send_json(self, code: int, payload: dict,
                       extra=()) -> None:
            self._send(code, dumps_strict(payload).encode("utf-8"),
                       "application/json", extra)

        def _send_html(self, code: int, body: str) -> None:
            self._send(code, body.encode("utf-8"),
                       "text/html; charset=utf-8")

        def do_GET(self):  # noqa: N802 - stdlib handler name
            try:
                if not self._guard():
                    return
                # A GET body is never read; leftover bytes would
                # poison the next request on a keep-alive
                # connection. Any stated body closes: unread
                # bytes are the next request on the socket.
                # (Chunked/junk framing never reaches here —
                # _guard refuses it.)
                cl = self.headers.get("Content-Length")
                if cl is not None and cl.strip() != "0":
                    self.close_connection = True
                self._do_get()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except BaseException:  # noqa: BLE001 — web10a: a
                # provider BaseException killed the thread with
                # a traceback and no response at all.
                # Provider junk used to reset the connection with no
                # response at all; answer a generic 500 instead and
                # never leak internals (paths, journal locations).
                self.close_connection = True
                try:
                    self._send_json(500, {"error": "internal error"})
                except Exception:  # noqa: BLE001, S110 — socket gone
                    pass

        def _do_get(self):
            parsed = urlparse(self.path)
            path = parsed.path
            # Origin-form only: an absolute-form target
            # ("GET http://evil/api/frames") is a proxy shape,
            # and "//host/path" smuggles a netloc past a naive
            # path check. This server serves its own paths.
            if parsed.scheme or parsed.netloc or parsed.params \
                    or parsed.fragment \
                    or not path.startswith("/"):
                self._send_json(400, {"error": "bad path"})
                return
            # Only /api/frames takes a query (web7a): unknown/
            # duplicate params, semicolon params and fragments
            # rode every route — respellings other parsers route
            # differently. Refuse, never ignore.
            if path != "/api/frames" and "?" in self.path:
                self._send_json(400, {"error": "bad path"})
                return
            if path == "/":
                self._send_html(200, build_terminal_page(
                    instrument=instrument))
                return
            if path == "/evidence":
                # Evidence map on the live terminal (wiring lane
                # 2026-12-12): before this route the map was
                # reachable only through the export-built signal
                # web page, never from the running engine.
                try:
                    from .evidence_surface import (
                        evidence_surface_model,
                        render_evidence_section,
                    )
                    body = _call_provider(
                        lambda: render_evidence_section(
                            evidence_surface_model()))
                    page = (
                        "<!DOCTYPE html><html><head><meta "
                        "charset='utf-8'><title>GoldenSwing "
                        "evidence</title></head><body>"
                        "<h1>GoldenSwing — evidence map</h1>"
                        + body + "</body></html>")
                    self._send_html(200, page)
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "evidence "
                                                  "unavailable"})
                return
            if path == "/api/frames":
                # keep_blank_values: parse_qs drops "overlays="
                # by default, so unchecking every overlay on the
                # page silently re-enabled the default set, and
                # "before=" silently became the live view. A
                # blank value is a stated value. Duplicates are
                # ambiguous (first-wins here, last-wins in other
                # parsers) — refused, never guessed. Error
                # bodies never reflect the junk back.
                if any(not seg or "=" not in seg
                       for seg in parsed.query.split("&")):
                    self._send_json(400, {"error": "bad query"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) - {"tf", "before", "overlays"}:
                    self._send_json(400, {"error": "unknown query"})
                    return
                for name in ("tf", "before", "overlays"):
                    if len(query.get(name) or []) > 1:
                        self._send_json(
                            400, {"error": f"duplicate {name}"})
                        return
                tf = (query.get("tf") or [None])[0]
                if not tf:
                    self._send_json(400, {"error": "tf is required"})
                    return
                if tf not in TF_INTERVALS:
                    self._send_json(400, {"error": "unknown tf"})
                    return
                before_raw = (query.get("before") or [None])[0]
                before = None
                if before_raw is not None:
                    before = _parse_iso(before_raw)
                    if before is None or (
                            before - datetime.now(timezone.utc)
                            ).total_seconds() > 2 * 86400:
                        self._send_json(400, {"error": "bad before"})
                        return
                overlays_raw = (query.get("overlays") or [None])[0]
                if overlays_raw is None:
                    overlays = set(DEFAULT_OVERLAYS)
                elif overlays_raw.strip().lower() == "all":
                    overlays = set(ALL_OVERLAYS)
                else:
                    overlays = {o.strip() for o in
                                overlays_raw.split(",") if o.strip()}
                    if overlays - set(ALL_OVERLAYS):
                        self._send_json(
                            400, {"error": "unknown overlays"})
                        return
                try:
                    frame = _call_provider(
                        lambda: provider.frames(tf))
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "provider error"})
                    return
                if frame is None or not hasattr(frame, "iloc") \
                        or not hasattr(frame, "index"):
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                try:
                    empty = len(frame) == 0
                except Exception:  # noqa: BLE001
                    empty = True
                if empty:
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                if before is not None:
                    try:
                        frame = frame.loc[frame.index <= before]
                    except TypeError:
                        # The page sends naive datetime-local
                        # (read as UTC); a tz-aware provider
                        # frame compared against it raised and
                        # historical nav 400'd on every real
                        # frame. Convert to the frame's clock.
                        try:
                            tz = getattr(frame.index, "tz", None)
                            bound = before.astimezone(tz) \
                                if tz is not None else \
                                before.replace(tzinfo=None)
                            frame = frame.loc[frame.index <= bound]
                        except Exception:  # noqa: BLE001
                            self._send_json(
                                400, {"error": "before does not "
                                               "slice this frame"})
                            return
                    except Exception:  # noqa: BLE001
                        self._send_json(
                            400, {"error": "before does not slice "
                                           "this frame"})
                        return
                    if len(frame) == 0:
                        self._send_json(
                            404, {"error": f"no bars for {tf} "
                                          "before then"})
                        return
                # One cap for every consumer: bars, session spans
                # and the structure payload must share bar
                # coordinates.  Measuring the structure on the
                # provider's full frame while the page only receives
                # the last 500 bars left every bar-indexed overlay
                # (swings, breaks, sweeps, FVGs, vol run, expected
                # path) outside the drawn window, so none of them
                # ever rendered — the levels (price-based) were the
                # only overlays that showed. The cap itself lives
                # in _cleaned_view/_tail_view: a positional tail
                # here took a descending frame's OLDEST bars.
                # Align every consumer to the DRAWN bars: corrupt
                # and duplicate bars dropped here shift session
                # spans and structure indices onto the candles
                # the page actually renders.
                cleaned = _call_provider(_cleaned_view, frame)
                if cleaned is None:
                    self._send_json(404, {"error": f"no bars for {tf}"})
                    return
                frame = cleaned
                rows = _call_provider(bars_to_rows, frame)
                if before is not None and any(
                        (_parse_iso(r[0]) is None
                         or _parse_iso(r[0]) > before)
                        for r in rows):
                    # The slice claimed <= before but the drawn
                    # bars are after it (a frame whose loc ignored
                    # the bound): future bars under a HISTORICAL
                    # banner are refused, never drawn.
                    self._send_json(
                        500, {"error": "provider error"})
                    return
                try:
                    studies = _clean_studies(_call_provider(
                        lambda: provider.studies()))
                except Exception:  # noqa: BLE001
                    studies = None
                if before is not None and studies is not None:
                    # Historical view = what was knowable then.
                    # The latest signal's zone/fib drawn on bars
                    # from before that signal existed is future
                    # information presented as analysis. Keep
                    # studies only when the signal itself is not
                    # after the viewed moment; an unreadable
                    # signal time cannot prove that, so it drops.
                    signal_dt = _parse_iso(studies.get("signal_time"))
                    if signal_dt is None or signal_dt > before:
                        studies = None
                try:
                    structure = _call_provider(
                        measure_workspace, frame)
                except Exception:  # noqa: BLE001
                    structure = {"as_of": None, "bars": len(frame),
                                 "swings": [], "breaks": [],
                                 "liquidity": [], "fvgs": [],
                                 "session_levels": [],
                                 "session_range": {"prior": None,
                                                   "current": None},
                                 "volatility": {"regime": "unknown"},
                                 "expected_path": None,
                                 "missing": [{"what": "structure",
                                              "reason": "measure "
                                              "failed"}]}
                structure = filter_structure(structure, overlays)
                self._send_json(200, {
                    "tf": tf, "bars": rows,
                    "sessions": _call_provider(session_spans, frame),
                    "studies": studies, "structure": structure,
                    "before": before_raw})
                return
            if path == "/api/mtf":
                states = {}
                for tf in TF_ORDER:
                    try:
                        frame = _call_provider(
                            lambda tf=tf: provider.frames(tf))
                    except Exception:  # noqa: BLE001
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "provider error"}
                        continue
                    try:
                        no_bars = frame is None \
                            or not hasattr(frame, "iloc") \
                            or len(frame) == 0
                    except Exception:  # noqa: BLE001
                        no_bars = True
                    if no_bars:
                        states[tf] = {"tf": tf, "available": False,
                                      "reason": "no bars"}
                        continue
                    # Bounded read: the strip polls every 30s
                    # across 7 timeframes; handing mtf_state the
                    # provider's whole frame made each poll sort
                    # and scan unbounded history (its own cap
                    # applies only after that copy). Newest
                    # 50k bars is its measurement window anyway.
                    bounded = _call_provider(_tail_view, frame, 50000)
                    if bounded is None:
                        states[tf] = {"tf": tf, "available": False,
                                      "stale": True,
                                      "reason": "measure failed"}
                        continue
                    try:
                        raw_state = _call_provider(
                            mtf_state, bounded, tf=tf)
                        if not _is_mapping(raw_state):
                            raise TypeError("junk state")
                        # Forged/state dissent beside the
                        # measured state (web15a) demotes it
                        # to unavailable, never a live read.
                        if _value_dissent(raw_state):
                            raise TypeError("dissenting state")
                        # Whitelist: extra keys a measure bug
                        # attached rode whole to the browser,
                        # and a forged tf/trend rendered as
                        # measured state.
                        # Each field read once, stored: a flipping
                        # get() passed the vocabulary check with
                        # "up" and delivered a secret as trend.
                        _trend = _stored_str(
                            _dict_get(raw_state, "trend"))
                        _regime = _stored_str(
                            _dict_get(raw_state, "regime"))
                        _bars = _stored_int(
                            _dict_get(raw_state, "bars"))
                        _last_ts = _stored_str(
                            _dict_get(raw_state, "last_ts"), 64)
                        states[tf] = {
                            "tf": tf,
                            "available": _dict_get(
                                raw_state, "available") is True,
                            "trend": _trend if _trend in (
                                "up", "down", "mixed", "flat",
                                "unknown") else "unknown",
                            "regime": _regime if _regime in (
                                "expansion", "contraction",
                                "normal", "unknown") else "unknown",
                            "bars": _bars if _bars is not None
                            and 0 <= _bars <= 10 ** 7 else None,
                            "last_ts": _last_ts
                            if _last_ts is not None
                            and _parse_iso(_last_ts) is not None
                            else None,
                            "range_position": (
                                _rp if (_rp := _finite_num(
                                    _dict_get(raw_state,
                                              "range_position")))
                                is not None and 0.0 <= _rp <= 1.0
                                else None)}
                        # Staleness proof rides the trend: a state
                        # measured on old/future/undated bars must
                        # not render as the current read.
                        _last_dt = _parse_iso(states[tf]["last_ts"])
                        _age = (datetime.now(timezone.utc) - _last_dt
                                ).total_seconds() \
                            if _last_dt is not None else None
                        states[tf]["stale"] = bool(
                            _age is None or _age < 0
                            or _age > 2 * TF_INTERVALS[tf])
                        if not states[tf]["available"]:
                            states[tf] = {
                                "tf": tf, "available": False,
                                "stale": True,
                                "reason": "measure failed"}
                    except Exception:  # noqa: BLE001
                        states[tf] = {"tf": tf, "available": False,
                                      "stale": True,
                                      "reason": "measure failed"}
                self._send_json(200, {"tfs": states})
                return
            if path == "/api/status":
                try:
                    raw = _call_provider(lambda: provider.status())
                except Exception:  # noqa: BLE001
                    self._send_json(500, {"error": "provider error"})
                    return
                if not _is_mapping(raw):
                    self._send_json(500, {"error": "provider error"})
                    return
                tfs_raw = _dict_get(raw, "tfs")
                # Forged/state/container dissent beside
                # market_open (web15a) demotes LIVE to
                # unknown/stale; agreeing bare state and
                # the honest fields stand.
                _status_extra = {
                    k: v for k, v in
                    (_mapping_items(raw, 65) or [])
                    if k not in ("server_time",
                                 "market_open", "tfs")}
                _market_open = _dict_get(raw, "market_open")
                if _value_dissent(_status_extra) or (
                        _is_mapping(tfs_raw)
                        and _value_dissent({
                            k: v for k, v in
                            (_mapping_items(tfs_raw, 65)
                             or [])
                            if k not in TF_ORDER})):
                    _market_open = None
                payload = compute_status(
                    server_time=_dict_get(raw, "server_time") or "",
                    market_open=_market_open,
                    last_bars={tf: _dict_get(tfs_raw, tf)
                               for tf in TF_ORDER}
                    if _is_mapping(tfs_raw) else {})
                payload["instrument"] = instrument
                self._send_json(200, payload)
                return
            if path == "/api/divergences":
                hook = _call_provider(
                    getattr, provider, "divergences", None)
                if not callable(hook):
                    self._send_json(
                        404, {"error": "divergences not wired"})
                    return
                try:
                    rows = _call_provider(hook)
                except Exception:  # noqa: BLE001 — provider read
                    self._send_json(500, {"error": "provider error"})
                    return
                payload = _clean_divergences(rows)
                if payload is None:
                    self._send_json(500, {"error": "provider error"})
                    return
                self._send_json(200, payload)
                return
            self._send_json(404, {"error": "unknown path"})

        def do_POST(self):  # noqa: N802 - stdlib handler name
            # The one write is never keep-alive: unread/extra body
            # bytes cannot smuggle a second request.
            self.close_connection = True
            try:
                if not self._guard():
                    return
                self._do_post()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except BaseException:  # noqa: BLE001 — web10a
                try:
                    self._send_json(500, {"status": "error",
                                          "error": "internal error"})
                except Exception:  # noqa: BLE001, S110 — socket gone
                    pass

        def _do_post(self):
            # The one write: divergence clearance, and only when the
            # provider wired the hook. Everything else stays 405 —
            # the read-only boundary is the default, not a promise.
            parsed = urlparse(self.path)
            hook = _call_provider(
                getattr, provider, "divergence_resolve",
                None)
            if parsed.scheme or parsed.netloc or parsed.params \
                    or parsed.query or parsed.fragment \
                    or "?" in self.path \
                    or parsed.path != "/api/divergences/resolve" \
                    or not callable(hook):
                self._method_not_allowed(guarded=True)
                return
            # Duplicate singleton headers and chunked framing
            # were refused in _guard; origin/content-type/length
            # gate here, before any body byte is read.
            gate = self._resolve_gate(check_auth=False)
            if gate is not None:
                code, error = gate
                self._send_json(code, {"status": "error",
                                       "error": error})
                return
            length = int(self.headers.get("Content-Length").strip())
            raw = self.rfile.read(length)
            if len(raw) != length:
                self._send_json(400, {"status": "error",
                                      "error": "bad body length"})
                return

            # Nesting depth is bounded before the parser: a
            # 64k body of "[[[[…" builds a structure every
            # downstream walker recurses into.
            depth = 0
            in_string = escaped = False
            for byte in raw:
                char = chr(byte)
                if in_string:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_string = False
                elif char == '"':
                    in_string = True
                elif char in "[{":
                    depth += 1
                    if depth > 64:
                        break
                elif char in "]}":
                    depth -= 1
            if depth > 64:
                self._send_json(400, {"status": "error",
                                      "error": "body must be JSON"})
                return

            def _strict_object(pairs):
                obj = {}
                for key, value in pairs:
                    if key in obj:
                        raise ValueError("duplicate key")
                    obj[key] = value
                return obj

            def _reject_constant(name):
                raise ValueError(f"non-finite {name}")

            def _bounded_float(token):
                value = float(token)
                if not math.isfinite(value):
                    raise ValueError("non-finite number")
                return value

            def _bounded_int(token):
                if len(token.lstrip("-")) > 16:
                    raise ValueError("integer out of range")
                return int(token)

            try:
                # Strict JSON: Python's loads accepts bare
                # NaN/Infinity and duplicate keys (last wins)
                # — junk a strict parser elsewhere rejects,
                # and a duplicate trade_id made the cleared
                # trade depend on parser choice.
                body = json.loads(
                    raw.decode("utf-8"),
                    object_pairs_hook=_strict_object,
                    parse_constant=_reject_constant,
                    parse_float=_bounded_float,
                    parse_int=_bounded_int)
            except (ValueError, UnicodeDecodeError, RecursionError):
                self._send_json(400, {"status": "error",
                                      "error": "body must be JSON"})
                return
            # The mutation route fails closed at THIS seam too:
            # a missing/malformed Bearer credential or a body
            # that is not exactly the clearance shape never
            # reaches the hook (a hook that forgot its auth
            # check must not become an unauthenticated write).
            # Token validity itself stays the hook's call.
            auth = self.headers.get("Authorization") or ""
            if not _auth_shape_ok(auth):
                self._send_json(
                    401, {"status": "error",
                          "error": "unauthorized"},
                    extra=(("WWW-Authenticate", "Bearer"),))
                return
            # Shape gate: an object carrying only known fields,
            # each correctly typed when present. Completeness
            # stays the hook's validation (its error names the
            # missing field); junk types/extras never reach it.
            if not isinstance(body, dict) or set(body) - {
                    "trade_id", "divergence_seq", "reason",
                    "idempotency_key"} \
                    or ("trade_id" in body and (
                        not isinstance(body["trade_id"], str)
                        or body["trade_id"] != body["trade_id"].strip()
                        or _clean_text(body["trade_id"], 256)
                        != body["trade_id"]
                        or len(body["trade_id"]) > 256)) \
                    or ("divergence_seq" in body and (
                        isinstance(body["divergence_seq"], bool)
                        or not isinstance(body["divergence_seq"], int)
                        or not 0 <= body["divergence_seq"]
                        <= 2 ** 53 - 1)) \
                    or ("reason" in body and (
                        not isinstance(body["reason"], str)
                        or not body["reason"].strip()
                        or len(body["reason"]) > 2000
                        or any(((ord(c) < 32
                                 or 127 <= ord(c) <= 159
                                 or 0xD800 <= ord(c) <= 0xDFFF)
                                and c not in "\n\t")
                               or c in _BIDI_CONTROLS
                               for c in body["reason"])
                        # Invisible/secret checks stay INSIDE
                        # the "reason" in body guard (battery65):
                        # outside it, a canonical body with no
                        # reason KeyError'd into a 500.
                        or _has_invisible(body["reason"])
                        or _phrase_dissent(body["reason"])
                        or _redact_all(body["reason"])
                        != body["reason"])) \
                    or ("idempotency_key" in body and (
                        not isinstance(body["idempotency_key"], str)
                        or body["idempotency_key"]
                        != body["idempotency_key"].strip()
                        or _clean_text(body["idempotency_key"], 256)
                        != body["idempotency_key"]
                        or len(body["idempotency_key"]) > 256)):
                self._send_json(400, {"status": "error",
                                      "error": "bad clearance body"})
                return
            # Only the credential crosses to the hook (web7a):
            # every client header rode along before — cookies,
            # API keys, user agents — into whatever the hook
            # logs, and duplicate-case names collapsed last-wins.
            headers = {"Authorization": auth}
            # Snapshot the identity the reply is judged against
            # BEFORE the hook runs (web9a): the hook receives
            # the body dict itself and could mutate it, then
            # relay a clearance naming the mutated trade as if
            # it were the client's request.
            expected = {k: body.get(k) for k in (
                "trade_id", "divergence_seq", "idempotency_key")}
            try:
                code, payload = _call_provider(hook, headers, body)
            except Exception:  # noqa: BLE001 — never leak internals
                self._send_json(500, {"status": "error",
                                      "error": "internal error"})
                return
            code = _stored_int(code)
            if code is None \
                    or not 200 <= code <= 599 \
                    or code in (204, 205, 304) \
                    or not _is_mapping(payload):
                self._send_json(500, {"status": "error",
                                      "error": "internal error"})
                return
            # Whitelist + bound the hook's reply: extra keys a
            # hook bug attached (paths, secrets) and unbounded
            # strings/ints never ride to the browser.
            # Read each reply field ONCE (web9a): bounding one
            # read and validating a second let a payload mutated
            # between reads relay the unvalidated value.
            _payload_keys = {
                _stored_str(k, 256)
                for k, _v in (_mapping_items(payload, 65)
                              or [])}
            raw_reply = {k: _dict_get(payload, k) for k in
                         ("status", "error", "journal_seq",
                          "trade_id", "divergence_seq",
                          "idempotency_key", "actor", "channel")
                         if k in _payload_keys}
            # Affix claim / phrase dissent in an extra reply
            # field (web12a) beside resolved was whitelisted
            # away and the clearance relayed clean.
            _reply_items = _mapping_items(payload, 65) or []
            _reply_affix = len(_reply_items) > 64 or any(
                _claim_key(k)
                or _bare_state_dissent(k, v)
                or (k not in ("status", "error", "journal_seq",
                              "trade_id", "divergence_seq",
                              "idempotency_key", "actor",
                              "channel")
                    and _value_dissent(v))
                for k, v in _reply_items)
            # Generator extra consumed by the affix scan
            # flipped actor/status after the snapshot
            # (web13a): a mutated reply is inconsistent.
            if any(_dict_get(payload, k) != v
                   for k, v in raw_reply.items()):
                _reply_affix = True
            clean = {k: _bounded_payload(v)
                     for k, v in raw_reply.items()}
            # Reply identity/vocabulary (web7a): a hook reply
            # naming another trade/seq, inventing a status, or
            # pairing 200 with error / 403 with resolved is a
            # contradiction — relayed as-is, an API client reads
            # a clearance that never happened. Generic 500.
            status = clean.get("status")
            consistent = status in ("resolved", "duplicate",
                                    "pending", "error") and (
                (200 <= code < 300
                 and status in ("resolved", "duplicate"))
                or (code >= 400 and status in ("pending", "error")))
            # Present-field contradictions (web8a): an error
            # beside resolved, a bool/negative/string
            # journal_seq, a float divergence_seq (1.0 == 1),
            # another idempotency key, or a secret-bearing
            # actor that cleaning had to redact were all relayed
            # as success. Fields present must be exact; seqs
            # relay as JSON integers, not 2.0.
            if _stored_str(raw_reply.get("status")) != status:
                consistent = False
            if _reply_affix:
                consistent = False
            if status in ("resolved", "duplicate") and any(
                    _phrase_dissent(raw_reply.get(field))
                    for field in ("actor", "channel", "error")):
                consistent = False
            if "trade_id" in raw_reply:
                if _stored_str(raw_reply["trade_id"]) \
                        != expected["trade_id"]:
                    consistent = False
                else:
                    clean["trade_id"] = _stored_str(
                        raw_reply["trade_id"])
            if "divergence_seq" in raw_reply:
                reply_seq = _stored_int(raw_reply["divergence_seq"])
                if reply_seq is None \
                        or reply_seq != expected["divergence_seq"]:
                    consistent = False
                else:
                    clean["divergence_seq"] = reply_seq
            if status in ("resolved", "duplicate"):
                if "error" in raw_reply:
                    consistent = False
                if "journal_seq" in raw_reply:
                    journal_seq = _stored_int(
                        raw_reply["journal_seq"])
                    if raw_reply["journal_seq"] is None:
                        # Only a duplicate may not know the prior
                        # clearance's seq (real core shape).
                        if status != "duplicate":
                            consistent = False
                    elif journal_seq is None \
                            or not 1 <= journal_seq <= 2 ** 53 - 1:
                        # Past JS safe-integer the seq relays as
                        # null beside "resolved" (web9a).
                        consistent = False
                    else:
                        clean["journal_seq"] = journal_seq
                if "idempotency_key" in raw_reply:
                    if _stored_str(raw_reply["idempotency_key"]) \
                            != expected["idempotency_key"]:
                        consistent = False
                    else:
                        clean["idempotency_key"] = _stored_str(
                            raw_reply["idempotency_key"])
                for field in ("actor", "channel"):
                    if field in raw_reply:
                        value = _stored_str(raw_reply[field])
                        if not value or value != value.strip() \
                                or clean.get(field) != value:
                            consistent = False
            elif status in ("pending", "error"):
                if any(k in raw_reply for k in (
                        "journal_seq", "idempotency_key",
                        "actor", "channel")):
                    consistent = False
                if "error" in raw_reply:
                    error = _stored_str(raw_reply["error"])
                    if not error or _redact_all(error) != error \
                            or _has_invisible(error) or any(
                                ord(c) < 32 or 127 <= ord(c) <= 159
                                or 0xD800 <= ord(c) <= 0xDFFF
                                or c in _BIDI_CONTROLS
                                for c in error):
                        consistent = False
            if not consistent:
                clean = {"status": "error",
                         "error": "internal error"}
                code = 500
            self._send_json(code, clean)

        def _method_not_allowed(self, guarded: bool = False) -> None:
            self.close_connection = True
            try:
                if not guarded and not self._guard():
                    return
                self._send_json(
                    405, {"error": "terminal is read-only"},
                    extra=(("Allow", "GET, POST"),))
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001 — never drop/traceback
                self.close_connection = True
                try:
                    self._send_json(500, {"error": "internal error"})
                except Exception:  # noqa: BLE001, S110 — socket gone
                    pass

        do_PUT = _method_not_allowed  # noqa: N802
        do_DELETE = _method_not_allowed  # noqa: N802
        do_PATCH = _method_not_allowed  # noqa: N802
        do_HEAD = _method_not_allowed
        do_OPTIONS = _method_not_allowed
        # TRACE/CONNECT used to fall through to stdlib's HTML
        # 501 echoing the request; they are read-only refusals
        # like every other write-shaped method.
        do_TRACE = _method_not_allowed
        do_CONNECT = _method_not_allowed

    return TerminalHandler


def _clean_instrument(instrument) -> str:
    """Config instrument -> a short printable label.

    A megabyte symbol bloated every page/status response, and
    lone surrogates crashed the page's utf-8 encode into a
    500. Cap, strip controls/surrogates; empty stays empty
    (inventing "XAUUSD" for a junk symbol would be a lie)."""
    stored = _stored_str(instrument, 64)
    if stored is None:
        return ""
    clean = unicodedata.normalize("NFKC", "".join(
        c for c in stored
        if c.isprintable() and not 0xD800 <= ord(c) <= 0xDFFF)
    ).strip()
    return clean if re.fullmatch(
        r"[A-Za-z0-9](?:[A-Za-z0-9._#+\-]{0,30}[A-Za-z0-9])?",
        clean) and not claim_instrument(clean) else ''


class _BoundedHTTPServer(ThreadingHTTPServer):
    """Threading server with a handler-thread ceiling.

    ThreadingHTTPServer spawns a thread per connection with
    no cap: a few hundred stalled sockets (slow-drip bodies
    reset the per-recv timeout) pinned unbounded threads in
    the engine process. Excess connections close at once."""
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # Client disconnects, resets and slow-drip deadline
        # expiries are routine here; socketserver's default
        # printed a full traceback (paths, internals) to the
        # engine log for each one (web7a). Refusals that can
        # be answered already were, in-band.
        return

    def __init__(self, *args, **kwargs):
        # win7b: per-instance slots — the class attribute was
        # shared by every terminal in the process, so saturating
        # one starved all the others.
        self._slots = BoundedSemaphore(32)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.close()
            except BaseException:  # noqa: BLE001, S110
                # A close dying with BaseException must not kill
                # the serve loop (win7b).
                pass
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # win7b: BaseException leaked the slot; 32 leaks and
            # the terminal refuses every connection for life.
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _BoundedHTTPServerV6(_BoundedHTTPServer):
    address_family = socket.AF_INET6


class TerminalServer:
    """A terminal server bound to one provider, localhost-first."""

    def __init__(self, provider, *, host: str = "127.0.0.1",
                 port: int = 8899, instrument: str = "XAUUSD"):
        # host="" binds EVERY interface in socketserver — a blank
        # config must never silently become LAN exposure.
        host = _stored_str(host)
        if host is None or not host.strip() \
                or len(host.strip()) > 255 \
                or any(c in host for c in " \t\r\n/@\\"):
            raise ValueError("terminal host must be a non-empty string")
        # config6c: inet_aton respellings bind somewhere other
        # than written — "0" / "0.0" / "0x0" bound EVERY
        # interface while reading as loopback-ish junk, and
        # "0177.0.0.1" / "2130706433" bound loopback under a
        # name the Host guard never matches.  Canonical
        # dotted quad, DNS labels, "*" or an IPv6 literal only.
        _host = host.strip()
        # config7c: an IPv6 bind must be canonical — expanded
        # 0:...:0 bound EVERY interface under a junk spelling
        # the Host guard never read as wildcard, and mapped
        # forms bound loopback under a foreign name.  A hex
        # label anywhere (0x7f.0.0.1) and a trailing dot are
        # the same respelled-authority class.
        if _host != "*" and ":" in _host:
            if not _canonical_ipv6(_host):
                raise ValueError(
                    "terminal host must be a canonical host")
        elif _host != "*":
            _labels = _host.lower().split(".")
            if _host.endswith(".") or any(
                    not re.fullmatch(
                        r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                    for label in _labels):
                raise ValueError(
                    "terminal host must be a canonical host")
            if any(re.fullmatch(r"0x[0-9a-f]+", label)
                   for label in _labels):
                raise ValueError(
                    "terminal host must be a canonical host")
            if all(label.isdigit() for label in _labels) and (
                    len(_labels) != 4 or any(
                        int(label) > 255
                        or (len(label) > 1
                            and label.startswith("0"))
                        for label in _labels)):
                raise ValueError(
                    "terminal host must be a canonical host")
        port = _stored_int(port)
        if port is None or not 0 <= port <= 65535:
            raise ValueError("terminal port must be an int in [0, 65535]")
        self._provider = provider
        self._instrument = _clean_instrument(instrument)
        # "*" is a wildcard intent socketserver cannot bind;
        # spell it as the v4 wildcard it means.
        self.host = "0.0.0.0" if host.strip() == "*" else host.strip()
        self._requested_port = port
        self._httpd = self._bind()
        self.port = self._httpd.server_address[1]
        self._thread: Thread | None = None
        self._closed = False
        # win7b: True only once serve_forever is actually running
        # on _thread — shutdown() on a never-started serve blocks
        # forever.
        self._serving = False
        # win6b: concurrent start()/stop() raced check-then-act
        # and spawned two serve_forever threads on one socket.
        self._lifecycle_lock = Lock()

    def _bind(self):
        # An IPv6 host ("::1", "::") needs AF_INET6:
        # ThreadingHTTPServer defaults to AF_INET and the bind
        # died gaierror, so a v6 loopback config never served.
        server_cls = _BoundedHTTPServerV6 if ":" in self.host \
            else _BoundedHTTPServer
        return server_cls(
            (self.host, self._requested_port),
            make_handler(self._provider, self._instrument, self.host))

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _close_httpd_locked(self) -> None:
        """Shut the current httpd down completely, whatever dies.

        win7b: shutdown() raising left the socket unclosed and
        the thread reference set, so restart rebound against a
        live socket; shutdown() on a serve that never started
        blocked forever holding the lifecycle lock."""
        thread, self._thread = self._thread, None
        serving, self._serving = self._serving, False
        if serving and thread is not None and thread.is_alive():
            try:
                self._httpd.shutdown()
            except BaseException:  # noqa: BLE001,S110 — close regardless
                pass
        try:
            self._httpd.server_close()
        except BaseException:  # noqa: BLE001,S110 — lifecycle completes
            pass

    def start(self) -> str:
        """Start serving in a daemon thread; idempotent.

        Restarting after stop() rebinds: serving on the closed
        socket died in the thread while start() still returned
        the URL as if live.
        """
        with self._lifecycle_lock:
            if self.running:
                return self.url
            if self._closed or self._thread is not None:
                # Stopped, failed-start, or serve thread died on
                # its own: close the old socket and rebind rather
                # than serving on a half-dead httpd whose shutdown
                # flag may already be set.
                self._close_httpd_locked()
                self._httpd = self._bind()
                self.port = self._httpd.server_address[1]
                self._closed = False
            thread = Thread(
                target=self._httpd.serve_forever,
                kwargs={"poll_interval": 0.25}, daemon=True)
            self._thread = thread
            try:
                thread.start()
            except BaseException:
                # win7b: a thread that never started must not
                # wedge stop() in shutdown() forever.
                self._thread = None
                self._serving = False
                raise
            self._serving = True
            return self.url

    def stop(self) -> None:
        """Stop serving; safe to call when never started, twice."""
        with self._lifecycle_lock:
            if self._closed and self._thread is None:
                return
            self._closed = True
            self._close_httpd_locked()
