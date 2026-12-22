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

import glob
import itertools
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from ._mpl import dissent12 as _dissent12
from ._mpl import scrub_claim_secret_text as _scrub10
from .safe_json import is_secret_key, redact_secret_text

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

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
    return redact_secret_text(text) != text \
        or _scrub10(spaced) != spaced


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



def stamp_png_text(png: bytes, fields: dict) -> bytes:
    """Insert tEXt chunks right after IHDR (provenance record).

    Pure-python chunk surgery — works on any PNG (browser
    screenshots and matplotlib output alike). A non-PNG input, a
    corrupt IHDR (length/CRC), or a junk fields dict is returned
    untouched. Only exact str/int/float fields ride along (a
    subclass can lie through iteration/repr), keys/values are
    control-stripped and sliced BEFORE cleaning so a huge value
    costs O(cap), and a NUL in a key can never forge the
    key/value split."""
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
                or _dissent12(value)):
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
        text = _scrub10(redact_secret_text(text))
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
                        or _text_chunk_secret(ctype, data)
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


def read_png_text(png: bytes) -> dict:
    """The CRC-valid tEXt chunks of a PNG, as a dict.

    A chunk with a bad CRC or a length running past the file is
    not provenance — it is skipped/rejected, never read back as
    a stamp the chart supposedly carries. Oversize tEXt chunks
    are never copied out of the file, and only printable-ASCII
    keys with control-free values are provenance."""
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
                        _val = _scrub10(redact_secret_text(
                            value.decode("latin-1")))
                        if not _dissent12(
                                {key.decode("latin-1"): None}):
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
