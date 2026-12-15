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
from pathlib import Path

from .bundle import BUNDLE_MANIFEST_NAME, bundle_manifest_bytes, bytes_member
from .model import clean_multiline_text, single_line_text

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


def _valid_png(png: bytes) -> bool:
    """Structural PNG: signature, IHDR first (13 bytes, sane
    dimensions, good CRC), at least one IDAT (image data — a
    header-only shell is not a card), chunk lengths inside the
    buffer, and IEND exactly at the end — no trailing payload.
    A magic prefix on junk is not a card."""
    if len(png) < 8 + 25 + 12 or not png.startswith(_PNG_MAGIC):
        return False
    pos = 8
    first = True
    seen_idat = False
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
            if width == 0 or height == 0 \
                    or width > MAX_PNG_DIMENSION \
                    or height > MAX_PNG_DIMENSION \
                    or width * height > MAX_PNG_PIXELS:
                return False
            first = False
        if kind == b"IDAT":
            if length == 0:
                return False
            seen_idat = True
        if kind == b"IEND":
            return seen_idat and length == 0 and end == len(png)
        pos = end
    return False


def _valid_day(day) -> str:
    """A real YYYY-MM-DD day or a named refusal: None/traversal/
    long junk days wrote outside out_dir or crashed on the
    filesystem — the day is an identity, never a path."""
    if not isinstance(day, str) or not _DAY_RE.match(day):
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
        f = float(v)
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
    if not isinstance(png, (bytes, bytearray, memoryview)) \
            or not len(png):
        raise ValueError("desk bundle png is not non-empty bytes")
    if len(png) > MAX_PNG_BYTES:
        raise ValueError(
            f"desk bundle png is {len(png)} bytes, over the "
            f"{MAX_PNG_BYTES}-byte card cap")
    png = bytes(png)
    if not _valid_png(png):
        raise ValueError(
            "desk bundle png is not a structurally valid PNG "
            "(signature/IHDR/IEND)")
    if not isinstance(caption, str):
        raise TypeError("desk bundle caption is not a string")
    if len(caption) > MAX_CAPTION_CHARS:
        raise ValueError(
            f"desk bundle caption exceeds {MAX_CAPTION_CHARS} chars")
    # Surrogates/controls dropped so caption.txt, the family
    # manifest and the returned dict all carry the same clean text.
    caption = clean_multiline_text(caption)
    if not caption.strip():
        raise ValueError("desk bundle caption is empty")
    if stats is not None and not isinstance(stats, dict):
        raise TypeError("desk bundle stats is not a dict")
    if not isinstance(out_dir, (str, Path)) or not str(out_dir).strip():
        raise ValueError(f"desk bundle out_dir {out_dir!r} unusable")
    out_dir = Path(out_dir)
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
    stats = dict(stats or {})
    if "day" in stats and stats.get("day") != day:
        raise ValueError(
            f"desk bundle stats day {stats.get('day')!r} != "
            f"bundle day {day!r}")
    win_rate = _stat_num(stats.get("win_rate"))
    if win_rate is not None and not 0.0 <= win_rate <= 100.0:
        win_rate = None
    currency = stats.get("currency")
    family = {
        "bundle": "goldenswing desk card",
        "day": day,
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "caption": caption,
        "stats": {
            "pnl": _stat_num(stats.get("pnl")),
            "currency": (single_line_text(currency, "", 16)
                         or None),
            "trades": _stat_count(stats.get("trades")),
            "win_rate": win_rate,
            "equity": _stat_num(stats.get("equity")),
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
        os.chmod(tmp_name, 0o644)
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
