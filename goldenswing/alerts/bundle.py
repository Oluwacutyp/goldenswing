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
import os
import re
import time
import unicodedata
from pathlib import Path, PosixPath, WindowsPath

from .model import (
    exact_dict,
    exact_int,
    exact_sequence,
    exact_str,
    finite_number,
    redact_alert_secrets,
    snapshot_bytes,
)

#: Contract constants — mirrored from Devon's BUNDLE_FORMAT /
#: BUNDLE_FORMAT_VERSION / BUNDLE_MANIFEST_NAME (archives.py).
BUNDLE_FORMAT = "nomorals-bundle"
BUNDLE_FORMAT_VERSION = 1
BUNDLE_MANIFEST_NAME = "bundle.manifest.json"


_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_MAX_MEMBERS = 10_000
_MAX_NAME_LEN = 1024
_MAX_COMPONENT_LEN = 255
_MAX_TEXT_LEN = 128
_MAX_CREATED_AT = 4102444800.0          # 2100-01-01 UTC
_WINDOWS_RESERVED = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)})


_NAME_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0442": "t", "\u043a": "k", "\u03b1": "a",
    "\u03bf": "o", "1": "l", "0": "o"})


def _validate_member_name(name, is_dir: bool = False,
                          _redact=redact_alert_secrets) -> str:
    """A confined archive member name or a clean refusal: no
    traversal, absolute paths, backslashes, empty/dot components,
    controls/surrogates, or the reserved contract manifest name."""
    # Stored name wins (tg6a): a str subclass whose split/
    # removesuffix claim "clean.txt" over a stored traversal
    # once rode into the manifest (and the archive) stored.
    name = exact_str(name)
    if not name:
        raise TypeError("bundle member name is not a non-empty string")
    if len(name) > _MAX_NAME_LEN:
        raise ValueError("bundle member name is too long")
    if any(not ch.isprintable() for ch in name) or "\\" in name:
        raise ValueError(f"bundle member name {name!r} is not clean")
    # Variation selectors / format invisibles are printable
    # to Python but invisible in a listing (tg8c:
    # "file.txt\ufe0f" is a second, hidden identity).
    if any(unicodedata.category(ch) == "Cf"
           or "\ufe00" <= ch <= "\ufe0f"
           or "\U000e0100" <= ch <= "\U000e01ef"
           or "\u180b" <= ch <= "\u180d"
           or "\ufff0" <= ch <= "\ufff8" for ch in name):
        raise ValueError(f"bundle member name {name!r} is not clean")
    # NFC-canonical only: a decomposed twin is a duplicate on
    # NFC filesystems, never a second member.
    if unicodedata.normalize("NFC", name) != name:
        raise ValueError(
            f"bundle member name {name!r} is not NFC-normalised")
    # A secret-shaped member name is disclosure in every
    # listing (tg10c: "token-<secret>.txt" rode the
    # manifest): label+value dress across -/_ separators.
    _spaced = name.replace("-", " ").replace("_", " ")
    if _redact(_spaced) != _spaced or \
            _redact(name) != name:
        raise ValueError(
            f"bundle member name {name!r} carries a credential")
    body = name.removesuffix("/")
    # Reserved under every respelling (tg7c): case/NFKC/dir
    # forms of the contract manifest collide with it on
    # case-insensitive filesystems at extraction.
    if unicodedata.normalize("NFKC", body).casefold() \
            .translate(_NAME_CONFUSABLES) == \
            BUNDLE_MANIFEST_NAME:
        raise ValueError(
            f"bundle member name {name!r} is reserved for the "
            "contract manifest")
    if name.endswith("/") and not is_dir:
        raise ValueError(
            f"bundle member name {name!r} ends in / but is not a dir")
    if not body or body.startswith("/"):
        raise ValueError(f"bundle member name {name!r} is not relative")
    parts = body.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise ValueError(
                f"bundle member name {name!r} has a traversal/empty "
                "component")
        if len(part) > _MAX_COMPONENT_LEN or \
                len(part.encode("utf-8")) > _MAX_COMPONENT_LEN:
            # Byte length too (tg7c): 200 two-byte chars pass a
            # char cap and bust the 255-byte filesystem limit.
            raise ValueError(
                f"bundle member name {name!r} component too long")
        # Windows: ADS colon anywhere, trailing dot/space (the
        # filesystem strips them into a different name), and
        # reserved device names with or without an extension.
        if ":" in part or part != part.rstrip(". "):
            raise ValueError(
                f"bundle member name {name!r} is not Windows-clean")
        # "con .txt" / superscript "com\u00b9.txt" are the
        # reserved device under respelling (tg8c).
        _stem = unicodedata.normalize(
            "NFKC", part.split(".")[0]).strip(" .").casefold()
        if _stem in _WINDOWS_RESERVED:
            raise ValueError(
                f"bundle member name {name!r} is a Windows "
                "reserved name")
    return name


