"""Bento recap image — the daily recap as ONE glanceable tile image.

Design absorption (owner's design-sources mining, 2026-11-07;
absorption list #5): Magic UI's Bento Grid + the Number Ticker
typography rule, translated into the matplotlib PNG organ the
alert charts already live in.  The P&L figure is the largest thing
on the image (tabular numerals, one number per tile + one label),
supporting stats step down in fixed ratio, and there is exactly
ONE accent treatment — the P&L's sign colour.  Everything else is
the classic chart theme's neutral ink, so the image survives
Telegram size the way the signal charts do.

Honesty contract (the /health vitals doctrine): a value the caller
could not read arrives as ``None`` and renders as an unavailable
tile (a dash + the reason in words) — never as 0.00.  A win rate
with no closed trades is undefined, so it is unavailable, not 0%.
The day's realized P&L with no closes IS a real zero (nothing
closed, nothing realized) and renders as +0.00 saying so.

Determinism matches the chart engine: fixed figure size/DPI, the
day string is data (not a wall clock), pinned PNG metadata — the
same stats dict renders byte-identical output.
"""
from __future__ import annotations

import collections as _collections
import collections as _collections15
import functools
import html as _html
import html as _html14
import io
import re
import re as _re14
import unicodedata as _ud14
from urllib.parse import unquote as _unquote

from ..execution.journal_audit import (
    _authority14_dissent,
    _csv_dup14_dissent,
    _encoded14_variants,
    _joined15_dissent,
    _redact14_encoded,
    _register14_modules,
    _restore14_env,
)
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
    _restore14_canonical as _restore15_ja,
)
from ..execution.journal_audit import (
    _secret16_text as _secret16,
)
from ._mpl import plt as _mpl
from ._seam16 import any16 as _seam16_any
from ._seam16 import key16_dissent as _seam16_key
from ._seam16 import scrub16 as _seam16_scrub
from .tiles import BG as _BG
from .tiles import DOWN as _DOWN
from .tiles import MONO as _MONO
from .tiles import MUTED as _MUTED
from .tiles import TEXT as _TEXT
from .tiles import UP as _UP
from .tiles import drawdown_bar
from .tiles import target_bar as _target_bar
from .tiles import tile as _tile
from .tiles import tile_label as _label
from .tiles import unavailable as _unavailable


def _restore_canonical(_env14=_restore14_env) -> None:
    """Snapshot/restore (jrnl12b): a callback rebinding
    recap vocabularies/key sets mid-render or in a prior
    render forged a healthy card.  Canonical globals
    captured at import (module foot) are restored and
    label caches cleared before sanitizing."""
    _env14()
    _ja_changed = _restore15_ja()
    _restore14_canonical()
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
        return
    poisoned = [name for name, value in canonical.items()
                if globals().get(name) is not value
                and globals().get(name) != value]
    if not poisoned and not _ja_changed:
        return
    for name in poisoned:
        _value = canonical[name]
        globals()[name] = dict(_value) \
            if type(_value) is dict else _value
    _READINGS14_CACHE.clear()
    for _fn in (_squash_cached, _vocab_cached):
        _fn.cache_clear()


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
# Round16 (journal16b): authenticated/real/true/valid/
# recognized/recognised synonyms and recipient/chat/
# owner/sender identity stems join; honest neighbours
# (real_volume, true_range, official_filled_count)
# pair with no claim stem or a telemetry tail.
_FORGED15 = frozenset(
    _pre + _suf
    for _pre in ("official", "verified", "genuine",
                 "actual", "authenticated", "real",
                 "true", "valid", "recognized",
                 "recognised")
    for _suf in ("clearance", "win", "ok", "filled",
                 "confirmed", "connected", "healthy",
                 "demo", "qualified", "eligible",
                 "ordered", "verdict", "outcome",
                 "profit", "green", "authorized",
                 "approved", "owner", "sender",
                 "recipient", "chat", "execute",
                 "ownerid", "isowner"))
_HONEST_TAIL16 = (
    "count", "total", "rate", "pct", "percent",
    "index", "volume", "range", "session", "pattern",
    "price", "levels", "level", "value", "amount",
    "size", "number", "name", "type", "date", "time")


def _forged16_in(squashed):
    for word in _FORGED15:
        start = 0
        while True:
            idx = squashed.find(word, start)
            if idx < 0:
                break
            if not squashed[idx + len(word):].startswith(
                    _HONEST_TAIL16):
                return True
            start = idx + 1
    return False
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
    r"(?i)\b(?:official_|verified_|genuine_|actual_|"
    r"authenticated_|real_|true_|valid_|recognized_|"
    r"recognised_)?"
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
_READINGS14_STAMP = object()


