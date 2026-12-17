"""Snapshots + manifest + recovery.

Snapshot integrity: per-page hashes plus a Merkle tree, not aggregates
alone.  ``leaf_i = H(page_index || page_bytes)`` (NO watermark in the
leaf — a watermark there would invalidate unchanged leaves on every
snapshot).  Parents are ``H(left || right)``.  The root is bound as
``snapshot_root = H(merkle_root || watermark || chain_N)``.

Manifest: temp + fsync + atomic rename + directory fsync.  The live
manifest is NEVER truncated or overwritten in place.  Retain ``N``
and ``N_prev`` until N's successor is fully verified.  Hot pruning
only after: verified cold archival + atomic manifest flip + a
grace/restart cycle + reader drainage.

Recovery phases: REPLAY -> RECONCILING -> LIVE.  Replay runs with
effects suppressed.  Orphan ``*.tmp`` / ``*.part`` / ``*.shadow``
files are ignored/cleaned on startup; only a torn final frame may be
truncated.
"""
from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import threading
from pathlib import Path

from ..state_io import (
    MAX_STATE_BYTES,
    atomic_write_json,
    canonical_lock_key,
    loads_state_json,
    read_state_bytes,
    read_state_text,
    replace_with_retry,
    safe_tmp_prefix,
    validate_state_dir,
    validate_state_path,
)
from ..state_io import fsync_dir as _fsync_dir

PAGE_SIZE = 4096


def page_hash(index: int, page_bytes: bytes) -> bytes:
    """leaf_i = H(page_index || page_bytes).  No watermark in the leaf."""
    if isinstance(index, bool) or not isinstance(index, int) \
            or not 0 <= index < 2 ** 64:
        raise ValueError(f"page index must be an int in [0, 2**64): "
                         f"{index!r}")
    if not isinstance(page_bytes, (bytes, bytearray, memoryview)):
        raise TypeError("page_bytes must be bytes")
    return hashlib.sha256(
        index.to_bytes(8, "big") + bytes(page_bytes)).digest()


def merkle_root(leaves: list[bytes]) -> bytes:
    """Merkle root over page hashes.  Empty tree -> 32 zero bytes."""
    if not isinstance(leaves, (list, tuple)) or any(
            not isinstance(leaf, (bytes, bytearray))
            or len(leaf) != 32 for leaf in leaves):
        raise ValueError("merkle leaves must be 32-byte hashes")
    if not leaves:
        return b"\x00" * 32
    level = [bytes(leaf) for leaf in leaves]
    while len(level) > 1:
        nxt: list[bytes] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(hashlib.sha256(left + right).digest())
        level = nxt
    return level[0]


def snapshot_root(merkle: bytes, watermark: int, chain_n: bytes) -> bytes:
    """snapshot_root = H(merkle_root || watermark || chain_N)."""
    watermark = _valid_watermark(watermark)
    if not isinstance(merkle, (bytes, bytearray)) \
            or len(merkle) != 32 \
            or not isinstance(chain_n, (bytes, bytearray)) \
            or len(chain_n) != 32:
        raise ValueError("merkle root and chain_n must be 32 bytes")
    return hashlib.sha256(
        bytes(merkle) + watermark.to_bytes(8, "big")
        + bytes(chain_n)).digest()