_SECRET_TEXT_RE = re.compile(
    r"(?i)\b(?:access[\s_-]?token|api[\s_-]?key|"
    r"secret[\s_-]?key|private[\s_-]?key|token|secret|"
    r"password|passwd|auth|credential|passcode|iban|cvv|"
    r"otp|seed[\s_-]?phrase|recovery[\s_-]?phrase|"
    r"account[\s_-]?number|card[\s_-]?number)"
    r"\s*(?:[:=]|\bis\b|\s)\s*\S+"
    r"|\bBearer\s+\S+"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)"
    r"[A-Za-z0-9_-]{8,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b|BEGIN [A-Z ]*PRIVATE KEY"
    r"|(?:^|\s)(?:/(?:home|Users|root|tmp|etc|var|usr|opt)/"
    r"|~/|[A-Za-z]:[\\/]|\\\\[^\\\s]+\\|file://)")


def _validate_text(value, field: str,
                   _redact=redact_alert_secrets,
                   _regex=_SECRET_TEXT_RE) -> str:
    value = exact_str(value)
    if value is None or not value.strip():
        raise TypeError(f"bundle {field} is not a non-empty string")
    if len(value) > _MAX_TEXT_LEN:
        raise ValueError(f"bundle {field} exceeds {_MAX_TEXT_LEN} chars")
    if any(not ch.isprintable() for ch in value):
        raise ValueError(f"bundle {field} is not clean text")
    # Manifest metadata crosses hosts (tg8c): a credential
    # or filesystem path in created_by/kind is disclosure
    # packed into every bundle, never a family label.
    if _regex.search(value) or \
            _redact(value) != value:
        # tg10c dress: provider prefixes, encoded/space
        # separators, session/chat/cookie/authorization and
        # small-caps labels all rode created_by verbatim.
        raise ValueError(
            f"bundle {field} carries a path/credential")
    return value


def _exact_path(value) -> Path | None:
    """Exact Path / exact str path, else None (tg6a): a Path
    subclass whose is_symlink/__str__ lie once hashed a symlink
    target outside the bundle while claiming a clean file."""
    if type(value) in (Path, PosixPath, WindowsPath):
        return value if str(value).strip() else None
    text = exact_str(value)
    if text is not None and text.strip():
        return Path(text)
    return None


def sha256_bytes(data: bytes) -> str:
    data = snapshot_bytes(data)
    if data is None:
        raise TypeError("sha256_bytes data is not bytes")
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    """Streaming SHA-256 of a file — the contract's one hash."""
    path = _exact_path(path)
    if path is None:
        raise TypeError("sha256_file path is not a usable path")
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def member_entry(name: str, *, size: int, sha256: str,
                 is_dir: bool = False,
                 _validate=_validate_member_name) -> dict:
    """One manifest member dict, in the contract's field shape.

    Exact types only: size a non-negative int (bool/float/str
    refused), is_dir a real bool, sha256 a 64-hex digest, name a
    confined relative member name (see _validate_member_name)."""
    if not isinstance(is_dir, bool):
        raise TypeError("bundle member is_dir is not a bool")
    name = _validate(name, is_dir)
    size = exact_int(size)
    if size is None:
        raise TypeError("bundle member size is not an exact integer")
    if size < 0 or size > 10 ** 18:
        raise ValueError("bundle member size is out of bounds")
    sha256 = exact_str(sha256)
    if sha256 is None or not _SHA256_RE.match(sha256):
        raise ValueError("bundle member sha256 is not a 64-hex digest")
    if is_dir and (size != 0 or sha256.lower() != _EMPTY_SHA256):
        raise ValueError(
            "bundle dir member must carry size 0 and the empty hash")
    return {"name": name, "size": size,
            "sha256": sha256.lower(), "is_dir": is_dir}


def bytes_member(name: str, data: bytes) -> dict:
    """Member entry for bytes about to be written to the archive."""
    data = snapshot_bytes(data)
    if data is None:
        raise TypeError("bytes_member data is not bytes")
    return member_entry(name, size=len(data), sha256=sha256_bytes(data))