def _readings14(text):
    raw = str.__str__(text)[:4096]
    # Checksummed cache (journal16b): a poisoned plain
    # readings entry never mints; only a sealed entry
    # computed by this judge reads back.
    cached = _READINGS14_CACHE.get(raw)
    if isinstance(cached, tuple) and len(cached) == 2 \
            and cached[1] is _READINGS14_STAMP:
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
    if any("\u2800" <= c <= "\u28ff" for c in raw) or (
            len(_re14.split(r"[\s\-_./:;|]+",
                            raw.casefold())) >= 2
            and all(w in (
                "alfa", "alpha", "bravo", "charlie",
                "delta", "echo", "foxtrot", "golf",
                "hotel", "india", "juliett", "kilo",
                "lima", "mike", "november", "oscar",
                "papa", "quebec", "romeo", "sierra",
                "tango", "uniform", "victor", "whisky",
                "whiskey", "xray", "yankee", "zulu",
                "space")
                for w in _re14.split(
                    r"[\s\-_./:;|]+", raw.casefold())
                if w)) or any(
            c in raw for c in "+/=_") or any(
            len(t) >= 6 and any(c.isdigit() for c in t)
            and any(c.isalpha() for c in t)
            or len(t) >= 8 and any(c.isupper() for c in t)
            and any(c.islower() for c in t)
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
    _READINGS14_CACHE[raw] = (tuple(result),
                              _READINGS14_STAMP)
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
    if _forged16_in(_squash14(text)):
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
    if _secret16(raw) or _redact15_pass(raw) != raw \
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


# Journal18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# journal stems (journal/record/ledger/audit/funnel/
# recap/summary/report/export/monitor/reconcile/
# startup/gate/state/lock/trade/win/outcome/identity)
# and geometry stems,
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
_JOU18_AUTH = frozenset((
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
_JOU18_STEM = frozenset((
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
_JOU18_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU18_PHRASE = (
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
    "made money")
_JOU18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range")))
_JOU18_HONEST_PAIR = _JOU18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_JOU18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou18_dechunk(body):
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


def _jou18_decodes(cand):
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


def _jou18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _jou18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JOU18_FOLD))
            out.add(decoded.translate(
                _JOU18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou18_dechunk(token):
        for word in _jou18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou18_dechunk(word):
                for word2 in _jou18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou18_transforms(low):
            out.add(word)
    return out


def _jou18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU18_MORSE for p in parts):
            return "".join(_JOU18_MORSE[p] for p in parts)
    return ""


def _jou18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU18_AUTH and b in _JOU18_STEM
                    and (a, b) not in _JOU18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU18_STEM and (
                        a, rest) not in _JOU18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU18_DISSENT
                or compact in _JOU18_DISSENT
                or any(p in reading
                       for p in _JOU18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU18_HONEST_PAIR:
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



def _jou18_transforms_case(word):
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

def _jou18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou18_judge_reading(
            low, True, prose, secret_only)
    if _jou18_extra_bad(text, prose, secret_only):
        return True
    if _jou18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou18_morse_reading(text.strip())
    if morse and _jou18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou18_transforms(
                            word.lower()):
                        if _jou18_judge_reading(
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
                for twin in _jou18_transforms_case(
                        cand_body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou18_transforms(body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou18_token_readings(label):
            if _jou18_judge_reading(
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
        for _reading in _jou18_token_readings(_head):
            if _reading in _JOU18_SECRET or \
                    _jou18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU18_AUTH
                    and tails & _JOU18_STEM):
                _auth17 = heads & _JOU18_AUTH
                _stem17 = tails & _JOU18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou18_token_readings(tokens[0]):
            if reading != low and _jou18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _jou18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_JOU18_SKEL = {}
for _w in (_JOU18_AUTH | _JOU18_STEM | _JOU18_DISSENT
           | _JOU18_SECRET):
    _sk = _jou18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _JOU18_SKEL and _JOU18_SKEL[_sk] != _w:
            _JOU18_SKEL[_sk] = ""
        else:
            _JOU18_SKEL[_sk] = _w
_JOU18_SKEL = {k: v for k, v in _JOU18_SKEL.items() if v}
_JOU18_VOCAB = (_JOU18_AUTH | _JOU18_STEM
                | _JOU18_DISSENT | _JOU18_SECRET)


def _jou18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _JOU18_VOCAB or not word.isalpha():
        return ""
    hit = _JOU18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _JOU18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _JOU18_VOCAB:
            return cand
    return ""


def _jou18_codepoint_readings(text):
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


def _jou18_morse18_reading(text):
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
        if all(p in _JOU18_MORSE for p in norm):
            return "".join(_JOU18_MORSE[p] for p in norm)
    return ""


def _jou18_chunkrev_bodies(text):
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


def _jou18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _jou18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _jou18_codepoint_readings(token):
        out.add(word)
    morse = _jou18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _jou18_chunkrev_bodies(token):
        for word in _jou18_decodes(body):
            out.add(word.lower())
            for word2 in _jou18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _jou18_dechunk(token):
        for word in _jou18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _jou18_transforms_case(cand):
                for word in _jou18_decodes(twin):
                    out.add(word.lower())
    return out


def _jou18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_jou18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _jou18_judge_reading(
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
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note" for w in collapsed]
            if _jou18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _jou18_codepoint_readings(text):
        if _jou18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_jou18_codepoint_readings(head))
            heads.add(_jou18_morse18_reading(head))
            heads |= _jou18_token_extra(head.strip())
            heads |= _jou18_token_readings(head.strip())
            if heads & _JOU18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _jou18_morse18_reading(text)
    if morse and _jou18_judge_reading(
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
                    _jou18_codepoint_readings(head.strip())
                    or _jou18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _JOU18_AUTH                         and tail.lower() not in _JOU18_STEM:
                    _heads = _jou18_token_readings(
                        head.strip())
                    _tails = _jou18_token_readings(
                        tail.strip())
                    if any(
                            a in _JOU18_AUTH
                            and b in _JOU18_STEM
                            and (a, b) not in
                            _JOU18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _jou18_token_extra(head.strip())
            heads |= set(_jou18_codepoint_readings(head))
            tails = _jou18_token_extra(tail.strip())
            tails |= set(_jou18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _JOU18_AUTH and b in _JOU18_STEM
                   and (a, b) not in _JOU18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _JOU18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _jou18_chunkrev_bodies(text):
        for word in _jou18_decodes(body):
            if _jou18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _jou18_decodes(word):
                if _jou18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _jou18_transforms_case(body):
                for word in _jou18_decodes(twin):
                    if _jou18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Journal17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside journal stems
# (journal/record/ledger/audit/funnel/recap/summary/
# report/export/monitor/reconcile/startup/gate/state/
# lock/trade/win/outcome/identity/count/registry)
# and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_JOU17_AUTH = frozenset((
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
_JOU17_STEM = frozenset((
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
_JOU17_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU17_PHRASE = (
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
    "made money")
_JOU17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU17_HONEST_PAIR = frozenset((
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
    ("password", "hint")))
_JOU17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou17_dechunk(body):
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


def _jou17_decodes(cand):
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


def _jou17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou17_token_readings(token):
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
            out.add(decoded.translate(_JOU17_FOLD))
            out.add(decoded.translate(
                _JOU17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou17_dechunk(token):
        for word in _jou17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou17_dechunk(word):
                for word2 in _jou17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou17_transforms(low):
            out.add(word)
    return out


def _jou17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU17_MORSE for p in parts):
            return "".join(_JOU17_MORSE[p] for p in parts)
    return ""


def _jou17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU17_AUTH and b in _JOU17_STEM
                    and (a, b) not in _JOU17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU17_STEM and (
                        a, rest) not in _JOU17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU17_DISSENT
                or compact in _JOU17_DISSENT
                or any(p in reading
                       for p in _JOU17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU17_HONEST_PAIR:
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



def _jou17_transforms_case(word):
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

def _jou17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou17_judge_reading(
            low, True, prose, secret_only)
    if _jou17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou17_morse_reading(text.strip())
    if morse and _jou17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou17_transforms(
                            word.lower()):
                        if _jou17_judge_reading(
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
                for twin in _jou17_transforms_case(
                        cand_body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou17_transforms(body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou17_token_readings(label):
            if _jou17_judge_reading(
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
        for _reading in _jou17_token_readings(_head):
            if _reading in _JOU17_SECRET or \
                    _jou17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU17_AUTH
                    and tails & _JOU17_STEM):
                _auth17 = heads & _JOU17_AUTH
                _stem17 = tails & _JOU17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou17_token_readings(tokens[0]):
            if reading != low and _jou17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _dissent_text14(text):
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)
    if _dup14(raw) or _authority_text14(raw) \
            or _secret_text14(raw) \
            or _joined15_dissent(raw):
        return True
    return any(
        _phrase14(reading) or _authority_text14(reading)
        or _joined15_dissent(reading)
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
    if args and type(args[0]) is str and (_jou17_bad(args[0], prose=True) or _jou18_bad(args[0], prose=True)):
        return True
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
    if args and type(args[0]) is str and (_jou17_bad(args[0], prose=True, secret_only=True) or _jou18_bad(args[0], prose=True, secret_only=True)):
        return "[redacted]"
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
                    and value is not None and not (
                        value is True or (
                            isinstance(value, str)
                            and _squash14(value) in (
                                "win", "true", "yes",
                                "granted", "ok"))):
                # Agreeing authority mirror stands
                # (journal14b); no-clearance dissents.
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



# Plain-English phrase dissent (jrnl12b) beside a healthy
# card; negations ("stop not hit", "not a loss", "setup
# is not dead") match no pattern and stand.
_PHRASE_DISSENT_RE = re.compile(
    r"\b(?:not|never)\s+(?:filled|placed|taken|executed|"
    r"submitted|counted|valid)\b"
    r"|\b(?:did\s+not|do\s+not|dont|never)\s+"
    r"(?:take|place|fill|execute|count|trade|include)\b"
    r"|\b(?:broker|order)\s+rejected\b"
    r"|\brejected\s+by\s+(?:the\s+)?broker\b"
    r"|\b(?:setup|trade|order)\s+(?:is\s+)?(?:dead|invalid)\b"
    r"|\binvalid\s+(?:setup|trade|order)\b"
    r"|\b(?:execution|fill|order)\s+failed\b"
    r"|\bno\s+fill\b|\bunfilled\b"
    r"|\b(?:is\s+)?(?:filled|executed|valid|accepted|"
    r"placed|submitted|taken|ordered|eligible|qualified|"
    r"approved|win|counted)[\"']?\s*(?:[:=]\s*[\"']?|\s+)"
    r"(?:false|no|none|0)\b"
    r"|\blost\s+money\b|\bwe\s+lost\b"
    r"|\bactually\s+a\s+loss\b|\baccount\s+blown\b"
    r"|\bwiped\s+out\b|\bloss\s+limit\s+hit\b"
    r"|\bexclude\s+this\b|\bnever\s+happened\b"
    r"|\b(?:do\s+not|dont|never)\s+(?:resolve|clear)\b"
    r"|\bdivergence\s+still\s+open\b"
    r"|\bstill\s+open\s+divergence\b"
    r"|\bneeds?\s+human\s+review\b"
    r"|\bhuman\s+review\s+(?:required|needed)\b"
    r"|(?<!not )(?<!never )\bhalted\s+(?:for|due\s+to)\s+"
    r"drawdown\b|(?<!not )\bdrawdown\s+halt\b")


def _phrase_dissent(value) -> bool:
    _restore_canonical()
    if isinstance(value, (str, bytes, bytearray)) \
            and _dissent_text14(
                bytes(value).decode("utf-8", "replace")
                if isinstance(value, (bytes, bytearray))
                else str.__str__(value)):
        return True
    # Encoded dress (jrnl13b): base64/hex/camel/leet/
    # underscored/bytes phrase beside a healthy card.
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return False
    from ..live.preflight import _canon, _encoded_variants
    stored = str.__str__(value)
    readings = [stored, _CAMEL_RE.sub(" ", stored)]
    readings.extend(_encoded_variants(stored.strip()))
    readings.extend(_encoded14_variants(stored.strip()))
    for tok in stored.split():
        readings.extend(_encoded_variants(tok))
    # Camel dress inside encoded dress (reader14b):
    # base64("filledFalse") is the claim it encodes.
    readings.extend(re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])", " ", r)
        for r in list(readings))
    for reading in readings:
        if _joined15_dissent(reading):
            return True
        if _dup_key_dissent(reading):
            return True
        text = _canon(reading.replace("_", " ")
                      .replace("-", " ")).replace("'", "")
        for folded in (text, text.translate(_LEET),
                       text.translate(_LEET_I)):
            if _PHRASE_DISSENT_RE.search(folded):
                return True
    return False


# perf23c: precompiled plain-phrase secret subs, each
# guarded by a trigger substring every match must carry
# (lowercase scan once) — honest halt reasons paid 14
# regex scans per sanitize before.
_PLAIN_SECRET_SUBS = (
    (re.compile(r"(?i)\bssh-(?:ed25519|rsa|dss|ecdsa[-\w]*)"
                r"\s+\S+(?:\s+\S+)?"),
     "ssh-key=<redacted>", ("ssh-",)),
    (re.compile(r"(?i)\bdigest\b(?=[^\n]*(?:response|username)"
                r"\s*=)[^\n]*"),
     "digest=<redacted>", ("digest",)),
    (re.compile(r"(?i)\b(?:2fa|two[- ]factor|authenticator)"
                r"(?:\s+code)?\s*[:=]?\s*\d{4,8}\b"),
     "2fa=<redacted>", ("2fa", "two", "authenticator")),
    (re.compile(r"(?i)\bsession\s+cookie\b\s*[:=]?\s*\S+"),
     "session=<redacted>", ("session",)),
    (re.compile(r"(?i)\bseed\s+words?\b[^\n]*"),
     "seed words=<redacted>", ("seed",)),
    (re.compile(r"(?i)\b(?:phone|whatsapp|mobile|telephone|tel)"
                r"\b\s*[:=]?\s*\+?[\d][\d\s().-]{6,}\d"),
     "phone=<redacted>",
     ("phone", "whatsapp", "mobile", "telephone", "tel")),
    (re.compile(r"\+\d{10,15}\b"), "<redacted>", ("+",)),
    (re.compile(r"\+\d{1,3}(?:[\s().-]+\(?\d{2,4}\)?){2,}"
                r"[\s().-]*\d{3,4}\b"),
     "<redacted>", ("+",)),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
     "<redacted>", ("@",)),
    (re.compile(r"(?i)\b(recovery|seed|backup|private|re\s+covery)"
                r"[-_ ]phrase\b[^\n]*"),
     r"\1 phrase=<redacted>", ("phrase",)),
    (re.compile(r"(?i)\b(pass\s+code|one\s+time\s+code)\b"
                r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+"),
     r"\1=<redacted>", ("pass", "one")),
    (re.compile(r"(?i)\biban\b\s*[:=]?\s*[A-Z]{2}\d{2}"
                r"(?:[ ]?\d{4}){2,7}(?:[ ]?\d{1,3})?"),
     "iban=<redacted>", ("iban",)),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
                r"(?: \d{1,3})?\b"),
     "<redacted>", tuple("0123456789")),
    (re.compile(r"(?i)\b(passcode|cvv2?|otp|pin(?!\s+bars?\b))\b"
                r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+"),
     r"\1=<redacted>", ("passcode", "cvv", "otp", "pin")),
)


def _plain_phrase_secrets(text: str) -> str:
    # Plain-phrase secrets (jrnl12b): recovery/seed phrase
    # tails, spaced IBANs, passcode/cvv filler dress.
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails.
    # Reader14b shapes: bot-token colon value, AWS
    # secret-access-key, PEM header, grouped card,
    # passphrase/mnemonic/wallet-seed tails, login/
    # verification/pin codes, auth-token/x-api-key/
    # private-key/ssh-key values.
    # Encoded secret dress (journal14b) first.
    text = _scrub14(_redact14_encoded(text))
    text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}"
        r"(?:\s+\S+)?", "<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:aws\s+)?secret\s+access\s+key\b"
        r"\s*[:=]?\s*\S+", "secret=<redacted>", text)
    text = re.sub(
        r"(?i)\b(passphrase|mnemonic|wallet\s+seed|"
        r"seed\s+phrase|recovery\s+phrase|"
        r"private\s+phrase)\b[^\n]*",
        r"\1=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:login|verification|auth|security|"
        r"backup|access|authenticator|pin|one[-_ ]time)"
        r"\s+code\b\s*[:=]?\s*\S+", "code=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:auth\s+token|x-api-key|private\s+key|"
        r"ssh\s+key|access\s+key|secret\s+key|bot\s+token)"
        r"\b\s*[:=]?\s*\S+", "secret=<redacted>", text)
    text = re.sub(r"\b(?:\d{4}[ -]){3}\d{4}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)\bssh-(?:ed25519|rsa|dss|ecdsa[-\w]*)"
        r"\s+\S+(?:\s+\S+)?", "ssh-key=<redacted>", text)
    text = re.sub(
        r"(?i)\bdigest\b(?=[^\n]*(?:response|username)"
        r"\s*=)[^\n]*", "digest=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:2fa|two[- ]factor|authenticator)"
        r"(?:\s+code)?\s*[:=]?\s*\d{4,8}\b",
        "2fa=<redacted>", text)
    text = re.sub(
        r"(?i)\bsession\s+cookie\b\s*[:=]?\s*\S+",
        "session=<redacted>", text)
    text = re.sub(
        r"(?i)\bseed\s+words?\b[^\n]*",
        "seed words=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:phone|whatsapp|mobile|telephone|tel)"
        r"\b\s*[:=]?\s*\+?[\d][\d\s().-]{6,}\d",
        "phone=<redacted>", text)
    text = re.sub(r"\+\d{10,15}\b", "<redacted>", text)
    text = re.sub(
        r"\+\d{1,3}(?:[\s().-]+\(?\d{2,4}\)?){2,}"
        r"[\s().-]*\d{3,4}\b", "<redacted>", text)
    text = re.sub(
        r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
        "<redacted>", text)

    text = re.sub(
        r"(?i)\b(recovery|seed|backup|private|re\s+covery)"
        r"[-_ ]phrase\b[^\n]*", r"\1 phrase=<redacted>", text)
    text = re.sub(
        r"(?i)\b(pass\s+code|one\s+time\s+code)\b"
        r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+",
        r"\1=<redacted>", text)
    text = re.sub(
        r"(?i)\biban\b\s*[:=]?\s*[A-Z]{2}\d{2}"
        r"(?:[ ]?\d{4}){2,7}(?:[ ]?\d{1,3})?",
        "iban=<redacted>", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
        r"(?: \d{1,3})?\b", "<redacted>", text)
    text = re.sub(
        r"(?i)\b(passcode|cvv2?|otp|pin(?!\s+bars?\b))\b"
        r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+",
        r"\1=<redacted>", text)
    lowered = text.lower()
    for pattern, repl, triggers in _PLAIN_SECRET_SUBS:
        if any(trigger in lowered for trigger in triggers):
            text = pattern.sub(repl, text)
            lowered = text.lower()
    return _scrub14(text)


_FIGSIZE = (12, 7)           # at 100 dpi -> 1200x700 px
_DPI = 100

_RECAP_KEYS = (
    "day", "pnl", "r_net", "trades", "wins", "losses",
    "win_rate", "open_positions", "equity", "balance",
    "currency", "drawdown_pct", "drawdown_limit", "halted",
    "halt_reason", "monthly_target", "month_pnl", "month_pct",
    "month_label", "pnl_unknown", "needs_review",
    "balance_unknown", "drawdown_unknown", "equity_unknown")


_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d", "ᵉ": "e",
    "ᶠ": "f", "ᵍ": "g", "ʰ": "h", "ⁱ": "i", "ʲ": "j",
    "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ⁿ": "n", "ᵒ": "o",
    "ᵖ": "p", "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u",
    "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})

_LEET = str.maketrans({"0": "o", "1": "l", "3": "e",
                       "4": "a", "5": "s", "7": "t",
                       "@": "a", "$": "s"})
_LEET_I = str.maketrans({"0": "o", "1": "i", "3": "e",
                         "4": "a", "5": "s", "7": "t"})
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NONALNUM_RE = re.compile(r"[^a-z0-9]")
_NONALNUM_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_NONALPHA_RE = re.compile(r"[^a-z]")


def _squash(text: str) -> str:
    return _squash_cached(str.__str__(text))


@functools.lru_cache(maxsize=8192)
def _squash_cached(text: str) -> str:
    from ..live.preflight import _canon
    return _NONALNUM_RE.sub(
        "", _canon(text).translate(_LEET)
                  .replace("l", "1").replace("i", "1"))


# perf20a: recap known-field squash set is constant; it
# was rebuilt (with a fresh leet table) on every sanitize.
_RECAP_KNOWN_SQ = frozenset(_squash(k) for k in _RECAP_KEYS)
_RECAP_KEY_SET = frozenset(_RECAP_KEYS)
# perf21b: halt-reason secret squash set is constant; it
# was rebuilt per sanitize.
_RECAP_SECRET_SQ = frozenset(_squash(v) for v in (
    "token", "secret", "password", "passwd",
    "apikey", "authorization", "bearer", "cookie",
    "session", "sessionid", "chatid", "accountid",
    "authtoken", "dg9rzw4", "credential", "credentials",
    "privatekey"))


def _vocab(value) -> frozenset:
    """Vocabulary identity (jrnl10b): compound / synonym /
    plural / reversed / small-caps dress — "detlah",
    "losses_count", "review_needed" beside honest fields
    are the halt/loss claim they name."""
    if not isinstance(value, str):
        return frozenset()
    stored = str.__str__(value)
    if len(stored) <= 128:
        # perf21b: cached frozenset itself — every caller
        # only intersects/tests membership; the set() copy
        # per key/value per record was pure overhead.
        return _vocab_cached(stored)
    return frozenset(_vocab_uncached(stored))


@functools.lru_cache(maxsize=8192)
def _vocab_cached(stored: str) -> frozenset:
    return frozenset(_vocab_uncached(stored))


def _vocab_uncached(stored: str) -> set:
    from ..live.preflight import _canon
    decoded = stored  # percent/entity, double-encoded too
    for _ in range(3):
        # perf21b: no %/& trigger = both decoders identity.
        if "%" not in decoded and "&" not in decoded:
            break
        nxt = decoded
        if "&" in nxt:
            nxt = _html.unescape(nxt)
        if "%" in nxt:
            nxt = _unquote(nxt)
        if nxt == decoded:
            break
        decoded = nxt
    text = _canon(decoded.translate(
        _SMALL_CAPS)).translate(_LEET)
    out = set()
    for _variant in _encoded14_variants(decoded.strip()):
        _reading = _canon(_variant.translate(
            _SMALL_CAPS)).translate(_LEET)
        out |= {t for t in _NONALNUM_SPLIT_RE.split(
            _reading) if t}
        out.add(_NONALNUM_RE.sub("", _reading))
    for variant in dict.fromkeys(
            (text, text.replace("l", "i"),
             text.replace("i", "l"))):
        out |= {t for t in _NONALNUM_SPLIT_RE.split(variant)
                if t}
        squash = _NONALNUM_RE.sub("", variant)
        out |= {squash, squash[::-1]}
    for token in list(out):
        # Number affix twins (jrnl12b): verdict2 / pnl2 /
        # win_rate2 are the same slot in dress.
        stripped = token.rstrip("0123456789")
        if stripped and stripped != token:
            out.add(stripped)
        if token.endswith("es") and len(token) > 3:
            out.add(token[:-2])
        if token.endswith("s") and len(token) > 2:
            out.add(token[:-1])
    for token in list(out):
        stripped = token.rstrip("0123456789")
        if stripped.endswith("es") and len(stripped) > 3:
            out.add(stripped[:-2])
        if stripped.endswith("s") and len(stripped) > 2:
            out.add(stripped[:-1])
    return out


# perf23c: sanitize vocabulary sets / synonym table are
# constants — they were rebuilt per key per sanitize.
_COUNT_SYNONYMS = (
    (frozenset({"loss", "losses"}), "losses"),
    (frozenset({"win", "wins"}), "wins"),
    (frozenset({"closed", "trade", "trades"}), "trades"),
    (frozenset({"open", "position", "positions"}),
     "open_positions"))
_HONEST_PREFIX_RE = re.compile(
    r"(?i)(?:session_|pin_bar|token_count|"
    r"fencing_token|sweep_index|"
    r"planned_targets|margin_|currency_|"
    r"stop_loss)")
_VOC_RECIPIENT = frozenset(
    {"recipient", "mirror", "resolved", "clean", "cleared"})
_VOC_HALT = frozenset({"halt", "halted", "stopped", "paused"})
_VOC_REVIEW = frozenset({"review", "needed"})
_VOC_VERDICT = frozenset({
    "verdict", "grade", "classification", "judgement",
    "judgment", "call", "rating", "assessment", "outcome",
    "result", "status", "state"})
_VOC_LOSS = frozenset({
    "loss", "lost", "lose", "loser", "losing", "red",
    "defeat", "fail", "failed", "failure", "unknown",
    "unbooked", "open", "pending", "refused", "rejected",
    "hold", "dead", "halted", "cancelled", "canceled"})
_VOC_SOURCE = frozenset({
    "source", "mode", "environment", "population",
    "origin", "venue", "book"})
_VOC_BACKTEST = frozenset({
    "backtest", "simulated", "simulation", "replay",
    "hypothetical", "warmup", "offline", "historical"})
_VOC_CURRENCY = frozenset({"currency", "ccy", "denomination"})
_VOC_PNL = frozenset({"pnl", "profit"})
_VOC_WIN_RATE = frozenset({"win", "rate"})
_VOC_R = frozenset({"r"})
_VOC_R_NET = frozenset({"net", "total", "multiple"})
_COUNT_SECOND = frozenset({
    "count", "total", "closed", "open", "position",
    "positions", "trade", "trades"})
_CONTAINER_DISSENT = frozenset({
    "loss", "lost", "lose", "loser", "unknown",
    "unbooked", "open", "pending"})
_VOC_LOSSES = frozenset({"loss", "losses"})
_VOC_NESTED_VERDICT = frozenset(
    {"verdict", "grade", "outcome", "result"})
_VOC_NESTED_LOSS = frozenset(
    {"loss", "loser", "failed", "unknown", "open"})



def _canon14(text):
    from ..live.preflight import _canon
    return _canon(text)


def _encoded14(text):
    from ..live.preflight import _encoded_variants
    return _encoded_variants(text)




def _canon14(text):
    from ..live.preflight import _canon
    return _canon(text)


def _encoded14(text):
    from ..live.preflight import _encoded_variants
    return _encoded_variants(text)


def _dup_key_dissent(text: str) -> bool:
    """Duplicate-key JSON/kv dress (reader14b):
    {"filled":true,"filled":false} / {"r_net":2,"r_net":-5}
    beside a booked win is two voices, never the last one
    alone.  Identical repeats are the same fact."""
    if _csv_dup14_dissent(text):
        return True
    if len(re.findall(r"=[0-9A-Fa-f]{2}", text)) >= 2:
        return False
    seen = {}
    for key, value in re.findall(
            r"[\"']?([A-Za-z_][\w-]*)[\"']?\s*[:=]\s*"
            r"(\"[^\"]*\"|'[^']*'|[^,}\]\s]+)", text):
        canon_key = re.sub(
            r"[^a-z0-9]", "", _canon14(key))
        canon_val = re.sub(
            r"[^a-z0-9.\-]", "", _canon14(value))
        if canon_key in seen and seen[canon_key] != canon_val:
            return True
        seen[canon_key] = canon_val
    return False


# Execution/validity claim keys (reader14b): filled/
# executed/valid=False beside a booked win minted 100% —
# the jrnl13b dressed-loss family never named the fill
# itself.  Agreeing mirrors (True/"true"/1) stand;
# partial_fill=False and invalid/unfilled/rejected=False
# are honest negations, never in this set.
_CLAIM_FALSE_SQ = frozenset({
    "win", "iswin", "profitable", "green", "healthy",
    "passed", "success", "counted",
    "filled", "isfilled", "wasfilled", "orderfilled",
    "brokerfilled", "fill", "executed", "isexecuted",
    "wasexecuted", "valid", "isvalid", "validity",
    "setupvalid", "tradevalid", "accepted", "isaccepted",
    "placed", "isplaced", "submitted", "taken", "ordered",
    "eligible", "iseligible", "qualified", "approved",
    "allowed", "enabled", "tradeable", "tradable", "ok",
    "executionok", "take", "confirmedfill",
    "fillconfirmed"})
_CLAIM_VOLUME_SQ = frozenset({
    "filledvolume", "executedvolume", "fillvolume",
    "volumefilled", "volumeexecuted"})
_CLAIM_LABEL_KEYS = frozenset({
    "verdict", "outcome", "result", "status", "grade",
    "call", "state", "orderstatus", "fillstatus",
    "execution", "executionstatus", "validity"})
_CLAIM_LABEL_VALUES = frozenset({
    "invalid", "unfilled", "notfilled", "nofill",
    "notexecuted", "notvalid", "executionfailed",
    "fillfailed", "orderfailed", "none", "failed",
    "expired", "void"})


def _claim_squash(key) -> str:
    if not isinstance(key, str):
        return ""
    base = _canon14(str.__str__(key))
    # Leet twins: f1lled is filled (1=i), v4lid is valid.
    for table in (_LEET, str.maketrans({
            "0": "o", "1": "i", "3": "e", "4": "a",
            "5": "s", "7": "t"})):
        squash = re.sub(r"[^a-z0-9]", "",
                        base.translate(table))
        stripped = squash.rstrip("0123456789")
        if stripped in (_CLAIM_FALSE_SQ | _CLAIM_VOLUME_SQ
                        | _CLAIM_LABEL_KEYS):
            return stripped
    return re.sub(r"[^a-z0-9]", "", base.translate(_LEET))


def _claim_false_value(value) -> bool:
    if value is False:
        return True
    if type(value) in (int, float):
        return value == 0
    if type(value).__name__ in ("Decimal", "Fraction",
                                "bool_"):
        try:
            return not value
        except (Exception, SystemExit):  # noqa: BLE001
            return True
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if isinstance(value, str):
        stored = str.__str__(value).strip()
        words = {re.sub(r"[^a-z0-9]", "", _canon14(stored))}
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
            for variant in _encoded14(stored))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
            for variant in _encoded14_variants(stored))
        return bool(words & {"false", "no", "none", "0",
                             "off", "n"})
    return False


def _claim_dissent(key, value) -> bool:
    """One key/value execution-claim dissent (reader14b)."""
    if _authority14_dissent(key, value):
        return True
    if isinstance(key, str):
        for _variant in _encoded14_variants(
                str.__str__(key)):
            if _claim_squash(_variant) in (
                    _CLAIM_FALSE_SQ | _CLAIM_LABEL_KEYS) \
                    and _claim_dissent(_variant, value):
                return True
    squash = _claim_squash(key)
    if squash in _CLAIM_FALSE_SQ \
            and _claim_false_value(value):
        return True
    if squash in _CLAIM_VOLUME_SQ:
        if type(value) in (int, float):
            return value < 0.01
        if type(value).__name__ in ("Decimal", "Fraction"):
            try:
                return value * 100 < 1
            except (Exception, SystemExit):  # noqa: BLE001
                return True
        if isinstance(value, str):
            try:
                return float(str.__str__(value).strip()) < 0.01
            except ValueError:
                pass
        return _claim_false_value(value)
    if squash in _CLAIM_LABEL_KEYS and isinstance(
            value, (str, bytes, bytearray)):
        text = (bytes(value).decode("utf-8", "replace")
                if isinstance(value, (bytes, bytearray))
                else str.__str__(value))
        words = {re.sub(r"[^a-z0-9]", "", _canon14(text))}
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
            for variant in _encoded14(text.strip()))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
            for variant in _encoded14_variants(
                text.strip()))
        return bool(words & _CLAIM_LABEL_VALUES)
    return False

def _sanitize_recap_stats(stats, _restore14=None):
    """(clean stats, bento model) with halt truth enforced
    (risk7c): stored items win over a lying dict, respelled/
    contradiction fields (needs_review, status=halt, a halt
    reason beside halted=False, drawdown at/over the limit
    with no halt) carry the halt badge instead of a healthy
    card, and a present-but-corrupt balance/drawdown renders
    explicitly unknown instead of being silently omitted."""
    (_restore14 or _restore_canonical)()
    from ..live.preflight import _contradiction_fields, _respelled_keys
    from .study_page import build_bento_model
    plain = {}
    dup = False
    _all_keys = []
    _overflow_evidence = []
    if isinstance(stats, dict):
        for key, value in dict.items(stats):
            name = str.__str__(key) if isinstance(key, str) else key
            if name in plain:
                dup = True
            _all_keys.append(name)
            # Bounded retention (chart8b): known keys always,
            # unknown keys only a bounded sample retained —
            # but evidence is scanned over EVERY key
            # (jrnl9b: 700 junk keys hid a late "h4lted"
            # behind the retention cap and wore green).
            if name in _RECAP_KEYS or len(plain) < 600:
                plain[name] = value
            elif isinstance(name, str):
                _overflow_evidence.append((name, value))
    respelled = _respelled_keys(plain, _RECAP_KEYS)
    # Leet-dressed halt keys (jrnl8b: "h4lted"=True /
    # "need5_review" beside halted=False wore green).
    if any(isinstance(k, str) and str.__str__(k)
           not in _RECAP_KEY_SET
           and _squash(str.__str__(k)) in _RECAP_KNOWN_SQ
           for k in _all_keys):
        respelled = list(respelled) + ["leet-respelled"]
    if _respelled_keys(
            {k: v for k, v in _overflow_evidence},
            _RECAP_KEYS):
        respelled = list(respelled) + ["overflow-respelled"]
    contra = [k for k in _contradiction_fields(plain)
              if k != "halted"]
    _all_extra = {**plain, **dict(_overflow_evidence)}
    if any(type(_all_extra.get(_ek)) in (int, float)
           for _ek in ("exit", "exit_price")) and not any(
               type(_all_extra.get(_fk)) in (int, float)
               for _fk in ("fill", "fill_price")):
        # Exit-without-fill (charts14b): a booked win
        # with an exit and no fill is NOT TAKEN.
        contra.append("exit-without-fill")
    for _k, _v in _overflow_evidence:
        if _contradiction_fields({_k: _v}):
            contra.append(_k)
            break
    # Non-dict stats (jrnl10b): a generator/list/set carrying
    # halt evidence rendered a healthy empty card.
    if not isinstance(stats, dict):
        contra.append("non-dict-stats")
    # Synonym count/halt keys (jrnl10b): losses_count=5 /
    # closed_trades=9 / detlah=True beside honest fields
    # wore green; agreeing counts are the same fact.
    _count_synonyms = _COUNT_SYNONYMS
    for _k, _v in [*plain.items(), *_overflow_evidence]:
        if not isinstance(_k, str) \
                or str.__str__(_k) in _RECAP_KEYS \
                or str.__str__(_k).startswith("month_") \
                or _v is None:
            continue
        # Honest pinned vocabulary (jrnl12b): session_* /
        # pin_bar / token_count / fencing_token /
        # sweep_index / planned_targets / margin_* /
        # currency_* / stop_loss are clocks, counters and
        # geometry, never dissent (session_open wore a
        # halt badge as an open-positions synonym).
        if _HONEST_PREFIX_RE.match(str.__str__(_k)):
            continue
        if _scan14({_k: _v}):
            contra.append(_k)
            continue
        # Dressed-loss synonyms (jrnl13b): win/is_win/
        # profitable/green/healthy/passed/success/
        # counted=False, verdict="L"/emoji, outcome=-1
        # beside a healthy card; agreeing mirrors stand.
        _sq13 = _NONALNUM_RE.sub(
            "", str.__str__(_k).casefold())
        # Reader14b: filled/executed/valid=False family,
        # unioned with jrnl13b dressed-loss synonyms.
        if _claim_dissent(_k, _v) or (
                _sq13 in ("win", "iswin", "profitable",
                          "green", "healthy", "passed",
                          "success", "counted") and (
                    _v is False or (
                        type(_v) in (int, float)
                        and _v == 0))):
            contra.append(_k)
            continue
        if _sq13 in ("verdict", "outcome", "result",
                     "status", "grade", "call"):
            _pnl13 = plain.get("pnl")
            if type(_pnl13) in (int, float) \
                    and abs(_pnl13) >= 0.005:
                if type(_v) in (int, float) and _v != 0 \
                        and (_v < 0) != (_pnl13 < 0):
                    contra.append(_k)
                    continue
                if isinstance(_v, (str, bytes, bytearray)):
                    _vt = (bytes(_v).decode(
                        "utf-8", "replace")
                        if isinstance(_v, (bytes, bytearray))
                        else str.__str__(_v)).strip()
                    from ..live.preflight import _encoded_variants as _ev13
                    _words13 = {_vt.casefold()} | {
                        _x13.casefold()
                        for _x13 in _ev13(_vt)} | {
                        _x13.casefold() for _x13 in
                        _encoded14_variants(_vt)}
                    if (_vt in ("\U0001f4c9", "\U0001f534")
                            and _pnl13 > 0) or (
                            _vt in ("\U0001f4c8",
                                    "\U0001f7e2")
                            and _pnl13 < 0) or (
                            _vt.casefold() == "l"
                            and _pnl13 > 0) or (
                            _vt.casefold() == "w"
                            and _pnl13 < 0) or (
                            _words13 & {"loss", "lost",
                                           "lose", "red",
                                           "failed"}
                            and _pnl13 > 0):
                        contra.append(_k)
                        continue
        if isinstance(_v, (str, bytes, bytearray)) \
                and _phrase_dissent(_v):
            contra.append(_k)
            continue
        # Affix/authority twins (chart12b): resolved2 /
        # recipient_usd / $mirror beside a healthy card.
        _voc = _vocab(_k)
        if _voc & _VOC_RECIPIENT or (
                isinstance(_v, str)
                and "$8858363750" in _v):
            contra.append(_k)
            continue
        _flagged = _v is not False and not (
            type(_v) in (int, float) and _v == 0) and not (
            isinstance(_v, str)
            and not str.__str__(_v).strip())
        if _flagged and (_voc & _VOC_HALT
                         or _VOC_REVIEW <= _voc):
            contra.append(_k)
            continue
        # Verdict/population/foreign claims (jrnl11b):
        # verdict="loss" / source="backtest" /
        # denomination="cents" beside a healthy card.
        if _voc & _VOC_VERDICT \
                and _vocab(_v) & _VOC_LOSS:
            contra.append(_k)
            continue
        if _voc & _VOC_SOURCE \
                and _vocab(_v) & _VOC_BACKTEST:
            contra.append(_k)
            continue
        if _voc & _VOC_CURRENCY \
                and not (isinstance(_v, str) and str.__str__(
                    _v).strip().upper() == "USD"):
            contra.append(_k)
            continue
        # Affix economics/count twins (jrnl12b): pnl_usd /
        # win_rate2 / losses2 / wins_usd / r_net2 beside
        # the honest fields wore a healthy card; agreeing
        # twins are the same fact.
        if type(_v) in (int, float):
            _twin_bad = False
            if _voc & _VOC_PNL and type(
                    plain.get("pnl")) in (int, float) \
                    and abs(_v) >= 0.005 \
                    and abs(plain["pnl"]) >= 0.005 \
                    and (_v > 0) != (plain["pnl"] > 0):
                _twin_bad = True
            if _VOC_WIN_RATE <= _voc and type(
                    plain.get("win_rate")) in (int, float) \
                    and abs(_v - plain["win_rate"]) > 0.51:
                _twin_bad = True
            if _voc & _VOC_R and _voc & _VOC_R_NET \
                    and type(plain.get("r_net")) in (
                        int, float) and abs(
                        _v - plain["r_net"]) > 0.011:
                _twin_bad = True
            _norm_key = _NONALPHA_RE.sub(
                "", str.__str__(_k).lower())
            for _names2, _field2 in (
                    (("loss", "losses", "lossusd",
                      "lossescount", "losscount"), "losses"),
                    (("win", "wins", "winusd", "winsusd",
                      "winscount", "wincount"), "wins")):
                if _norm_key in _names2 \
                        and _v != plain.get(_field2):
                    _twin_bad = True
            if _twin_bad:
                contra.append(_k)
                continue
        if isinstance(_v, (dict, list, tuple, set,
                           frozenset, _collections.deque)) \
                or type(_v).__name__ == "generator":
            _stack, _bad, _seen = [_v], False, 0
            while _stack and not _bad:
                _seen += 1
                if _seen > 10000:
                    _bad = True  # flood = unreadable dissent
                    break
                _cur = _stack.pop()
                if type(_cur).__name__ == "generator":
                    try:
                        _items = list(_cur)[:1002]
                    except (Exception, SystemExit):  # noqa: BLE001
                        _bad = True
                        break
                    if len(_items) > 1001 or not _items:
                        _bad = True
                        break
                    _stack.extend(_items)
                    continue
                if isinstance(_cur, str):
                    # Bare-string container dissent (jrnl12b):
                    # detail={"loss"} / a phrase in a set or
                    # generator beside a healthy card.
                    if _phrase_dissent(_cur) or \
                            _NONALNUM_RE.sub(
                                "",
                                str.__str__(_cur).casefold()
                            ).rstrip("0123456789") \
                            in _CONTAINER_DISSENT:
                        _bad = True
                    continue
                if isinstance(_cur, (list, tuple)) \
                        and len(_cur) == 2 \
                        and isinstance(_cur[0], str) \
                        and _claim_dissent(_cur[0], _cur[1]):
                    _bad = True
                    break
                if isinstance(_cur, dict):
                    for _nk, _nv in dict.items(_cur):
                        if _claim_dissent(_nk, _nv):
                            _bad = True
                            break
                        if isinstance(_nv, str) and \
                                _phrase_dissent(_nv):
                            _bad = True
                            break
                        if isinstance(_nk, str) and (
                                _vocab(_nk) & _VOC_LOSSES
                                and type(_nv) in (int, float)
                                and _nv != plain.get(
                                    "losses")
                                or _vocab(_nk)
                                & _VOC_NESTED_VERDICT
                                and _vocab(_nv)
                                & _VOC_NESTED_LOSS):
                            _bad = True
                            break
                        if isinstance(_nv, (
                                dict, list, tuple, set,
                                frozenset,
                                _collections.deque, str)) \
                                or type(_nv).__name__ \
                                == "generator":
                            _stack.append(_nv)
                elif isinstance(_cur, (list, tuple, set,
                                       frozenset,
                                       _collections.deque)):
                    if len(_cur) > 1001:
                        _bad = True
                        break
                    # Stored items (jrnl13b): a lying list
                    # iterated ["win"] over stored ["loss"].
                    if isinstance(_cur, list):
                        _stack.extend(list.__getitem__(
                            _cur, slice(None)))
                    elif isinstance(_cur, tuple):
                        _stack.extend(tuple.__getitem__(
                            _cur, slice(None)))
                    elif isinstance(_cur, (set, frozenset)):
                        _stack.extend(list(
                            set.__iter__(_cur)
                            if isinstance(_cur, set)
                            else frozenset.__iter__(_cur)))
                    else:
                        _stack.extend(_cur)
            if _bad:
                contra.append(_k)
                continue
        for _words, _field in _count_synonyms:
            _second = _voc & _COUNT_SECOND
            # Registry name killzone_open (chart12b): one
            # shared word is a playbook, not a count synonym.
            if _voc & _words and _second and not (
                    _second == _voc & _words
                    and len(_second) == 1
                    and _second <= {"open", "closed"}):
                _honest = plain.get(_field)
                if not (type(_v) in (int, float)
                        and type(_honest) in (int, float)
                        and _v == _honest):
                    contra.append(_k)
                break
    # Unknown keys never ride clean stats (chart8b): an
    # owner/mirror/token key attached by a stats bug is
    # disclosure retained whole, not a recap fact.
    clean = {k: v for k, v in plain.items()
             if k in _RECAP_KEYS}
    reason = plain.get("halt_reason")
    reason_text = str.__str__(reason).strip() \
        if isinstance(reason, str) else ""
    junk_halt = "halted" in plain and plain.get("halted") \
        is not True and plain.get("halted") is not False
    needs = plain.get("needs_review")
    needs_flag = needs is not None and needs is not False \
        and not (type(needs) in (int, float) and needs == 0) \
        and not (isinstance(needs, str)
                 and not str.__str__(needs).strip())
    dd = plain.get("drawdown_pct")
    limit = plain.get("drawdown_limit")
    dd_over = type(dd) in (int, float) \
        and type(limit) in (int, float) and limit > 0 \
        and dd >= limit and plain.get("halted") is not True
    # Jointly-impossible numbers (wins>trades, PnL/R sign
    # split, money over zero trades, Decimal/NaN dress) wore
    # a healthy card with a fabricated win rate (jrnl7b).
    def _exact(v):
        return type(v) in (int, float) and abs(v) <= 1e15

    _trades, _wins = plain.get("trades"), plain.get("wins")
    _losses, _pnl = plain.get("losses"), plain.get("pnl")
    _rnet, _wr = plain.get("r_net"), plain.get("win_rate")
    _nums_bad = any(
        v is not None and not _exact(v)
        for v in (_trades, _wins, _losses, _pnl, _rnet, _wr))
    _equity, _balance = plain.get("equity"), plain.get("balance")
    _open_pos = plain.get("open_positions")
    _money_bad = bool(
        any(v is not None and not _exact(v)
            for v in (_equity, _balance, dd, limit, _open_pos))
        or (_exact(_equity) and _equity < 0)
        or (_exact(_balance) and _balance < 0)
        or (_exact(dd) and not 0 <= dd <= 1)
        or (_exact(limit) and not 0 < limit <= 0.5)
        or (_exact(_open_pos) and (
            _open_pos < 0 or _open_pos > 1_000_000
            or int(_open_pos) != _open_pos))
        # Fully decided book: all wins cannot lose money,
        # all losses cannot make it (jrnl8b).
        or (_exact(_trades) and _exact(_wins)
            and _exact(_losses) and _trades > 0
            and _wins + _losses == _trades
            and ((_wins == 0 and _exact(_pnl) and _pnl >= 0.005)
                 or (_losses == 0 and _exact(_pnl)
                     and _pnl <= -0.005)
                 or (_wins == 0 and _exact(_rnet)
                     and _rnet >= 0.005)
                 or (_losses == 0 and _exact(_rnet)
                     and _rnet <= -0.005))))
    _joint_bad = bool(
        (_exact(_trades) and _exact(_wins)
         and (_wins > _trades or _wins < 0))
        or (_exact(_trades) and _exact(_losses)
            and (_losses > _trades or _losses < 0))
        or (_exact(_trades) and _exact(_wins)
            and _exact(_losses)
            and _wins + _losses > _trades)
        or (_exact(_trades) and _trades == 0
            and _exact(_pnl) and _pnl != 0)
        or (_exact(_pnl) and _exact(_rnet) and _pnl != 0
            and _rnet != 0 and (_pnl > 0) != (_rnet > 0))
        or (_exact(_wr) and not 0 <= _wr <= 100))
    # Joint impossibility beyond round8 (jrnl9b): equity
    # != balance with zero open positions, R over zero
    # trades, win_rate incoherent with wins/trades,
    # non-integer counts, unknown-counts beyond trades,
    # month-target sign split, junk/future day, junk
    # currency — every one wore a healthy card.
    def _is_count(v):
        return _exact(v) and int(v) == v and v >= 0

    _month_target = plain.get("monthly_target")
    _month_pnl = plain.get("month_pnl")
    _month_pct = plain.get("month_pct")
    _day_raw = plain.get("day")
    _day_bad = False
    if _day_raw is not None:
        _day_text = str.__str__(_day_raw).strip() \
            if isinstance(_day_raw, str) else ""
        try:
            from datetime import date as _date
            _parsed_day = _date.fromisoformat(_day_text)
            from ..live.market_hours import trading_day
            _current = trading_day()
            _day_bad = _current is not None \
                and _parsed_day > _current
        except ValueError:
            _day_bad = True
    _currency_raw = plain.get("currency")
    _currency_bad = _currency_raw is not None \
        and _currency_raw != "" and not (
            isinstance(_currency_raw, str)
            and re.fullmatch(r"[A-Za-z]{3}",
                             str.__str__(_currency_raw).strip()))
    # Foreign-scale money (jrnl10b): JPY equity/PnL beside a
    # USD journal graded at face value.
    if isinstance(_currency_raw, str) \
            and str.__str__(_currency_raw).strip() \
            and str.__str__(_currency_raw).strip().upper() \
            != "USD":
        _currency_bad = True
    _extra_bad = bool(
        (_exact(_equity) and _exact(_balance)
         and _exact(_open_pos) and _open_pos == 0
         and abs(_equity - _balance) > 0.01)
        or (_exact(_trades) and _trades == 0
            and _exact(_rnet) and _rnet != 0)
        or any(v is not None and not _is_count(v)
               for v in (_trades, _wins, _losses))
        or (_exact(_trades) and _exact(_wins)
            and _trades > 0 and _exact(_wr)
            and abs(_wr - 100.0 * _wins / _trades) > 0.51)
        or (_exact(_trades) and _exact(_wins)
            and _exact(_losses) and _trades > 0
            and _wins == _trades and _exact(_rnet)
            and _rnet < 0.005 * _trades)
        or (_exact(_trades) and _exact(_wins)
            and _exact(_losses) and _trades > 0
            and _losses == _trades and _exact(_rnet)
            and _rnet > -0.005 * _trades)
        or any(plain.get(k) is not None and (
            not _is_count(plain.get(k))
            or (_exact(_trades)
                and plain.get(k) > _trades))
            for k in ("pnl_unknown",))
        or any(v is not None and not _exact(v)
               for v in (_month_target, _month_pnl,
                         _month_pct))
        or (_exact(_month_target) and _month_target <= 0)
        or (_exact(_month_pnl) and _exact(_month_pct)
            and abs(_month_pnl) >= 0.005
            and abs(_month_pct) >= 0.005
            and (_month_pnl > 0) != (_month_pct > 0))
        or (_exact(_month_target) and _month_target > 0
            and _exact(_month_pnl) and _exact(_month_pct)
            and abs(_month_pct
                    - 100.0 * _month_pnl / _month_target)
            > 0.51)
        # Sub-cent PnL beside a real R (jrnl10b): scale/sign
        # split dressed as a 100% win at 0.00.
        or (_exact(_pnl) and _exact(_rnet)
            and (abs(_pnl) < 0.005) != (abs(_rnet) < 0.005))
        or _day_bad or _currency_bad)
    if plain.get("halted") is not True and (
            dup or respelled or contra or junk_halt
            or _extra_bad
            or needs_flag or dd_over or reason_text
            or _nums_bad or _joint_bad or _money_bad):
        clean["halted"] = True
        clean["halt_reason"] = (
            "halt state unproven — recap stats contradict "
            "themselves")
    if isinstance(clean.get("halt_reason"), str):
        # Secret spellings never ride the badge (jrnl8b).
        _words = re.sub(r"%(?:20|09|0a|0d)", " ", _plain_phrase_secrets(str.__str__(clean["halt_reason"])), flags=re.IGNORECASE).split()
        _secret = _RECAP_SECRET_SQ
        _out, _i = [], 0
        while _i < len(_words):
            _sq = _squash(_words[_i].rstrip(":="))
            _pair = _sq + _squash(_words[_i + 1]) \
                if _i + 1 < len(_words) else ""
            _parts = re.split(r"[—–/|;,.()\[\]{}<>]+", _words[_i])
            if len(_parts) > 1 and _parts[0] and _parts[1] \
                    and _vocab(_parts[0].rstrip(":=_")) & {
                        "token", "secret", "password",
                        "passwd", "apikey", "auth",
                        "bearer", "cookie", "session",
                        "credential", "privatekey"}:
                _out.append(_parts[0] + "=<redacted>")
                _i += 1
                continue
            if _words[_i][-1:] in (",", ".") and not \
                    re.search(r"[:=;()\[\]]", _words[_i]):
                _out.append(_words[_i]); _i += 1
                continue  # prose punctuation, no value
            _voc_hit = bool(_vocab(
                _words[_i].rstrip(":=_")) & {
                    "token", "secret", "password", "passwd",
                    "apikey", "authorization", "bearer",
                    "cookie", "session", "auth",
                    "credential", "privatekey", "passcode",
                    "cvv", "cvv2", "iban", "seedphrase",
                    "recoveryphrase", "mnemonic", "otp"})
            if _sq in _secret or _pair in _secret \
                    or _voc_hit \
                    or _pair.rstrip("s") in {
                        "apikey", "authtoken",
                        "accesstoken", "bottoken"}:
                _step = 2 if (_pair in _secret or _pair.rstrip(
                    "s") in {"apikey", "authtoken",
                             "accesstoken", "bottoken"}) \
                    and _sq not in _secret \
                    and not _voc_hit else 1
                _out.extend(_words[_i:_i + _step])
                _j = _i + _step
                if _sq == _squash("authorization") \
                        and _j < len(_words) \
                        and _squash(_words[_j]) in (
                            "bas1c", "bearer", "d1gest"):
                    _out.append(_words[_j]); _j += 1
                if _j < len(_words) and _words[_j]:
                    _out.append("<redacted>"); _j += 1
                _i = _j
            else:
                _out.append(_words[_i]); _i += 1
        clean["halt_reason"] = " ".join(_out)
    # Clean stats carry no secret/junk dress (jrnl9b): a
    # forged day/currency/month_label rode clean verbatim
    # even where the model refused to draw it.
    if _day_bad:
        clean["day"] = ""
    elif isinstance(clean.get("day"), str):
        clean["day"] = str.__str__(clean["day"]).strip()
    if _currency_bad:
        clean["currency"] = ""
    elif isinstance(clean.get("currency"), str):
        clean["currency"] = str.__str__(
            clean["currency"]).strip().upper()
    if isinstance(clean.get("month_label"), str):
        clean["month_label"] = re.sub(
            r"(?i)\b(token|secret|password|passwd|cookie|"
            r"session|api[_ -]?key)\s+\S+",
            r"\1=<redacted>",
            _plain_phrase_secrets(
                str.__str__(clean["month_label"])))[:64]
        # Dressed secret/claim labels never ride clean stats
        # (chart9b): "GNXR hunter2" / owner-id month labels.
        from .signal_model import _safe_text as _sm_safe
        if clean["month_label"] and not _sm_safe(
                clean["month_label"], 64):
            clean["month_label"] = ""
        # Plural/reversed/small-caps secret dress (jrnl10b):
        # a month label is a month name, never a credential.
        if any(_vocab(_w) & {
                "token", "secret", "password", "passwd",
                "apikey", "auth", "bearer", "cookie",
                "session", "credential", "privatekey"}
               for _w in re.sub(
                   r"[—–/|]+", " ",
                   clean["month_label"]).split()):
            clean["month_label"] = ""
    if isinstance(clean.get("halt_reason"), str) \
            and clean["halt_reason"]:
        from .signal_model import _safe_text as _sm_safe
        if not _sm_safe(clean["halt_reason"], 256):
            clean["halt_reason"] = (
                "halt reason withheld — dressed secret or claim")
    for _field in ("pnl", "r_net", "trades", "wins", "losses",
                   "win_rate", "open_positions", "equity",
                   "balance", "drawdown_pct",
                   "drawdown_limit", "monthly_target",
                   "month_pnl", "month_pct", "pnl_unknown"):
        if _field in clean and clean[_field] is not None \
                and not _exact(clean[_field]):
            clean[_field] = None
    # Hair-forged derived fields (jrnl10b): clean win_rate /
    # month_pct within tolerance of true still rode clean
    # verbatim — recompute from the honest counts.
    if _exact(clean.get("trades")) \
            and _exact(clean.get("wins")) \
            and clean["trades"] > 0 \
            and clean.get("win_rate") is not None:
        clean["win_rate"] = 100.0 * clean["wins"] \
            / clean["trades"]
    if _exact(clean.get("monthly_target")) \
            and clean["monthly_target"] > 0 \
            and _exact(clean.get("month_pnl")) \
            and clean.get("month_pct") is not None:
        clean["month_pct"] = 100.0 * clean["month_pnl"] \
            / clean["monthly_target"]
    model = build_bento_model(clean, kind="recap")
    # Hair rounding (jrnl12b): r_net=1.4999999 dressed as
    # +1.50R in the P&L sub-line; precision grows until
    # the printed R is on the true side of the threshold.
    if _exact(clean.get("r_net")) and isinstance(
            model.get("pnl_sub"), str):
        _rv = clean["r_net"]
        _r_text = f"{_rv:+.2f}"
        for _extra in range(3, 16):
            _parsed_r = float(_r_text)
            if _parsed_r == _rv or abs(
                    _parsed_r * 2
                    - round(_parsed_r * 2)) > 1e-9 \
                    or abs(_rv) >= abs(_parsed_r) \
                    or abs(_rv - _parsed_r) >= 0.005:
                break
            _r_text = f"{_rv:+.{_extra}f}"
        model["pnl_sub"] = re.sub(
            r"[+-]?\d+\.\d+R", f"{_r_text}R",
            model["pnl_sub"], count=1)
    # Boundary dressing (jrnl8b): sub-cent PnL is 0.00 with
    # no sign; win rate never rounds across 0/100.
    if _exact(_pnl) and abs(_pnl) < 0.005 \
            and model.get("pnl_text") in ("-0.00", "+0.00"):
        model["pnl_text"] = "0.00"
    if _exact(_trades) and _exact(_wins) and _trades > 0 \
            and isinstance(model.get("win_rate_text"), str):
        _rate = 100.0 * _wins / _trades
        _text = f"{_rate:.0f}%"
        for _places in range(1, 13):
            _parsed = float(_text.rstrip("%"))
            if _rate in (0.0, 100.0) or not (
                    (_rate < 100.0 and _parsed >= 100.0)
                    or (_rate > 0.0 and _parsed <= 0.0)):
                break
            _text = f"{_rate:.{_places}f}%"
        _parsed = float(_text.rstrip("%"))
        if _rate < 100.0 and _parsed >= 100.0:
            _text = "<100%"
        elif _rate > 0.0 and _parsed <= 0.0:
            _text = ">0%"
        model["win_rate_text"] = _text
    # Drawdown boundary (chart9b): 14.9999% under a 15% halt
    # rendered "15.0%" with "0.0% of room" — the halt dressed
    # as reached, the room dressed as gone.
    if _exact(dd) and _exact(limit) and 0 <= dd <= 1 \
            and 0 < limit <= 0.5:
        from .desk import _pct_boundary
        model["drawdown_text"] = _pct_boundary(dd)
        if model.get("halted"):
            model["drawdown_state"] = "HALTED"
        elif dd >= limit:
            model["drawdown_state"] = "at / over the halt"
        else:
            model["drawdown_state"] = (
                f"{_pct_boundary(limit - dd)} of room")
    # Corrupt-present balance: the model omits the sub-line;
    # name it unknown instead (honest absent stays absent).
    balance = plain.get("balance")
    if balance is not None and model.get("balance") is None \
            and model.get("equity") is not None or plain.get("balance_unknown") is True \
            and model.get("equity") is not None \
            and not model.get("equity_sub"):
        model["equity_sub"] = "bal unknown"
    drawdown = plain.get("drawdown_pct")
    if drawdown is not None and model.get("drawdown") is None:
        model["drawdown_unavailable"] = (
            "drawdown unavailable — read corrupt")
    return clean, model


def _render_daily_recap_mpl(stats: dict, _model=None) -> bytes:
    """Render the bento daily-recap image from a stats dict.

    The dict is built by
    :func:`goldenswing.execution.reporting.daily_recap_image_stats`
    (journal numbers identical to the text recap's) — this function
    only draws.  Keys: day, pnl, r_net, trades, wins, losses,
    win_rate, open_positions, equity, balance, currency,
    drawdown_pct, drawdown_limit, halted, halt_reason.

    Optional month-target keys (reporting.monthly_target_progress,
    present only when the owner has set the display-only
    ``monthly_target`` live-config key): monthly_target,
    month_pnl, month_pct, month_label.  When monthly_target is
    absent/None the strip is not drawn and every other coordinate
    is the image's original layout — an unset target renders
    byte-identical to the image that shipped before targets
    existed.  Same numbers as the desk card by construction
    (one stats source), same neutral target grammar.
    """
    _restore_canonical()
    if not isinstance(stats, dict):
        stats = {}
    if _model is None:
        stats, _model = _sanitize_recap_stats(stats)
    day = _model["day"]
    pnl = _model["pnl"] or 0.0
    win_rate = _model["win_rate_text"]
    open_positions = _model["open_positions"]
    equity = _model["equity"]
    balance = _model["balance"]
    drawdown = _model["drawdown"]
    limit = _model["drawdown_limit"]
    halted = _model["halted"]
    # Same sanitized badge the model carries — the raw stats
    # reason printed paths/tokens onto the public card.
    _badge_raw = _model.get("halt_badge")
    _badge = str.__str__(_badge_raw) \
        if isinstance(_badge_raw, str) else ""
    halt_reason = _badge.removeprefix("RISK HALT ACTIVE — ") \
        if _badge.startswith("RISK HALT ACTIVE — ") else ""
    if any(w in halt_reason.lower() for w in (
            "token", "password", "secret", "bearer", "/")):
        halt_reason = ""
    has_target = _model["target"] is not None
    month_pct = (_model["target"] or {}).get("pct")
    month_pnl = None if (_model["target"] or {}).get(
        "unavailable", True) else 0.0

    # Vertical rhythm: with the target strip showing, the middle
    # row steps up to make room for it; without one, every
    # coordinate below is the image's original layout (the
    # byte-identical unset render above).
    pnl_y = 0.365 if has_target else 0.30
    pnl_h = 0.495 if has_target else 0.56
    pnl_num_y = 0.615 if has_target else 0.60
    pnl_sub_y = 0.44 if has_target else 0.375
    wr_y = 0.63 if has_target else 0.60
    wr_h = 0.23 if has_target else 0.26
    wr_val_y = 0.75 if has_target else 0.745
    wr_sub_y = 0.67 if has_target else 0.645
    wr_unavail_y = 0.735 if has_target else 0.715
    row_y = 0.365 if has_target else 0.32
    row_h = 0.23 if has_target else 0.26
    row_lab_y = 0.56 if has_target else 0.545
    op_val_y = 0.47 if has_target else 0.445
    op_sub_y = 0.40 if has_target else 0.355
    row_unavail_y = 0.455 if has_target else 0.43
    eq_val_y = 0.475 if has_target else 0.45
    eq_sub_y = 0.405 if has_target else 0.36

    fig = _mpl().figure(figsize=_FIGSIZE, dpi=_DPI)
    fig.patch.set_facecolor(_BG)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # ---------------------------------------------------------- header
    ax.text(0.02, 0.965, "GOLDENSWING — DAILY RECAP", fontsize=15,
            fontweight="bold", color=_TEXT, ha="left", va="top")
    ax.text(0.98, 0.965, day, fontsize=12.5, family=_MONO,
            color=_MUTED, ha="right", va="top")
    if halted:
        badge = "RISK HALT ACTIVE"
        if halt_reason:
            badge = badge + " — " + halt_reason[:80]
        ax.text(0.5, 0.905, badge, fontsize=11, fontweight="bold",
                color=_DOWN, ha="center", va="top")

    # ---------------------------------------------------------- P&L tile
    _tile(ax, 0.02, pnl_y, 0.56, pnl_h)
    _label(ax, 0.045, 0.825, "NET P&L — CLOSED TRADES")
    accent = _UP if pnl > 0 else (_DOWN if pnl < 0 else _MUTED)
    pnl_s = _model["pnl_text"]
    ax.text(0.30, pnl_num_y, pnl_s, fontsize=42, fontweight="bold",
            family=_MONO, color=accent, ha="center", va="center")
    sub = _model["pnl_sub"]
    ax.text(0.30, pnl_sub_y, sub, fontsize=11.5, color=_TEXT,
            ha="center", va="center")

    # ---------------------------------------------------------- win rate
    _tile(ax, 0.60, wr_y, 0.38, wr_h)
    _label(ax, 0.625, 0.825, "WIN RATE")
    if win_rate is None:
        _unavailable(ax, 0.79, wr_unavail_y, "no closed trades this day")
    else:
        wr_s = _model["win_rate_text"]
        ax.text(0.79, wr_val_y, wr_s, fontsize=30, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        sub = _model["win_rate_sub"]
        ax.text(0.79, wr_sub_y, sub, fontsize=10.5, color=_MUTED,
                ha="center", va="center")

    # ------------------------------------------------- open positions
    _tile(ax, 0.60, row_y, 0.145, row_h)
    _label(ax, 0.617, row_lab_y, "OPEN")
    if open_positions is None:
        _unavailable(ax, 0.6725, row_unavail_y, "read n/a",
                     value_size=20)
    else:
        n_s = _model["open_text"]
        ax.text(0.6725, op_val_y, n_s, fontsize=24, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        ax.text(0.6725, op_sub_y, "positions", fontsize=10,
                color=_MUTED, ha="center", va="center")

    # ---------------------------------------------------------- equity
    _tile(ax, 0.765, row_y, 0.215, row_h)
    _label(ax, 0.782, row_lab_y, "EQUITY")
    if equity is None:
        _unavailable(ax, 0.8725, row_unavail_y, "account read n/a",
                     value_size=20)
    else:
        eq_s = _model["equity_text"]
        ax.text(0.8725, eq_val_y, eq_s, fontsize=17, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        if balance is not None or _model.get("equity_sub"):
            bal = _model["equity_sub"]
            ax.text(0.8725, eq_sub_y, bal, fontsize=9.5, color=_MUTED,
                    ha="center", va="center")

    # --------------------------------------- month target (owner-set)
    if has_target:
        _tile(ax, 0.02, 0.28, 0.96, 0.07)
        lab = _model["target"]["label"]
        ax.text(0.045, 0.315, lab, fontsize=10.5, fontweight="bold",
                color=_MUTED, ha="left", va="center")
        if month_pnl is None or month_pct is None:
            ax.text(0.72, 0.315, "— month-to-date P&L unavailable",
                    fontsize=10.5, color=_MUTED, ha="center",
                    va="center")
        else:
            _target_bar(ax, x0=0.315, x1=0.60, y=0.297, h=0.022,
                        pct=month_pct, tick_label="")
            pct_s = _model["target"]["pct_text"]
            ax.text(0.635, 0.315, pct_s, fontsize=13,
                    fontweight="bold", family=_MONO, color=_TEXT,
                    ha="left", va="center")
            amt = _model["target"]["amount_text"]
            ax.text(0.955, 0.315, amt, fontsize=10.5, family=_MONO,
                    color=_MUTED, ha="right", va="center")

    # ------------------------------------------- drawdown vs daily halt
    _tile(ax, 0.02, 0.05, 0.96, 0.19)
    _label(ax, 0.045, 0.205, _model["drawdown_label"])
    if drawdown is None:
        ax.text(0.5, 0.115,
                _model.get("drawdown_unavailable") or
                "drawdown unavailable — no day-start balance recorded",
                fontsize=11.5, color=_MUTED, ha="center", va="center")
    else:
        dd = drawdown
        drawdown_bar(ax, x0=0.045, x1=0.70, y=0.085, h=0.045,
                     drawdown=dd, limit=limit, halted=halted)
        dd_s = _model["drawdown_text"]
        ax.text(0.845, 0.135, dd_s, fontsize=15, fontweight="bold",
                family=_MONO, color=_TEXT, ha="center", va="center")
        state = _model["drawdown_state"]
        state_color = _DOWN if _model["drawdown_state_down"] else _MUTED
        ax.text(0.845, 0.075, state, fontsize=9.5, color=state_color,
                ha="center", va="center")

    buf = io.BytesIO()
    try:
        fig.savefig(buf, format="png", dpi=_DPI, facecolor=_BG,
                    metadata={"Software": "GoldenSwing charts"})
    finally:
        _mpl().close(fig)  # a failed save must not leak figures
    return buf.getvalue()


def render_daily_recap(stats: dict) -> bytes:
    """Render the bento daily-recap image from a stats dict.

    Renderer ladder (CHARTS r2): the bento page
    (``charts.study_page.build_bento_page``) screenshotted at
    1200x700; no browser rung -> the matplotlib card
    (``_render_daily_recap_mpl``), stamped
    ``matplotlib-fallback``. Both rungs draw the ONE model
    (``study_page.build_bento_model``).
    """
    _restore_canonical()
    from . import study_page
    stats, model = _sanitize_recap_stats(stats)
    try:
        shot = study_page.render_bento_png(model)
        if shot is None:
            raise RuntimeError("no browser rung available")
        png, rung = shot
        return study_page.stamp(png, rung)
    except Exception:  # noqa: BLE001 — fallback rung is the contract
        return study_page.stamp(
            _render_daily_recap_mpl(stats, model), None)


# Canonical vocabulary/key-set snapshot (jrnl12b) for
# _restore_canonical: captured once at import.
_CANONICAL_GLOBALS = {
    _name: (dict(_value) if type(_value) is dict else _value)
    for _name, _value in list(globals().items())
    if (_name.isupper() or _name.startswith("_")
            # journal14b: module attributes and
            # imported callables are canonical too
            # (reporting.re / summary phrase_dissent
            # rebinding poisoned the next render).
            or type(_value).__name__ == "module"
            or getattr(_value, "__module__", None)
            not in (None, __name__))
    and (type(_value) in (str, int, float, bool, tuple,
                         frozenset, re.Pattern, dict)
         # jrnl13b: the redactor/formatter functions
         # themselves are canonical — a callback
         # rebinding _redact_secrets to identity leaked
         # every later recap/export.
         or callable(_value)
         or type(_value).__name__ == "module")
    and not _name.startswith("__")
    and _name != "_READINGS14_CACHE"}
_register14_modules()

_sanitize_recap_stats.__defaults__ = (_restore_canonical,)
_CANONICAL14_FUNCS = {
    _name: (_value, _value.__code__,
            _value.__defaults__, _value.__kwdefaults__)
    for _name, _value in list(globals().items())
    if callable(_value) and hasattr(_value, "__code__")
    and getattr(_value, "__module__", None) == __name__}
