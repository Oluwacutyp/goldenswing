"""The desk draft bundle — GoldenSwing side (WS3-P7).

The /desk card is the day's public face, and its outward step
belongs to Devon's content cooperative: the owner approves and
posts from Devon's review queue, never from the trading bot.
So the desk delivery gains exactly one affordance — this bundle.
The rendered card (PNG + its caption, the same bytes and words
/desk delivers) is packed as a nomorals-bundle (alerts/bundle.py
contract, kind ``gs-desk-card``) the owner hands to Devon, where
it lands as ONE draft per GS day with the PNG attached.

Nothing else crosses: no social code, no queue client, no
network call to Devon — a file out, the same shape /statebundle
already proves.

Daily identity: the bundle for a day is ONE file,
``goldenswing-desk-<YYYY-MM-DD>.zip``.  Asking again the same
day rebuilds it from the day's current card and replaces the
file — a named supersede by rebuild, never a second identity —
and Devon's landing dedupes by the family manifest's day, so a
day can only ever produce one draft.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import tempfile
import uuid
import zipfile
import zlib
from collections import ChainMap
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PosixPath, WindowsPath
from types import MappingProxyType

from ..live.preflight import _respelled_keys
from ..state_io import replace_with_retry
from .bundle import BUNDLE_MANIFEST_NAME, bundle_manifest_bytes, bytes_member
from .model import (
    _forged15,
    _hair15,
    clean_multiline_text,
    exact_dict,
    exact_str,
    neutralise_verdict_line,
    phrase_dissent,
    redact_alert_secrets,
    single_line_text,
    snapshot_bytes,
)
from .narrator import encoded_secret_text

#: The bundle kind recorded in the contract manifest — one
#: string, both repos (Devon: agents/desk_drafts.py
#: GS_DESK_BUNDLE_KIND).
DESK_BUNDLE_KIND = "gs-desk-card"

#: Member names inside the desk bundle.
DESK_PNG_MEMBER = "desk.png"
DESK_CAPTION_MEMBER = "caption.txt"
DESK_FAMILY_MEMBER = "manifest.json"


_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: PNG signature start.  Anything else packed as desk.png is a
#: corrupt draft image on Devon's side (GIF/HTML/junk bytes
#: sailed through as a "card" before).
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
#: Desk card bounds: a real card PNG is well under this; an
#: unbounded blob is a memory/zip bomb, not a card.
MAX_PNG_BYTES = 20 * 1024 * 1024
MAX_CAPTION_CHARS = 8192
#: A desk card is a rendered chart card, never a 100k x 100k
#: decompression bomb: cap each dimension and the pixel count.
MAX_PNG_DIMENSION = 8192
MAX_PNG_PIXELS = 40_000_000
#: Decoded scanline cap: 40M RGBA16 pixels promised ~320MB of
#: raw rows from a small file (web5b decompression bound).
MAX_PNG_RAW_BYTES = 64 * 1024 * 1024


_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_PNG_BIT_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8},
                   4: {8, 16}, 6: {8, 16}}


def _valid_png(png: bytes) -> bool:
    """Structural PNG: signature, ONE IHDR first (13 bytes, sane
    dimensions/fields, good CRC), contiguous IDAT whose zlib
    stream decompresses to exactly the scanlines IHDR promises
    (filter bytes valid), and IEND exactly at the end — no
    trailing payload.  A magic prefix, a duplicate IHDR, or
    CRC-correct junk IDAT is not a card."""
    if len(png) < 8 + 25 + 12 or not png.startswith(_PNG_MAGIC):
        return False
    pos = 8
    first = True
    seen_idat = False
    idat_done = False
    seen_plte = False
    plte_entries = 0
    seen_kinds: set = set()
    seen_text: dict = {}
    idat = bytearray()
    width = height = bit_depth = color_type = interlace = 0
    while pos + 12 <= len(png):
        (length,) = struct.unpack(">I", png[pos:pos + 4])
        kind = png[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(png) or not kind.isalpha():
            return False
        data = png[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length:end])
        if zlib.crc32(kind + data) & 0xFFFFFFFF != crc:
            return False
        if first:
            if kind != b"IHDR" or length != 13:
                return False
            width, height = struct.unpack(">II", data[:8])
            bit_depth, color_type = data[8], data[9]
            compression, filter_method, interlace = data[10:13]
            if width == 0 or height == 0 \
                    or width > MAX_PNG_DIMENSION \
                    or height > MAX_PNG_DIMENSION \
                    or width * height > MAX_PNG_PIXELS \
                    or color_type not in _PNG_CHANNELS \
                    or bit_depth not in _PNG_BIT_DEPTHS[color_type] \
                    or compression != 0 or filter_method != 0 \
                    or interlace not in (0, 1):
                return False
            first = False
        elif kind == b"IHDR":
            return False            # exactly one IHDR, first
        # Chunk whitelist (web5b): ancillary text/exif/profile
        # chunks are a smuggling channel into Devon's draft
        # queue — only the renderer's own provenance tEXt
        # (Software/Renderer) and fixed-shape colour chunks
        # ride; unknown/duplicate chunks refuse.
        _fixed = {b"gAMA": 4, b"cHRM": 32, b"sRGB": 1,
                  b"pHYs": 9}
        if kind not in (b"IHDR", b"PLTE", b"tRNS", b"IDAT",
                        b"IEND", b"tEXt", b"sBIT", b"bKGD",
                        b"hIST", b"iCCP", *_fixed):
            return False
        if kind not in (b"IDAT", b"tEXt"):
            if kind in seen_kinds:
                return False
            seen_kinds.add(kind)
        if kind in _fixed and length != _fixed[kind]:
            return False
        # Fixed-chunk VALUES (web6c): sRGB intent 99, gAMA 0
        # and pHYs unit 99 are not a renderer's card.
        if kind == b"sRGB" and data[0] > 3:
            return False
        if kind == b"gAMA" and struct.unpack(">I", data)[0] == 0:
            return False
        if kind == b"pHYs":
            _px, _py, _unit = struct.unpack(">IIB", data)
            if _px == 0 or _py == 0 or _unit > 1:
                return False
        if kind == b"sBIT" and (length != _PNG_CHANNELS[color_type]
                                or any(not 1 <= c <= bit_depth
                                       for c in data)):
            return False
        if kind == b"bKGD":
            if length != (1 if color_type == 3 else
                          2 if color_type in (0, 4) else 6):
                return False
            if color_type == 3 and (not seen_plte
                                    or data[0] >= plte_entries):
                return False
            if color_type in (0, 4) and struct.unpack(
                    ">H", data)[0] >= 2 ** bit_depth:
                return False
            if color_type in (2, 6) and any(
                    v >= 2 ** bit_depth
                    for v in struct.unpack(">HHH", data)):
                return False
        if kind == b"tEXt":
            if seen_idat or length > 512 or b"\x00" not in data:
                return False
            _key, _val = data.split(b"\x00", 1)
            if _key not in (b"Software", b"Renderer") \
                    or not _val or len(_val) > 128 \
                    or any(c < 32 or c > 126 for c in _val) \
                    or b"/" in _val or b"=" in _val \
                    or re.search(
                        rb"(?i)\b(token|secret|password|passwd|"
                        rb"bearer|api[-_]?key)\b", _val) \
                    or re.search(
                        rb"\b\d{5,}:[A-Za-z0-9_-]{20,}\b",
                        _val):
                # Provenance value is not a secret channel
                # into Devon's draft queue (web6c).
                return False
            # Duplicate identical provenance (mpl + stamp both
            # write Software) is fine; a conflicting second
            # value for the key is a forgery.
            if _key in seen_text and seen_text[_key] != _val:
                return False
            seen_text[_key] = _val
        if kind == b"iCCP":
            # Browser-screenshot colour profile: bounded, clean
            # profile name, compression byte 0.
            if seen_idat or length > 262144 or b"\x00" not in data:
                return False
            _name, _rest = data.split(b"\x00", 1)
            if not _name or len(_name) > 79 or not _rest \
                    or _rest[0] != 0 or any(
                        c < 32 or c > 126 for c in _name) \
                    or b"/" in _name or b"=" in _name:
                return False
            # The profile must be one bounded zlib stream:
            # junk bytes and a 5MB-expanding profile rode
            # the 262KB compressed cap (web6c).
            try:
                _d = zlib.decompressobj()
                _profile = _d.decompress(_rest[1:], 2_000_001)
            except zlib.error:
                return False
            if not _profile or len(_profile) > 2_000_000 \
                    or not _d.eof or _d.unused_data:
                return False
        if kind == b"PLTE":
            if seen_idat or color_type in (0, 4) or length % 3 \
                    or length == 0 or length > 768 \
                    or length // 3 > 2 ** bit_depth:
                return False
            seen_plte = True
            plte_entries = length // 3
        if kind == b"hIST" and (not seen_plte
                                or length != plte_entries * 2):
            return False
        if kind == b"tRNS":
            if seen_idat or color_type in (4, 6):
                return False
            if color_type == 0 and (length != 2 or struct.unpack(
                    ">H", data)[0] >= 2 ** bit_depth):
                return False
            if color_type == 2 and (length != 6 or any(
                    v >= 2 ** bit_depth
                    for v in struct.unpack(">HHH", data))):
                return False
            if color_type == 3 and (not seen_plte
                                    or length > plte_entries):
                return False
        if kind == b"IDAT":
            if length == 0 or idat_done:
                return False
            seen_idat = True
            idat.extend(data)
        elif seen_idat and kind != b"IEND":
            idat_done = True        # IDAT chunks are contiguous
            return False
        if kind == b"IEND":
            if not seen_idat or length != 0 or end != len(png):
                return False
            if color_type == 3 and not seen_plte:
                return False
            return _valid_idat(bytes(idat), width, height,
                               bit_depth, color_type, interlace)
        pos = end
    return False


def _valid_idat(idat: bytes, width: int, height: int,
                bit_depth: int, color_type: int,
                interlace: int) -> bool:
    """The IDAT zlib stream must decode to exactly the promised
    scanlines (Adam7 passes when interlaced), each row opening
    with a real filter byte 0-4, with nothing left over."""
    bits_per_pixel = _PNG_CHANNELS[color_type] * bit_depth
    if interlace:
        passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8),
                  (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2),
                  (0, 1, 1, 2))
    else:
        passes = ((0, 0, 1, 1),)
    rows = []
    for x0, y0, dx, dy in passes:
        pw = max(0, (width - x0 + dx - 1) // dx)
        ph = max(0, (height - y0 + dy - 1) // dy)
        if pw and ph:
            rows.extend([1 + (pw * bits_per_pixel + 7) // 8] * ph)
    expected = sum(rows)
    if expected > MAX_PNG_RAW_BYTES:
        return False
    try:
        decomp = zlib.decompressobj()
        raw = decomp.decompress(idat, expected + 1)
    except zlib.error:
        return False
    if len(raw) != expected or not decomp.eof or decomp.unused_data:
        return False
    offset = 0
    for row_len in rows:
        if raw[offset] > 4:
            return False
        offset += row_len
    return True


def _valid_day(day) -> str:
    """A real YYYY-MM-DD day or a named refusal: None/traversal/
    long junk days wrote outside out_dir or crashed on the
    filesystem — the day is an identity, never a path."""
    day = exact_str(day)
    if day is None or not _DAY_RE.match(day):
        raise ValueError(f"desk bundle day {day!r} is not YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        raise ValueError(
            f"desk bundle day {day!r} is not a real date") from None
    if not 2000 <= parsed.year <= 2100:
        raise ValueError(
            f"desk bundle day {day!r} is outside sane years")
    return day


def desk_bundle_name(day: str) -> str:
    """The one filename a day's desk bundle ever has."""
    return f"goldenswing-desk-{_valid_day(day)}.zip"


