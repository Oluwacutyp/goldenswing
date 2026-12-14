"""The shared bundle contract — GoldenSwing side (WS1-P7).

Devon's Archivist (nomorals/archives.py, WS1-P5) defines ONE bundle
format for every family that packs files into a transportable unit:
a zip or tar-family archive carrying a manifest member,
``bundle.manifest.json``, written LAST, whose JSON shape is the
cross-repo contract::

    {"format": "nomorals-bundle", "version": 1,
     "created_by": <str>, "created_at": <epoch float>,
     "kind": <str>,
     "members": [{"name": str, "size": int, "sha256": str,
                  "is_dir": bool}, ...]}

GoldenSwing must not import Devon code (separate repo, separate
host process), so this module mirrors the contract with stdlib
only — the same member name, the same field names, the same JSON
encoding (``json.dumps(..., indent=2, ensure_ascii=False)``) — so
a bundle written here opens and verifies natively in Devon's
reader (``open_bundle`` / ``verify_bundle``), and Devon's reader
treats a family's own ``manifest.json`` as a ride-along, never as
the contract.

Verify semantics on the Devon side, which the writer must satisfy:
every recorded member is checked for presence, size and SHA-256,
and any archive member the manifest does not record (other than
the bundle manifest itself) is itself a problem — so the member
list must cover EVERY other member of the archive, generated
members (RESULTS.md, the family manifest.json) included.
"""
from __future__ import annotations

import hashlib
import json
import math
import numbers
import re
import time
from pathlib import Path

#: Contract constants — mirrored from Devon's BUNDLE_FORMAT /
#: BUNDLE_FORMAT_VERSION / BUNDLE_MANIFEST_NAME (archives.py).
BUNDLE_FORMAT = "nomorals-bundle"
BUNDLE_FORMAT_VERSION = 1
BUNDLE_MANIFEST_NAME = "bundle.manifest.json"


_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _validate_member_name(name, is_dir: bool = False) -> str:
    """A confined archive member name or a clean refusal: no
    traversal, absolute paths, backslashes, empty/dot components,
    controls/surrogates, or the reserved contract manifest name."""
    if not isinstance(name, str) or not name:
        raise TypeError("bundle member name is not a non-empty string")
    if any(not ch.isprintable() for ch in name) or "\\" in name:
        raise ValueError(f"bundle member name {name!r} is not clean")
    if name == BUNDLE_MANIFEST_NAME:
        raise ValueError(
            f"bundle member name {name!r} is reserved for the "
            "contract manifest")
    body = name.removesuffix("/")
    if name.endswith("/") and not is_dir:
        raise ValueError(
            f"bundle member name {name!r} ends in / but is not a dir")
    if not body or body.startswith("/") or ":" in body.split("/")[0]:
        raise ValueError(f"bundle member name {name!r} is not relative")
    parts = body.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(
            f"bundle member name {name!r} has a traversal/empty "
            "component")
    return name


def _validate_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TypeError(f"bundle {field} is not a non-empty string")
    if any(not ch.isprintable() for ch in value):
        raise ValueError(f"bundle {field} is not clean text")
    return value


def sha256_bytes(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("sha256_bytes data is not bytes")
    return hashlib.sha256(bytes(data)).hexdigest()


def sha256_file(path: str | Path) -> str:
    """Streaming SHA-256 of a file — the contract's one hash."""
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise TypeError("sha256_file path is not a usable path")
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def member_entry(name: str, *, size: int, sha256: str,
                 is_dir: bool = False) -> dict:
    """One manifest member dict, in the contract's field shape.

    Exact types only: size a non-negative int (bool/float/str
    refused), is_dir a real bool, sha256 a 64-hex digest, name a
    confined relative member name (see _validate_member_name)."""
    if not isinstance(is_dir, bool):
        raise TypeError("bundle member is_dir is not a bool")
    name = _validate_member_name(name, is_dir)
    if isinstance(size, bool) or not isinstance(size, numbers.Integral):
        raise TypeError("bundle member size is not an exact integer")
    size = int(size)
    if size < 0:
        raise ValueError("bundle member size is negative")
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
        raise ValueError("bundle member sha256 is not a 64-hex digest")
    return {"name": name, "size": size,
            "sha256": sha256.lower(), "is_dir": is_dir}


def bytes_member(name: str, data: bytes) -> dict:
    """Member entry for bytes about to be written to the archive."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("bytes_member data is not bytes")
    data = bytes(data)
    return member_entry(name, size=len(data), sha256=sha256_bytes(data))


def file_member(name: str, path: str | Path) -> dict:
    """Member entry for a file about to be written to the archive."""
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise TypeError("file_member path is not a usable path")
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"file_member path {p} is not a regular file")
    return member_entry(name, size=p.stat().st_size,
                        sha256=sha256_file(p))


def bundle_manifest(members, *, created_by: str, kind: str = "",
                    created_at: float | None = None) -> dict:
    """Build the standard bundle manifest dict.

    ``members`` is an iterable of dicts with ``name`` / ``size`` /
    ``sha256`` (``is_dir`` optional) — the same input shape Devon's
    ``bundle_manifest`` accepts, producing the same output shape.
    Junk shapes, duplicate names and the reserved manifest name
    are refused cleanly; ``created_at`` must be finite."""
    created_by = _validate_text(created_by, "created_by")
    if not isinstance(kind, str) or any(
            not ch.isprintable() for ch in kind):
        raise TypeError("bundle kind is not clean text")
    if created_at is None:
        created = time.time()
    else:
        if isinstance(created_at, bool) or not isinstance(
                created_at, numbers.Real):
            raise TypeError("bundle created_at is not a number")
        try:
            created = float(created_at)
        except OverflowError:
            raise ValueError(
                "bundle created_at is not finite") from None
        if not math.isfinite(created):
            raise ValueError("bundle created_at is not finite")
    if members is None or isinstance(members, (str, bytes, dict)):
        raise TypeError("bundle members is not an iterable of dicts")
    try:
        member_list = list(members)
    except TypeError:
        raise TypeError(
            "bundle members is not an iterable of dicts") from None
    entries = []
    seen: set[str] = set()
    for member in member_list:
        if not isinstance(member, dict):
            raise TypeError("bundle member is not a dict")
        if not {"name", "size", "sha256"} <= set(member):
            raise ValueError(
                "bundle member lacks name/size/sha256")
        entry = member_entry(
            member["name"], size=member["size"],
            sha256=member["sha256"],
            is_dir=member.get("is_dir", False))
        key = entry["name"].rstrip("/").lower()
        if key in seen:
            raise ValueError(
                f"duplicate bundle member {entry['name']!r}")
        seen.add(key)
        entries.append(entry)
    return {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_FORMAT_VERSION,
        "created_by": created_by,
        "created_at": created,
        "kind": kind,
        "members": entries,
    }


def bundle_manifest_bytes(members, *, created_by: str, kind: str = "",
                          created_at: float | None = None) -> bytes:
    """The manifest as archive-ready bytes (Devon's encoding:
    ``json.dumps(indent=2, ensure_ascii=False)`` as UTF-8)."""
    manifest = bundle_manifest(members, created_by=created_by,
                               kind=kind, created_at=created_at)
    return json.dumps(manifest, indent=2, ensure_ascii=False,
                      allow_nan=False).encode("utf-8")
