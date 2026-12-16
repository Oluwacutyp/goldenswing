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

import json
import math
import os
import re
import struct
import tempfile
import zipfile
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PosixPath, WindowsPath

from ..live.preflight import _respelled_keys
from .bundle import BUNDLE_MANIFEST_NAME, bundle_manifest_bytes, bytes_member
from .model import (
    clean_multiline_text,
    exact_dict,
    exact_str,
    single_line_text,
    snapshot_bytes,
)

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
        if kind == b"sBIT" and length != _PNG_CHANNELS[color_type]:
            return False
        if kind == b"bKGD" and length != (
                1 if color_type == 3 else
                2 if color_type in (0, 4) else 6):
            return False
        if kind == b"tEXt":
            if seen_idat or length > 512 or b"\x00" not in data:
                return False
            _key, _val = data.split(b"\x00", 1)
            if _key not in (b"Software", b"Renderer") \
                    or not _val or len(_val) > 128 \
                    or any(c < 32 or c > 126 for c in _val) \
                    or b"/" in _val or b"=" in _val:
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
        if kind == b"PLTE":
            if seen_idat or color_type in (0, 4) or length % 3 \
                    or length == 0 or length > 768 \
                    or length // 3 > 2 ** bit_depth:
                return False
            seen_plte = True
        if kind == b"hIST" and (not seen_plte or length % 2):
            return False
        if kind == b"tRNS" and (seen_idat
                                or color_type in (4, 6)):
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


def build_desk_bundle(*, out_dir: Path, day: str, png: bytes,
                      caption: str, stats: dict | None = None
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
    # Surrogates/controls dropped so caption.txt, the family
    # manifest and the returned dict all carry the same clean text.
    # Caption is DATA crossing to Devon's draft queue: span
    # markers are neutralised so it cannot inject bold/code
    # into whatever renders it there.
    caption = clean_multiline_text(caption).replace(
        "`", "'").replace("**", "* *")
    if not caption.strip():
        raise ValueError("desk bundle caption is empty")
    if len(caption) > MAX_CAPTION_CHARS:
        raise ValueError(
            f"desk bundle caption exceeds {MAX_CAPTION_CHARS} chars")
    # The caption crosses to a public draft queue: a filesystem
    # path or credential-shaped fragment in it is disclosure,
    # never desk copy (web5b).
    if re.search(r"(?:^|\s)(?:/home/|/Users/|/root/|/tmp/|"
                 r"[A-Za-z]:\\|~/)", caption) or re.search(
            r"(?i)\b(?:token|secret|password|api[_-]?key)\s*=",
            caption):
        raise ValueError(
            "desk bundle caption carries a path/credential")
    if stats is not None and not isinstance(stats, dict):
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
    if trades and wins is not None and losses is not None:
        if wins + losses > trades:
            pnl = win_rate = None
        elif wins and not losses and (
                (pnl is not None and pnl < 0)
                or (win_rate is not None and win_rate < 99.0)):
            # All wins cannot average negative / sub-100% when
            # every close is decided; partially decided books
            # keep the reachable-range check below.
            if wins == trades:
                pnl = win_rate = None
        elif losses and not wins and wins + losses == trades and (
                (pnl is not None and pnl > 0)
                or (win_rate is not None and win_rate > 1.0)):
            pnl = win_rate = None
        if win_rate is not None and trades:
            lo = 100.0 * wins / trades
            hi = 100.0 * (wins + trades - wins - losses) / trades
            if not lo - 1.0 <= win_rate <= hi + 1.0:
                win_rate = None
    currency = stats.get("currency")
    family = {
        "bundle": "goldenswing desk card",
        "day": day,
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "caption": caption,
        "stats": {
            "pnl": pnl,
            "currency": (single_line_text(currency, "", 16)
                         or None),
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
        bytes_member(DESK_PNG_MEMBER, png),
        bytes_member(DESK_CAPTION_MEMBER, caption_bytes),
        bytes_member(DESK_FAMILY_MEMBER, family_bytes),
    ]
    # Atomic replace: build the zip beside the target and
    # os.replace it over — a failure mid-write leaves the previous
    # bundle intact, never a torn zip at the day's identity.
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out_dir), prefix=f".{zip_path.name}.", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_name, "w",
                             zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(DESK_PNG_MEMBER, png)
            zf.writestr(DESK_CAPTION_MEMBER, caption_bytes)
            zf.writestr(DESK_FAMILY_MEMBER, family_bytes)
            zf.writestr(BUNDLE_MANIFEST_NAME, bundle_manifest_bytes(
                members, created_by="goldenswing",
                kind=DESK_BUNDLE_KIND))
        if zip_path.is_symlink():
            raise ValueError(
                f"desk bundle target {zip_path.name} is a symlink; "
                "refusing to follow it")
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, zip_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    family["zip_bytes"] = zip_path.stat().st_size
    family["zip_name"] = zip_path.name
    return zip_path, family