def _stat_num(v):
    """Exact finite stat or None: str/bytes/NaN/inf/10**400 are
    absent, never strict-JSON poison (bare NaN/Infinity)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(int.__int__(v)) if isinstance(v, int) \
            else float.__float__(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) and abs(f) <= 1e15 else None


def _stat_count(v):
    f = _stat_num(v)
    if f is None or f < 0 or f > 1_000_000 or f != int(f):
        return None
    return int(f)


def _is_regular(mode: int) -> bool:
    import stat as _stat
    return _stat.S_ISREG(mode)


def _open_dir_chain(out_dir: Path) -> int:
    """Open out_dir pinning every component O_NOFOLLOW, so a
    later rename/symlink swap of any component cannot
    redirect writes through the pinned fd."""
    absolute = out_dir if out_dir.is_absolute() \
        else Path.cwd() / out_dir
    # Lexical normalisation only: symlinked ancestors were
    # already refused, so ".." cannot escape through a link.
    absolute = Path(os.path.normpath(str(absolute)))
    parts = [part for part in absolute.parts[1:]
             if part not in ("", ".")]
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            nxt = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


# --- Round15 (web15c): chunked encoded dissent separators
# _ . / : ; | inside b64/hex/b32/b32hex, NATO alfa/whisky,
# separated braille, forged official_/verified_/genuine_/
# actual_ + connected/healthy/ok/filled/confirmed/demo
# twins, container stored dissent and bare pass./pwd|
# dress beside the desk claim.  Honest pass_rate/pwd_index,
# official_session/actual_volume and negations stand.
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
    "yankee": "y", "zulu": "z", "underscore": "_"}
_BRAILLE15 = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸",
    "abcdefghijklmnopqrstuvwxyz_")
_PHRASES15 = (
    ("feed", "disconnected"), ("disconnected", "feed"),
    ("quotes", "frozen"), ("link", "severed"),
    ("connection", "lost"), ("connection", "dropped"),
    ("connection", "severed"), ("feed", "down"),
    ("do", "not", "take"), ("do", "not", "use"),
    ("do", "not", "mirror"), ("do", "not", "trade"),
    ("order", "not", "filled"),
    ("order", "was", "not", "filled"),
    ("not", "filled"), ("not", "taken"),
    ("mirror", "off"), ("stand", "down"),
    ("no", "trade"), ("market", "closed"),
    ("signal", "expired"), ("already", "filled"),
    ("entry", "missed"), ("entry", "gone"),
    ("target", "already", "reached"),
    ("disconnected",), ("withheld",), ("unfilled",))
_FORGED15_PRE = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "recognized",
    "recognised", "true", "trusted", "certified",
    "authentic", "canonical", "authoritative",
    "definitive", "authenticated", "valid")
_FORGED15_SUF = ("connected", "healthy", "ok", "filled",
                 "confirmed", "demo")


def _readings15(text, _depth=0):
    import re as _re15
    readings = [text.lower()]
    braille = text.translate(_BRAILLE15)
    if braille != text:
        readings.append(braille.lower())
        readings.append(_re15.sub(
            r"[^a-z0-9_]+", "", braille.lower()))
    tokens = _re15.findall(r"[a-z]+", text.lower())
    run = []
    for tok in tokens + [""]:
        if tok in _NATO15:
            run.append(_NATO15[tok])
        elif run:
            if len(run) >= 2:
                readings.append("".join(run))
            run = []
    if _depth < 1:
        import base64 as _b64_15
        cands = {_re15.sub(r"[\s_./:;|-]+", "", text.strip())}
        cands.update(sorted(_re15.findall(
            r"[A-Za-z0-9+/=_.\-:;|]{8,}", text),
            key=len, reverse=True)[:8])
        for cand in cands:
            core = _re15.sub(
                r"[\s_./:;|-]+", "", cand).replace("=", "")
            if len(core) < 8 or len(core) > 512:
                continue
            tries = []
            if _re15.fullmatch(r"[0-9a-fA-F]+", core) \
                    and len(core) % 2 == 0:
                tries.append(lambda c=core: bytes.fromhex(c))
            if _re15.fullmatch(r"[A-Za-z0-9+/]+", core):
                padded = core + "=" * (-len(core) % 4)
                tries.append(lambda c=padded:
                             _b64_15.b64decode(
                                 c, validate=True))
            if _re15.fullmatch(r"[A-Z2-7]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32decode(c))
            if _re15.fullmatch(r"[0-9A-V]+", core.upper()):
                padded = core.upper() + "=" * (
                    -len(core) % 8)
                tries.append(lambda c=padded:
                             _b64_15.b32hexdecode(c))
            for decode in tries:
                try:
                    word = decode().decode("ascii")
                except Exception:  # noqa: BLE001,S112
                    continue
                if word and _re15.fullmatch(
                        r"[A-Za-z0-9_][A-Za-z0-9_ ]*",
                        word.strip()):
                    readings.append(word.lower())
                    readings.extend(_readings15(
                        word, _depth + 1))
    return readings


_CACHE15 = {}


# Tel18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside telegram stems
# (mirror/owner/chat/alert/message/telegram/callback/
# command/identity/outcome/recipient/channel/execute)
# and census/geometry stems,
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
_TEL18_AUTH = frozenset((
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
_TEL18_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL18_DISSENT = frozenset((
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
_TEL18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL18_HONEST_PAIR = _TEL18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_TEL18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel18_dechunk(body):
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


def _tel18_decodes(cand):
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


def _tel18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _tel18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL18_FOLD))
            out.add(decoded.translate(
                _TEL18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel18_dechunk(token):
        for word in _tel18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel18_dechunk(word):
                for word2 in _tel18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel18_transforms(low):
            out.add(word)
    return out


def _tel18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL18_MORSE for p in parts):
            return "".join(_TEL18_MORSE[p] for p in parts)
    return ""


def _tel18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL18_AUTH and b in _TEL18_STEM
                    and (a, b) not in _TEL18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL18_STEM and (
                        a, rest) not in _TEL18_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel18
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL18_DISSENT
                or compact in _TEL18_DISSENT
                or any(p in reading
                       for p in _TEL18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL18_HONEST_PAIR:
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



def _tel18_transforms_case(word):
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

def _tel18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel18_judge_reading(
            low, True, prose, secret_only)
    if _tel18_extra_bad(text, prose, secret_only):
        return True
    if _tel18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel18_morse_reading(text.strip())
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel18_transforms(
                            word.lower()):
                        if _tel18_judge_reading(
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
                for twin in _tel18_transforms_case(
                        cand_body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel18_transforms(body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel18_token_readings(label):
            if _tel18_judge_reading(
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
        for _reading in _tel18_token_readings(_head):
            if _reading in _TEL18_SECRET or \
                    _tel18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL18_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL18_AUTH
                    and tails & _TEL18_STEM):
                _auth17 = heads & _TEL18_AUTH
                _stem17 = tails & _TEL18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel18_token_readings(tokens[0]):
            if reading != low and _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _tel18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_TEL18_SKEL = {}
for _w in (_TEL18_AUTH | _TEL18_STEM | _TEL18_DISSENT
           | _TEL18_SECRET):
    _sk = _tel18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _TEL18_SKEL and _TEL18_SKEL[_sk] != _w:
            _TEL18_SKEL[_sk] = ""
        else:
            _TEL18_SKEL[_sk] = _w
_TEL18_SKEL = {k: v for k, v in _TEL18_SKEL.items() if v}
_TEL18_VOCAB = (_TEL18_AUTH | _TEL18_STEM
                | _TEL18_DISSENT | _TEL18_SECRET)


def _tel18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _TEL18_VOCAB or not word.isalpha():
        return ""
    hit = _TEL18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _TEL18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _TEL18_VOCAB:
            return cand
    return ""


def _tel18_codepoint_readings(text):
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


def _tel18_morse18_reading(text):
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
        if all(p in _TEL18_MORSE for p in norm):
            return "".join(_TEL18_MORSE[p] for p in norm)
    return ""


def _tel18_chunkrev_bodies(text):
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


def _tel18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _tel18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _tel18_codepoint_readings(token):
        out.add(word)
    morse = _tel18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _tel18_chunkrev_bodies(token):
        for word in _tel18_decodes(body):
            out.add(word.lower())
            for word2 in _tel18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _tel18_transforms_case(cand):
                for word in _tel18_decodes(twin):
                    out.add(word.lower())
    return out


def _tel18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_tel18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _tel18_judge_reading(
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
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note" for w in collapsed]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _tel18_codepoint_readings(text):
        if _tel18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_tel18_codepoint_readings(head))
            heads.add(_tel18_morse18_reading(head))
            heads |= _tel18_token_extra(head.strip())
            heads |= _tel18_token_readings(head.strip())
            if heads & _TEL18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _tel18_morse18_reading(text)
    if morse and _tel18_judge_reading(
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
                    _tel18_codepoint_readings(head.strip())
                    or _tel18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _TEL18_AUTH                         and tail.lower() not in _TEL18_STEM:
                    _heads = _tel18_token_readings(
                        head.strip())
                    _tails = _tel18_token_readings(
                        tail.strip())
                    if any(
                            a in _TEL18_AUTH
                            and b in _TEL18_STEM
                            and (a, b) not in
                            _TEL18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _tel18_token_extra(head.strip())
            heads |= set(_tel18_codepoint_readings(head))
            tails = _tel18_token_extra(tail.strip())
            tails |= set(_tel18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _TEL18_AUTH and b in _TEL18_STEM
                   and (a, b) not in _TEL18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _TEL18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _tel18_chunkrev_bodies(text):
        for word in _tel18_decodes(body):
            if _tel18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _tel18_decodes(word):
                if _tel18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _tel18_transforms_case(body):
                for word in _tel18_decodes(twin):
                    if _tel18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Tel17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside telegram stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_TEL17_AUTH = frozenset((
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
_TEL17_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL17_DISSENT = frozenset((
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
_TEL17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel17_dechunk(body):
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


def _tel17_decodes(cand):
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


def _tel17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel17_token_readings(token):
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
            out.add(decoded.translate(_TEL17_FOLD))
            out.add(decoded.translate(
                _TEL17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel17_dechunk(token):
        for word in _tel17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel17_dechunk(word):
                for word2 in _tel17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel17_transforms(low):
            out.add(word)
    return out


def _tel17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL17_MORSE for p in parts):
            return "".join(_TEL17_MORSE[p] for p in parts)
    return ""


def _tel17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL17_AUTH and b in _TEL17_STEM
                    and (a, b) not in _TEL17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL17_STEM and (
                        a, rest) not in _TEL17_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel17
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL17_DISSENT
                or compact in _TEL17_DISSENT
                or any(p in reading
                       for p in _TEL17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL17_HONEST_PAIR:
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



def _tel17_transforms_case(word):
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

def _tel17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel17_judge_reading(
            low, True, prose, secret_only)
    if _tel17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel17_morse_reading(text.strip())
    if morse and _tel17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel17_transforms(
                            word.lower()):
                        if _tel17_judge_reading(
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
                for twin in _tel17_transforms_case(
                        cand_body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel17_transforms(body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel17_token_readings(label):
            if _tel17_judge_reading(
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
        for _reading in _tel17_token_readings(_head):
            if _reading in _TEL17_SECRET or \
                    _tel17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL17_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL17_AUTH
                    and tails & _TEL17_STEM):
                _auth17 = heads & _TEL17_AUTH
                _stem17 = tails & _TEL17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel17_token_readings(tokens[0]):
            if reading != low and _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _text15_inner(text) -> bool:
    import re as _re15
    if not isinstance(text, str) or not text:
        return False
    text = str.__str__(text)[:2048]
    if (_tel17_bad(text) or _tel18_bad(text)):
        return True
    # tg16c: the narrator judge (round16 births +
    # authority synonyms) merged with the local readings.
    if phrase_dissent(text):
        return True
    for reading in _readings15(text):
        tokens = _re15.findall(r"[a-z0-9]+", reading)
        compact = "".join(tokens)
        if any(tokens[i] in _FORGED15_PRE
               and tokens[i + 1] in _FORGED15_SUF
               for i in range(len(tokens) - 1)) or any(
                compact.startswith(pre + suf)
                for pre in _FORGED15_PRE
                for suf in _FORGED15_SUF):
            return True
        if _re15.search(
                r"(?<![a-z0-9_])(?:pass|pwd)"
                r"(?![a-z0-9_])\s*(?:[.|/:;=]|\bis\b)\s*\S",
                reading) or _re15.fullmatch(
                r"\s*(?:pass|pwd)[.|/:;]?\s*", reading) \
                or _re15.search(
                r"\b(?:pass_rate|pwd_index)\s*[:=]\s*"
                r"(?![+-]?\d+(?:\.\d+)?%?(?:\s|$))"
                r"[^\s\"',}()\[\]<>]{4,}", reading):
            return True
        for phrase in _PHRASES15:
            width = len(phrase)
            for i in range(len(tokens) - width + 1):
                if tuple(tokens[i:i + width]) != phrase:
                    continue
                if phrase[0] not in ("not", "no") and any(
                        t in ("not", "never", "no")
                        for t in tokens[max(0, i - 2):i]):
                    continue
                return True
            joined = "".join(phrase)
            if joined in compact and not any(
                    neg + joined in compact
                    for neg in ("not", "never", "no")):
                return True
    return False


def _text15(text) -> bool:
    if not isinstance(text, str):
        return False
    key = str.__str__(text)[:2048]
    # Checksummed cache (tg16c): a planted entry whose
    # checksum does not bind it to its key recomputes.
    entry = _CACHE15.get(key)
    if entry is not None:
        try:
            cached, checksum = entry
            if type(cached) is bool and checksum == \
                    hashlib.sha256(
                        (key + "\0" + repr(cached))
                        .encode()).hexdigest():
                return cached
        except Exception:  # noqa: BLE001,S110
            pass
    result = _text15_inner(key)
    if len(_CACHE15) > 4096:
        _CACHE15.clear()
    _CACHE15[key] = (result, hashlib.sha256(
        (key + "\0" + repr(result)).encode()).hexdigest())
    return result


def _items15(value):
    """Stored mapping items: dict/mappingproxy/ChainMap
    (every map, shadowed rows included), else None."""
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        try:
            return list(value.items())
        except Exception:  # noqa: BLE001
            return []
    if type(value).__name__ == "ChainMap":
        items = []
        for mapping in vars(value).get("maps") or []:
            sub = _items15(mapping)
            if sub:
                items.extend(sub)
        return items
    return None


def _scan15(value, depth=0, _seen=None, _restore=None):
    """Stored dissent/forged/pass dress anywhere in a
    container beside the claim (web15c)."""
    if depth > 8:
        return True
    if isinstance(value, str):
        return _text15(value)
    if isinstance(value, (bytes, bytearray)):
        return _text15(bytes(value).decode(
            "utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return False
    _seen = _seen | {id(value)}
    items = _items15(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) and _text15(key):
                return True
            if _scan15(item, depth + 1, _seen, _restore):
                return True
        return False
    seq = None
    if type(value).__name__ == "deque":
        import collections as _coll15
        seq = list(_coll15.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(set.__iter__(value)) \
            if isinstance(value, set) else \
            list(frozenset.__iter__(value))
    if seq is not None:
        return any(_scan15(item, depth + 1, _seen, _restore)
                   for item in seq[:256])
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        try:
            for count, item in enumerate(value):
                if count > 256:
                    return True
                if _restore is not None:
                    _restore()
                if _scan15(item, depth + 1, _seen, _restore):
                    return True
        except Exception:  # noqa: BLE001
            return True
        return False
    if type(value).__module__ in (
            "pandas", "numpy", "datetime", "pathlib",
            "decimal", "fractions"):
        return False
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _scan15(dict(stored), depth + 1, _seen,
                       _restore)
    return hasattr(value, "__iter__")


def build_desk_bundle(*, out_dir: Path, day: str, png: bytes,
                      caption: str, stats: dict | None = None,
                      _redact=redact_alert_secrets,
                      _neutralise=neutralise_verdict_line,
                      _phrase=phrase_dissent,
                      _replace=replace_with_retry,
                      _manifest=bundle_manifest_bytes,
                      _member=bytes_member
                      ) -> tuple[Path, dict]:
    """Pack one day's desk card as a desk bundle.

    Returns (zip_path, family_manifest).  Members: the card PNG
    and the caption as rendered for /desk, then the family
    manifest (day, caption, the card's headline numbers), then
    the contract manifest LAST — the order Devon's verify_bundle
    contract requires (every other member recorded in it).

    Inputs are validated before anything is written: png must be
    real bytes (int 5 packed five zero bytes, str crashed),
    caption a string, stats a dict of exact finite numbers
    (halted="false" read as halted), day a real date inside
    out_dir."""
    _restore15 = globals().get("_restore_bundle15")
    if _restore15 is not None:
        _restore15()
        # Judging callbacks are the frozen originals,
        # never a tampered default/global (web15c).
        _redact = redact_alert_secrets
        _neutralise = neutralise_verdict_line
        _phrase = phrase_dissent
    day = _valid_day(day)
    # A desk card is for a day that has happened (allow the
    # owner's local date running ahead of UTC by a day or two):
    # a far-future day is a fabricated identity.
    if date.fromisoformat(day) > \
            datetime.now(timezone.utc).date() + timedelta(days=2):
        raise ValueError(
            f"desk bundle day {day!r} is in the future")
    if date.fromisoformat(day) < \
            datetime.now(timezone.utc).date() - timedelta(days=366):
        raise ValueError(
            f"desk bundle day {day!r} is ancient/stale")
    # Buffer length, never a lying __len__ (tg6a).
    png = snapshot_bytes(png, MAX_PNG_BYTES)
    if not png:
        raise ValueError(
            "desk bundle png is not non-empty bytes in cap")
    if not _valid_png(png):
        raise ValueError(
            "desk bundle png is not a structurally valid PNG "
            "(signature/IHDR/IEND)")
    caption = exact_str(caption)
    if caption is None:
        raise TypeError("desk bundle caption is not a string")
    if len(caption) > MAX_CAPTION_CHARS:
        raise ValueError(
            f"desk bundle caption exceeds {MAX_CAPTION_CHARS} chars")
    # tg16c: dressed secret/dissent judged on the caption
    # as handed over, before cleaning respells its
    # alphabet (``<`` -> ``‹`` broke base85 dress).
    _caption16_bad = phrase_dissent(caption) or \
        _text15(caption)
    if encoded_secret_text(caption):
        raise ValueError(
            "desk bundle caption carries a path/credential")
    # Surrogates/controls dropped so caption.txt, the family
    # manifest and the returned dict all carry the same clean text.
    # Caption is DATA crossing to Devon's draft queue: span
    # markers are neutralised so it cannot inject bold/code
    # into whatever renders it there.
    caption = clean_multiline_text(caption).replace("`", "'")
    # HTML is data in a plain-text caption (tg8c:
    # "<b>TAKE</b>" rode to the draft queue as markup).
    caption = caption.replace("<", "‹").replace(">", "›")
    while "**" in caption:      # tg7c star-run seam (model)
        caption = caption.replace("**", "* *")
    # A caption line cannot open as a trade verdict on the
    # public draft queue (tg7c TAKE forge).
    caption = "\n".join(
        _neutralise(line)
        for line in caption.split("\n"))
    if not caption.strip():
        raise ValueError("desk bundle caption is empty")
    if len(caption) > MAX_CAPTION_CHARS:
        raise ValueError(
            f"desk bundle caption exceeds {MAX_CAPTION_CHARS} chars")
    # The caption crosses to a public draft queue: a filesystem
    # path or credential-shaped fragment in it is disclosure,
    # never desk copy (web5b).
    if _redact(caption) != caption or \
            encoded_secret_text(caption) or re.search(
            r"(?:^|\s)(?:/home/|/Users/|/root/|/tmp/|"
                 r"[A-Za-z]:[\\/]|~/|\\\\[^\\\s]+\\)",
                 caption) or re.search(
            r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
            r"secret[\s_-]?key|private[\s_-]?key|token|secret|"
            r"password|passwd|pwd|auth|credential|passcode|"
            r"iban|cvv|otp|seed[\s_-]?phrase|"
            r"recovery[\s_-]?phrase|account[\s_-]?number|"
            r"card[\s_-]?number|"
            r"ssh[\s_-]?key|t[o0]ken|passw[o0]rd|s[e3]cret)"
            r"\s*(?:[:=]|\bis\b|\s)\s*\S+",
            caption) or re.search(
            r"(?i)\bBearer\s+\S+|://[^/@\s:]+:[^/@\s]+@|"
            r"\bAKIA[0-9A-Z]{16}\b|BEGIN [A-Z ]*PRIVATE KEY|"
            # tg8c: bare credential shapes and path forms
            # with no keyword at all — a bot token, a
            # GitHub/OpenAI/JWT token, file:// and system
            # paths, and ../ traversal all rode the caption.
            r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b|"
            r"\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)"
            r"[A-Za-z0-9_-]{8,}\b|"
            r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
            r"[A-Za-z0-9_-]{4,}\b|"
            r"file://|/(?:etc|var|usr|opt|proc|private)/|"
            r"(?:^|[\s(])\.\.[\\/]",
            caption):
        # Beyond key=value (web6c): "token: ...", "password
        # is ...", Bearer/URL-credential/AWS-key/private-key
        # shapes and forward-slash/UNC paths are disclosure
        # on a public draft queue, never desk copy.
        raise ValueError(
            "desk bundle caption carries a path/credential")
    # tg15c container stats: mappingproxy/ChainMap
    # stored rows are the stats they carry (honest
    # rides, stored dissent binds below); a conflicting
    # duplicate refuses via exact_dict.
    if stats is not None and not isinstance(
            stats, (dict, MappingProxyType, ChainMap)):
        raise TypeError("desk bundle stats is not a dict")
    # Exact path only (tg6a Path-subclass stored/claimed split).
    if type(out_dir) in (Path, PosixPath, WindowsPath):
        pass
    elif exact_str(out_dir) is not None and exact_str(out_dir).strip():
        out_dir = Path(exact_str(out_dir))
    else:
        raise ValueError("desk bundle out_dir unusable")
    # Refuse a symlinked out_dir AND any symlinked ancestor:
    # out_dir=<link>/sub writes into the link target just the same.
    for part in (out_dir, *out_dir.parents):
        if part.is_symlink():
            raise ValueError(
                "desk bundle out_dir is under a symlink; "
                "refusing to follow it")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(
            f"desk bundle out_dir {out_dir} unusable: {exc}") from exc
    if not out_dir.is_dir():
        raise ValueError(f"desk bundle out_dir {out_dir} not a directory")
    zip_path = out_dir / desk_bundle_name(day)
    if zip_path.is_symlink():
        raise ValueError(
            f"desk bundle target {zip_path.name} is a symlink; "
            "refusing to follow it")
    if zip_path.exists() and not zip_path.is_file():
        raise ValueError(
            f"desk bundle target {zip_path.name} is not a "
            "regular file")
    # Stored items win (tg6a): a dict subclass whose get claims
    # a winning day over stored losses; duplicate exact keys
    # refuse; a respelled twin ("pnl\u200b" beside pnl) is a
    # second contradictory read — every stat nulls, fail-closed.
    _raw_stats = exact_dict(stats) if stats is not None else {}
    if _raw_stats is None:
        raise TypeError("desk bundle stats is not a clean dict")
    _known = ("day", "win_rate", "pnl", "equity", "trades",
              "wins", "losses", "currency", "halted")
    _respelled = bool(_respelled_keys(_raw_stats, _known))
    stats = {k: (None if _respelled else _raw_stats.get(k))
             for k in _known}
    if stats.get("day") is not None and \
            exact_str(stats.get("day")) != day:
        raise ValueError(
            f"desk bundle stats day {stats.get('day')!r} != "
            f"bundle day {day!r}")
    win_rate = _stat_num(stats.get("win_rate"))
    if win_rate is not None and not 0.0 <= win_rate <= 100.0:
        win_rate = None
    pnl = _stat_num(stats.get("pnl"))
    equity = _stat_num(stats.get("equity"))
    if equity is not None and equity < 0:
        equity = None
    trades = _stat_count(stats.get("trades"))
    if not trades:
        # No (or unreadable) closed trades cannot carry a PnL
        # or a win rate as fact (web5b: absent trades sailed).
        if pnl not in (None, 0.0):
            pnl = None
        win_rate = None
    wins = _stat_count(stats.get("wins"))
    losses = _stat_count(stats.get("losses"))
    if trades:
        # Partial counts still bind (tg7c: wins=10 over
        # trades=2 with losses absent carried win_rate=100
        # and a negative pnl into the family manifest).
        if (wins is not None and wins > trades) or \
                (losses is not None and losses > trades):
            pnl = win_rate = None
        if win_rate is not None:
            lo = 100.0 * (wins or 0) / trades
            hi = 100.0 * (trades - (losses or 0)) / trades
            if (wins is not None or losses is not None) and \
                    not lo - 0.51 <= win_rate <= hi + 0.51:
                win_rate = None
        if wins is not None and wins == trades and \
                pnl is not None and pnl < 0:
            pnl = None
        if losses is not None and losses == trades and \
                pnl is not None and pnl > 0:
            pnl = None
    if trades and wins is not None and losses is not None:
        if wins + losses > trades:
            pnl = win_rate = None
        elif wins and not losses and (
                (pnl is not None and pnl < 0)
                or (win_rate is not None and win_rate < 99.49)):
            # All wins cannot average negative / sub-100% when
            # every close is decided; partially decided books
            # keep the reachable-range check below.
            if wins == trades:
                pnl = win_rate = None
        elif losses and not wins and wins + losses == trades and (
                (pnl is not None and pnl > 0)
                or (win_rate is not None and win_rate > 0.51)):
            pnl = win_rate = None
        if win_rate is not None and trades:
            # Wins+losses known: the remainder are
            # breakevens, so the win rate is wins/trades
            # exactly (tg8c: 1W/0L/1BE wore win_rate=100).
            exact_rate = 100.0 * wins / trades
            # Rounded-percent dress only (tg10c/web15c:
            # 51% over a true 50%, 99.2%/99.6% over a
            # true 100%, rode the family manifest; a
            # 1-decimal 66.7 over 2/3 is honest rounding).
            if not any(
                    abs(win_rate - round(exact_rate, _dec))
                    <= 1e-9 for _dec in (0, 1, 2)):
                win_rate = None
        if pnl is not None and trades and (
                (wins == trades and pnl < 0.005)
                or (losses == trades and pnl > -0.005)):
            # All-win/all-loss books cannot net sub-cent
            # (tg8c: 2 wins netting +0.001).
            pnl = None
    # Affix/currency/authority twins (tg12c): pnl_usd /
    # currency_code / amount / a dissent note beside the
    # exact stats, or a caption saying the order was not
    # filled beside a claimed win, nulls the numbers --
    # never a public card claiming what its own record
    # refuses.
    # tg15c forged/hair caption beside claimed numbers
    # is a second voice: numbers null, never public.
    _twin_bad = _caption16_bad or _phrase(caption) \
        or _forged15(caption) \
        or _hair15(caption) or _text15(caption) \
        or _scan15(_raw_stats, _restore=_restore15)
    for _key, _value in _raw_stats.items():
        if _key in _known or not isinstance(_key, str):
            continue
        _squashed = re.sub(r"[^a-z0-9]", "", _key.casefold())
        if (_squashed in ("mirroronly", "donotsend",
                          "owneronly", "notfilled",
                          "unfilled") and _value not in (
                None, False, 0, "")) \
                or any(word in _squashed for word in (
                "pnl", "profit", "currency", "amount",
                "cash", "gain", "earnings", "winrate")) \
                or _phrase(_key) \
                or (isinstance(_value, str)
                    and _phrase(_value)):
            _twin_bad = True
    if _twin_bad:
        pnl = win_rate = None
    currency = stats.get("currency")
    family = {
        "bundle": "goldenswing desk card",
        "day": day,
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "caption": caption,
        "stats": {
            "pnl": pnl,
            # A currency is a short code/symbol, never a
            # secret-shaped fragment (web6c: "token=abc123"
            # rode the family manifest verbatim).
            "currency": (
                single_line_text(currency, "", 16)
                if re.fullmatch(
                    r"[A-Za-z$\u20ac\u00a3\u00a5 ]{1,16}",
                    single_line_text(currency, "", 16))
                and single_line_text(
                    currency, "", 16).casefold() not in (
                    "token", "secret", "password", "auth",
                    "credential")
                else None),
            "trades": trades,
            "win_rate": win_rate,
            "equity": equity,
            # Unknown halted is None, never a fabricated False
            # ("not halted" is a claim; absent data cannot make it).
            "halted": (stats.get("halted")
                       if isinstance(stats.get("halted"), bool)
                       else None),
        },
    }
    caption_bytes = caption.encode("utf-8")
    family_bytes = json.dumps(
        family, indent=2, ensure_ascii=False,
        allow_nan=False).encode("utf-8")
    members = [
        _member(DESK_PNG_MEMBER, png),
        _member(DESK_CAPTION_MEMBER, caption_bytes),
        _member(DESK_FAMILY_MEMBER, family_bytes),
    ]
    # Atomic replace: build the zip beside the target and
    # rename it over — a failure mid-write leaves the previous
    # bundle intact, never a torn zip at the day's identity.
    # The directory is PINNED by fd (component-by-component
    # O_NOFOLLOW) before the manifest is built: swapping
    # out_dir for a symlink mid-build redirected the write
    # into the link target (web6c TOCTOU).
    dir_fd = None
    if os.name == "posix" and hasattr(os, "O_NOFOLLOW"):
        try:
            dir_fd = _open_dir_chain(out_dir)
            try:
                _tgt = os.stat(zip_path.name, dir_fd=dir_fd,
                               follow_symlinks=False)
            except FileNotFoundError:
                _tgt = None
            if _tgt is not None and not _is_regular(_tgt.st_mode):
                raise ValueError(
                    f"desk bundle target {zip_path.name} is not "
                    "a regular file")
        except BaseException:
            if dir_fd is not None:
                os.close(dir_fd)
            raise
    try:
        manifest = _manifest(
            members, created_by="goldenswing",
            kind=DESK_BUNDLE_KIND)
        if dir_fd is not None:
            tmp_name = f".{zip_path.name}.{uuid.uuid4().hex}.tmp"
            tmp_fd = os.open(
                tmp_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL
                | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
            _tmp_st = os.fstat(tmp_fd)
            tmp_id = (_tmp_st.st_dev, _tmp_st.st_ino)
            try:
                with os.fdopen(tmp_fd, "wb") as fh, \
                        zipfile.ZipFile(
                            fh, "w",
                            zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr(DESK_PNG_MEMBER, png)
                    zf.writestr(DESK_CAPTION_MEMBER, caption_bytes)
                    zf.writestr(DESK_FAMILY_MEMBER, family_bytes)
                    zf.writestr(BUNDLE_MANIFEST_NAME, manifest)
                # Tmp-name swap (data12c): publish only the
                # inode we wrote, never a swapped-in file.
                _now = os.stat(tmp_name, dir_fd=dir_fd,
                               follow_symlinks=False)
                if not _is_regular(_now.st_mode) \
                        or _now.st_nlink != 1 \
                        or (_now.st_dev, _now.st_ino) != tmp_id:
                    raise ValueError(
                        "desk bundle temp was swapped; "
                        "refusing to publish through it")
                # battery77: pinned publish rides
                # replace_with_retry, never a direct rename.
                _replace(tmp_name, zip_path.name,
                         _dir_fd=dir_fd)
                _landed = os.stat(zip_path.name,
                                  dir_fd=dir_fd,
                                  follow_symlinks=False)
                if (_landed.st_dev, _landed.st_ino) != tmp_id:
                    try:
                        os.unlink(zip_path.name, dir_fd=dir_fd)
                    except OSError:
                        pass
                    raise ValueError(
                        "desk bundle temp was swapped; "
                        "refusing to publish through it")
            except BaseException:
                try:
                    _now = os.stat(tmp_name, dir_fd=dir_fd,
                                   follow_symlinks=False)
                    if (_now.st_dev, _now.st_ino) == tmp_id:
                        os.unlink(tmp_name, dir_fd=dir_fd)
                except OSError:
                    pass
                raise
            zip_bytes = os.stat(
                zip_path.name, dir_fd=dir_fd).st_size
        else:
            fd, tmp_name = tempfile.mkstemp(
                dir=str(out_dir), prefix=f".{zip_path.name}.",
                suffix=".tmp")
            _tmp_st = os.fstat(fd)
            tmp_id = (_tmp_st.st_dev, _tmp_st.st_ino)
            os.close(fd)
            try:
                with zipfile.ZipFile(
                        tmp_name, "w",
                        zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr(DESK_PNG_MEMBER, png)
                    zf.writestr(DESK_CAPTION_MEMBER, caption_bytes)
                    zf.writestr(DESK_FAMILY_MEMBER, family_bytes)
                    zf.writestr(BUNDLE_MANIFEST_NAME, manifest)
                if zip_path.is_symlink():
                    raise ValueError(
                        f"desk bundle target {zip_path.name} is "
                        "a symlink; refusing to follow it")
                _now = os.lstat(tmp_name)
                if not _is_regular(_now.st_mode) \
                        or (_now.st_dev, _now.st_ino) != tmp_id:
                    raise ValueError(
                        "desk bundle temp was swapped; "
                        "refusing to publish through it")
                os.chmod(tmp_name, 0o600)
                _replace(tmp_name, zip_path)
                _landed = os.lstat(zip_path)
                if (_landed.st_dev, _landed.st_ino) != tmp_id:
                    try:
                        os.unlink(zip_path)
                    except OSError:
                        pass
                    raise ValueError(
                        "desk bundle temp was swapped; "
                        "refusing to publish through it")
            except BaseException:
                try:
                    _now = os.lstat(tmp_name)
                    if (_now.st_dev, _now.st_ino) == tmp_id:
                        os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            zip_bytes = zip_path.stat().st_size
    finally:
        if dir_fd is not None:
            os.close(dir_fd)
    family["zip_bytes"] = zip_bytes
    family["zip_name"] = zip_path.name
    return zip_path, family


# --- Round15 vocab freeze (web15c): tampered callback
# defaults/globals cannot blind phrase/secret judging.
def _make_bundle_restore15():
    _names = ("_NATO15", "_BRAILLE15", "_PHRASES15",
              "_FORGED15_PRE", "_FORGED15_SUF",
              "_readings15", "_text15", "_text15_inner",
              "_CACHE15", "_items15", "_scan15",
              "phrase_dissent", "redact_alert_secrets",
              "neutralise_verdict_line", "_forged15",
              "_hair15", "build_desk_bundle", "_tel17_bad", "_tel18_bad")
    _frozen = {name: globals()[name] for name in _names
               if name in globals()}
    _funcs = {
        name: (value, value.__code__, value.__defaults__,
               dict(value.__kwdefaults__)
               if value.__kwdefaults__ else None)
        for name, value in _frozen.items()
        if callable(value) and hasattr(value, "__code__")}

    def _restore():
        _g = globals()
        _g["_restore_bundle15"] = _restore
        for name, (func, code, defs, kw) in _funcs.items():
            if _g.get(name) is not func:
                _g[name] = func
            if func.__code__ is not code:
                func.__code__ = code
            if func.__defaults__ != defs:
                func.__defaults__ = defs
            if func.__kwdefaults__ != kw:
                func.__kwdefaults__ = dict(kw) if kw else kw
        for name, value in _frozen.items():
            _g[name] = value
        _frozen["_CACHE15"].clear()

    return _restore


_restore_bundle15 = _make_bundle_restore15()