def file_member(name: str, path: str | Path) -> dict:
    """Member entry for a file about to be written to the archive."""
    p = _exact_path(path)
    if p is None:
        raise TypeError("file_member path is not a usable path")
    if p.is_symlink() or not p.is_file():
        raise ValueError(f"file_member path {p} is not a regular file")
    # Size and hash from ONE read: stat-then-hash recorded a size
    # the hashed bytes never had when the file changed between.
    # O_NOFOLLOW pins the checked file (tg10c TOCTOU: a
    # symlink swapped in after the check hashed its target).
    digest = hashlib.sha256()
    size = 0
    _flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        _fd = os.open(p, _flags)
    except OSError as exc:
        raise ValueError(
            f"file_member path {p} is not a regular file") from exc
    with os.fdopen(_fd, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return member_entry(name, size=size, sha256=digest.hexdigest())


def bundle_manifest(members, *, created_by: str, kind: str = "",
                    created_at: float | None = None,
                    _validate=_validate_text,
                    _entry=member_entry,
                    _redact=redact_alert_secrets,
                    _regex=_SECRET_TEXT_RE) -> dict:
    """Build the standard bundle manifest dict.

    ``members`` is an iterable of dicts with ``name`` / ``size`` /
    ``sha256`` (``is_dir`` optional) — the same input shape Devon's
    ``bundle_manifest`` accepts, producing the same output shape.
    Junk shapes, duplicate names and the reserved manifest name
    are refused cleanly; ``created_at`` must be finite."""
    created_by = _validate(created_by, "created_by")
    kind = exact_str(kind)
    if kind is None or len(kind) > _MAX_TEXT_LEN or any(
            not ch.isprintable() for ch in kind) \
            or _regex.search(kind) \
            or _redact(kind) != kind:
        raise TypeError("bundle kind is not clean text")
    if created_at is None:
        created = time.time()
    else:
        created = finite_number(created_at)
        if created is None:
            raise TypeError("bundle created_at is not a number")
        if not math.isfinite(created) or not (
                0.0 <= created <= _MAX_CREATED_AT):
            raise ValueError("bundle created_at is out of bounds")
    if members is None or isinstance(members, (str, bytes, dict)):
        raise TypeError("bundle members is not an iterable of dicts")
    member_list = exact_sequence(members)
    if member_list is None:
        try:
            member_list = []
            for member in members:
                # Snapshot AS YIELDED (tg8c): a generator
                # mutating an already-yielded member before
                # the validation phase rewrote the manifest.
                member_list.append(
                    exact_dict(member)
                    if isinstance(member, dict) else member)
                if len(member_list) > _MAX_MEMBERS:
                    break
        except Exception:  # noqa: BLE001 — torn members
            raise TypeError(
                "bundle members is not an iterable of dicts") from None
    if len(member_list) > _MAX_MEMBERS:
        raise ValueError(f"bundle members exceed {_MAX_MEMBERS}")
    entries = []
    seen: set[str] = set()
    long_names: set[str] = set()
    file_paths: set[str] = set()
    prefixes: set[str] = set()
    for member in member_list:
        # Stored items win (tg6a): a dict subclass whose
        # __getitem__ claims a clean member over a stored
        # traversal; duplicate exact keys refuse outright.
        member = exact_dict(member)
        if member is None:
            raise TypeError("bundle member is not a clean dict")
        if not {"name", "size", "sha256"} <= set(member):
            raise ValueError(
                "bundle member lacks name/size/sha256")
        if set(member) - {"name", "size", "sha256", "is_dir"}:
            raise ValueError(
                "bundle member carries unknown fields")
        entry = _entry(
            member["name"], size=member["size"],
            sha256=member["sha256"],
            is_dir=member.get("is_dir", False))
        key = unicodedata.normalize(
            "NFKC", entry["name"].rstrip("/")).casefold()
        if key in seen:
            raise ValueError(
                f"duplicate bundle member {entry['name']!r}")
        # Prefix conflict: a file cannot also be a directory on
        # the extracting filesystem ("a" beside "a/b.txt", in
        # either order, case/NFC-insensitively).
        ancestors = ["/".join(key.split("/")[:i])
                     for i in range(1, len(key.split("/")))]
        if any(a in file_paths for a in ancestors):
            raise ValueError(
                f"bundle member {entry['name']!r} sits under a file")
        if not entry["is_dir"] and key in prefixes:
            raise ValueError(
                f"bundle member {entry['name']!r} prefixes another "
                "member")
        # Windows 8.3 short-name alias (tg8c):
        # "longfilename.txt" beside "LONGFI~1.TXT" is one
        # file at extraction on a short-name filesystem.
        _alias_parts = []
        for _part in key.split("/"):
            _stem, _dot, _ext = _part.partition(".")
            _clean = "".join(
                ch for ch in _stem if ch.isalnum())
            _alias_parts.append(
                _clean[:6] + "~1"
                + (_dot + _ext[:3] if _dot else "")
                if len(_clean) > 6 else _part)
        _alias = "/".join(_alias_parts)
        if "~" in key and key in long_names:
            raise ValueError(
                f"duplicate bundle member {entry['name']!r}")
        if _alias != key and _alias in seen:
            raise ValueError(
                f"duplicate bundle member {entry['name']!r}")
        long_names.add(_alias)
        seen.add(key)
        prefixes.update(ancestors)
        if not entry["is_dir"]:
            file_paths.add(key)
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
