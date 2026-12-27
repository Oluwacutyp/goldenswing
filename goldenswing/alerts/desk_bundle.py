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


def _text15_inner(text) -> bool:
    import re as _re15
    if not isinstance(text, str) or not text:
        return False
    text = str.__str__(text)[:2048]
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
              "_hair15", "build_desk_bundle")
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