def atomic_write(path: str | Path, data: bytes) -> None:
    """temp + fsync + atomic rename + directory fsync.

    Windows-shaped: the directory fsync is best-effort (os.open
    on a directory raises PermissionError there — the old
    unguarded version raised AFTER the replace landed, so the
    caller read a successful snapshot write as a failure), the
    tmp name is unique (a fixed name collides between writers
    and a held-open tmp refuses truncation on Windows), and
    the replace retries a transiently-open destination.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"snapshot data must be bytes, got {type(data).__name__}")
    if len(data) > MAX_STATE_BYTES:
        raise ValueError(
            f"snapshot data oversized (> {MAX_STATE_BYTES} bytes)")
    path = validate_state_path(path, what="snapshot path")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=safe_tmp_prefix(path.name),
                               suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _valid_watermark(watermark) -> int:
    if isinstance(watermark, bool) \
            or not isinstance(watermark, int) \
            or not 0 <= watermark < 2 ** 63:
        # float 1.9 truncated to snapshot-1 and overwrote it;
        # a negative/huge watermark named a nonsense file
        # (win5c).
        raise ValueError(
            f"watermark must be an exact int in [0, 2**63), "
            f"got {watermark!r}")
    return watermark


def build_snapshot(pages: list[bytes], watermark: int,
                   chain_n: bytes) -> dict:
    """Build a snapshot dict from 4 KiB pages (padded by the caller)."""
    watermark = _valid_watermark(watermark)
    if not isinstance(chain_n, (bytes, bytearray)) \
            or len(chain_n) != 32:
        raise ValueError("chain_n must be exactly 32 bytes")
    if not isinstance(pages, (list, tuple)) or any(
            not isinstance(pg, (bytes, bytearray)) for pg in pages):
        raise TypeError("pages must be a list of bytes")
    if len(pages) > 1_000_000 or any(
            len(pg) != PAGE_SIZE for pg in pages):
        # page_size in the meta lied (win7c): short/huge pages
        # built and verified as if they were 4 KiB pages.
        raise ValueError(
            f"pages must be at most 1000000 pages of {PAGE_SIZE} bytes")
    pages = [bytes(pg) for pg in pages]
    leaves = [page_hash(i, p) for i, p in enumerate(pages)]
    merkle = merkle_root(leaves)
    root = snapshot_root(merkle, watermark, chain_n)
    return {
        "watermark": int(watermark),
        "chain_n": bytes(chain_n).hex(),
        "page_hashes": [h.hex() for h in leaves],
        "merkle_root": merkle.hex(),
        "snapshot_root": root.hex(),
        "page_count": len(pages),
        "page_size": PAGE_SIZE,
    }


def verify_snapshot(meta: dict, pages: list[bytes]) -> bool:
    """Verify page hashes, Merkle root and snapshot-root binding.

    Total on junk (win5c): a torn/forged meta raised KeyError /
    ValueError / IndexError instead of reading as unverified —
    callers branching on the bool never got one."""
    try:
        if not isinstance(meta, dict) \
                or not isinstance(pages, (list, tuple)):
            return False
        watermark = _valid_watermark(meta.get("watermark"))
        if meta.get("page_count") != len(pages) \
                or isinstance(meta.get("page_count"), bool):
            return False
        hashes = meta.get("page_hashes")
        if not isinstance(hashes, list) \
                or len(hashes) != len(pages):
            return False
        leaves: list[bytes] = []
        for i, page in enumerate(pages):
            if not isinstance(page, (bytes, bytearray)) \
                    or len(page) != PAGE_SIZE:
                return False
            h = page_hash(i, bytes(page))
            if h.hex() != hashes[i]:
                return False
            leaves.append(h)
        merkle = merkle_root(leaves)
        if merkle.hex() != meta.get("merkle_root"):
            return False
        chain_n = bytes.fromhex(meta["chain_n"])
        if len(chain_n) != 32:
            return False
        root = snapshot_root(merkle, watermark, chain_n)
        return root.hex() == meta.get("snapshot_root")
    except Exception:  # noqa: BLE001 - unverified, never a crash
        return False


#: One manifest lock per store directory, process-wide
#: (conc4a): the manifest is a read-modify-write, and two
#: SnapshotStore instances (or threads) on one directory each
#: read the same manifest and the later flip silently dropped
#: the other's snapshot from retention.  cleanup_orphans takes
#: the same lock so it cannot delete a writer's in-flight tmp.
_STORE_LOCKS: dict[str, threading.RLock] = {}
_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(directory: Path) -> threading.RLock:
    key = canonical_lock_key(directory)
    with _STORE_LOCKS_GUARD:
        return _STORE_LOCKS.setdefault(key, threading.RLock())


class SnapshotStore:
    """Retains N and N_prev; prunes hot copies only after the safe order."""

    def __init__(self, directory: str | Path):
        # ""/"."/"/" named cwd/root: cleanup_orphans then
        # deleted every *.tmp there (win6c).
        self.dir = validate_state_dir(
            directory, what="snapshot store dir")
        if self.dir.is_symlink():
            raise ValueError(
                f"snapshot store dir is a symlink: {self.dir}")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.dir / "manifest.json"
        self._lock = _store_lock(self.dir)

    def _assert_not_swapped(self) -> None:
        """Dir swapped for a symlink/non-dir after construction
        (win7c): cleanup_orphans deleted *.tmp in the victim
        directory and writes landed there.  Construction
        refused a symlinked dir; every op must re-check."""
        if self.dir.is_symlink() or (
                os.path.lexists(self.dir) and not self.dir.is_dir()):
            raise OSError(
                f"snapshot store dir swapped for a symlink/non-dir: "
                f"{self.dir}")

    # ---------------------------------------------------------- manifest
    @staticmethod
    def _validate_manifest(manifest) -> dict:
        if not isinstance(manifest, dict) \
                or not isinstance(
                    manifest.get("snapshots", []), list) \
                or not isinstance(
                    manifest.get("cold_ranges", []), list):
            raise ValueError(  # noqa: TRY004 - corrupt file
                "snapshot manifest corrupt: not a manifest "
                "object with list snapshots/cold_ranges")
        if len(manifest.get("snapshots", [])) > 10000 \
                or len(manifest.get("cold_ranges", [])) > 10000:
            raise ValueError(
                "snapshot manifest corrupt: absurd entry count")
        if any(not isinstance(entry, dict)
               for entry in manifest.get("cold_ranges", [])):
            raise ValueError(
                "snapshot manifest corrupt: bad cold_range entry")
        seen_watermarks = set()
        seen_paths = set()
        for snap in manifest.get("snapshots", []):
            if not isinstance(snap, dict) \
                    or not isinstance(snap.get("path"), str):
                raise ValueError(  # noqa: TRY004 - corrupt file
                    "snapshot manifest corrupt: bad snapshot entry")
            try:
                _valid_watermark(snap.get("watermark"))
                validate_state_path(snap["path"],
                                    what="snapshot path")
            except ValueError as exc:
                raise ValueError(
                    "snapshot manifest corrupt: bad "
                    "watermark/path") from exc
            for field in ("snapshot_root", "chain_n"):
                value = snap.get(field)
                if value is not None and (
                        not isinstance(value, str)
                        or len(value) != 64
                        or any(c not in "0123456789abcdefABCDEF"
                               for c in value)):
                    raise ValueError(
                        "snapshot manifest corrupt: bad "
                        f"{field} in snapshot entry")
            # Duplicate watermark/path entries (win6c): load
            # took the first, retention kept both, and which
            # snapshot a watermark meant was spelling order.
            # Respelled relative paths (win7c: "./x" vs "x",
            # NFC vs NFD) bypassed the casefold-only check;
            # canonicalize every spelling the same way.
            try:
                folded = canonical_lock_key(snap["path"])
            except OSError as exc:
                raise ValueError(
                    "snapshot manifest corrupt: bad snapshot "
                    "path") from exc
            if snap["watermark"] in seen_watermarks \
                    or folded in seen_paths:
                raise ValueError(
                    "snapshot manifest corrupt: duplicate "
                    "snapshot entry")
            seen_watermarks.add(snap["watermark"])
            seen_paths.add(folded)
        manifest.setdefault("snapshots", [])
        manifest.setdefault("cold_ranges", [])
        return manifest

    def read_manifest(self) -> dict:
        self._assert_not_swapped()
        with self._lock:
            if not os.path.lexists(self.manifest_path):
                return {"snapshots": [], "cold_ranges": []}
            try:
                manifest = loads_state_json(
                    read_state_text(self.manifest_path))
            except Exception as exc:
                raise ValueError(
                    f"snapshot manifest corrupt: {exc}") from exc
            return self._validate_manifest(manifest)

    def write_manifest(self, manifest: dict) -> None:
        if not isinstance(manifest, dict):
            raise TypeError("manifest must be a dict")
        # Shape-validate BEFORE persisting (win6c): a junk
        # manifest written whole read back as corruption and
        # retention history was gone either way.
        manifest = self._validate_manifest(dict(manifest))
        self._assert_not_swapped()
        with self._lock:
            # Strict JSON seam (win5c): bare json.dumps wrote
            # NaN tokens strict readers reject.
            atomic_write_json(self.manifest_path, manifest,
                              sort_keys=True)

    # ---------------------------------------------------------- snapshots
    def write_snapshot(self, watermark: int, chain_n: bytes,
                       pages: list[bytes]) -> dict:
        """Write + verify a snapshot, then flip the manifest atomically.

        Retains the previous snapshot as N_prev.  Returns the manifest.
        The whole read-modify-write of the manifest is one
        critical section (conc4a).
        """
        with self._lock:
            watermark = _valid_watermark(watermark)
            meta = build_snapshot(pages, watermark, chain_n)
            if not verify_snapshot(meta, pages):
                raise ValueError("snapshot self-verification failed")
            # Read the manifest BEFORE overwriting the snapshot
            # file (win6c): a corrupt manifest raised after the
            # retained snapshot was already replaced, destroying
            # the very copy retention existed to keep.
            manifest = self.read_manifest()
            snap_path = self.dir / f"snapshot-{watermark}.json"
            # Torn flip (win7c): overwriting the retained
            # snapshot file, then failing the manifest flip,
            # left the old manifest pointing at new meta —
            # the retained copy destroyed by a failed write.
            # Keep the old bytes and restore them on failure.
            backup = None
            if os.path.lexists(snap_path) \
                    and stat.S_ISREG(snap_path.lstat().st_mode):
                backup = read_state_bytes(snap_path)
            atomic_write_json(snap_path, meta, sort_keys=True)
            snaps = [s for s in manifest.get("snapshots", [])
                     if s["watermark"] != watermark]
            snaps.append({"watermark": watermark,
                          "path": str(snap_path),
                          "snapshot_root": meta["snapshot_root"],
                          "chain_n": meta["chain_n"]})
            # Retain at most N and N_prev, newest first.
            snaps.sort(key=lambda s: s["watermark"], reverse=True)
            manifest["snapshots"] = snaps[:2]
            try:
                self.write_manifest(manifest)
            except BaseException:
                try:
                    if backup is None:
                        snap_path.unlink(missing_ok=True)
                    else:
                        atomic_write(snap_path, backup)
                except OSError:
                    pass
                raise
            return manifest

    def load_snapshot(self, watermark: int) -> dict | None:
        watermark = _valid_watermark(watermark)
        manifest = self.read_manifest()
        for snap in manifest.get("snapshots", []):
            if snap["watermark"] == watermark:
                # Containment (win5c): a manifest pointing
                # outside the store (or at a FIFO) was followed
                # blindly, and the loaded meta was trusted
                # without checking it against the manifest root.
                path = Path(snap["path"])
                try:
                    resolved = path.resolve()
                    inside = resolved.parent == self.dir.resolve()
                except OSError:
                    inside = False
                if not inside:
                    raise ValueError(
                        "snapshot manifest corrupt: snapshot "
                        "path escapes the store directory")
                try:
                    meta = loads_state_json(
                        read_state_text(resolved))
                except Exception as exc:
                    # FIFO/dangling/dir meta raised bare OSError
                    # past ValueError handlers (win7c).
                    raise ValueError(
                        f"snapshot corrupt: meta unreadable "
                        f"({exc})") from exc
                if not isinstance(meta, dict) \
                        or meta.get("watermark") != watermark \
                        or meta.get("snapshot_root") != snap.get(
                            "snapshot_root") \
                        or meta.get("chain_n") != snap.get("chain_n"):
                    raise ValueError(
                        "snapshot corrupt: meta disagrees with "
                        "the manifest")
                return meta
        return None

    # ---------------------------------------------------------- pruning / orphans
    def prune_hot_copy(self, watermark: int, *, cold_verified: bool,
                        grace_passed: bool, readers_drained: bool) -> bool:
        """Prune a hot copy ONLY after the full safe order.

        Requires verified cold archival + manifest flip (implied by
        the manifest already pointing at cold) + grace/restart cycle
        + reader drainage.  Returns False (refused) if any gate fails.
        """
        try:
            _valid_watermark(watermark)
        except ValueError:
            return False
        # Exact True only: "false"/1 truthy strings passed every
        # gate and fabricated the safe order (win6c).
        if not (cold_verified is True and grace_passed is True
                and readers_drained is True):
            return False
        return True  # caller deletes the hot copy; this gate is the guard

    def cleanup_orphans(self) -> list[str]:
        """Delete unreferenced *.tmp/*.part/*.shadow files.  Never
        deletes a file referenced by the manifest, and never an
        in-flight writer's tmp (same lock as write_snapshot)."""
        with self._lock:
            manifest = self.read_manifest()
            referenced = set()
            for s in manifest.get("snapshots", []):
                try:
                    referenced.add(canonical_lock_key(s.get("path")))
                except (OSError, TypeError, ValueError):
                    pass
            referenced.add(canonical_lock_key(self.manifest_path))
            removed: list[str] = []
            # Case-insensitive suffix (win7c): an orphan
            # "stale.TMP" survived cleanup on POSIX while the
            # same name is an orphan temp on Windows.
            for path in self.dir.iterdir():
                if path.name.casefold().endswith(
                        (".tmp", ".part", ".shadow")):
                    try:
                        # Skip dirs/FIFOs/devices (win5c): a
                        # directory named x.tmp crashed cleanup
                        # mid-sweep with IsADirectoryError.
                        mode = path.lstat().st_mode
                        if not (stat.S_ISREG(mode)
                                or stat.S_ISLNK(mode)):
                            continue
                        # Case-respelled reference (win6c): on a
                        # case-insensitive filesystem Keep.tmp IS
                        # the referenced keep.tmp.
                        if canonical_lock_key(path) in referenced:
                            continue
                        path.unlink(missing_ok=True)
                    except OSError:
                        continue
                    removed.append(path.name)
            return removed
