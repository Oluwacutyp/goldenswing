"""Deterministic core journal: append-only, chained, fenced, idempotent.

Frame wire format (binary, big-endian)::

    [magic 4s "GSJ1"][length 4I][seq 8Q][epoch 8Q][term 8Q]
    [token_version 4I][payload_len 4I][payload bytes]
    [crc32 4I][chain 32s]

``crc32`` is CRC-32 (binascii.crc32) over header + payload — the
accident layer.  ``chain`` is SHA-256(prev_chain || header || payload
|| crc32) — the tamper layer.  ``chain`` of seq 0 is 32 zero bytes.

Rules (all enforced here, nowhere else):
- ``seq == head + 1`` always; gaps rejected.
- Torn tail (partial final frame) is truncated to the last valid
  frame on open.  Middle corruption fails closed — never skipped.
- Group commit: :meth:`DeterministicJournal.append_batch` fsyncs
  once per batch (batch up to ``max_batch`` or caller flush).
- Fencing: every frame carries epoch/term/leader_id/token_version
  plus an HMAC fencing token.  The storage path validates them
  against the current fenced authority in the SAME journal
  transaction (same lock) that assigns the sequence.  Stale epoch,
  wrong leader, stale token version or bad HMAC is rejected BEFORE
  durability — no frame, no sequence allocation, no publication.
- Idempotency: dedup consults ONLY the committed journal.  Same
  key + same payload hash replays the committed result; same key +
  different payload hash is a 409 conflict.  Provisional / uncommitted
  records are audit-only and never a disposition.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import os
import stat
import struct
import threading
import unicodedata
import zlib

from ..finite import sanitize_finite
from ..state_io import fsync_dir, validate_state_path

MAGIC = b"GSJ1"
_HEADER = struct.Struct(">4sIQ Q Q I I")
# header fields: magic, length(total after header excl crc+chain?), seq, epoch, term, token_version, payload_len
# We encode length = payload_len for simplicity; total frame size is
# header + payload + 4 (crc) + 32 (chain).
_CRC_LEN = 4
_CHAIN_LEN = 32
_ZERO_CHAIN = b"\x00" * 32

# One append lock per journal path, process-wide: two journal
# instances on the same file (a stale handle beside the live
# one) must serialize, or each appends at its cached head and
# the chain forks into permanent corruption.
_path_locks: dict[str, threading.RLock] = {}
_inode_locks: dict[tuple[int, int], threading.RLock] = {}
_path_locks_guard = threading.Lock()


def _lock_for_path(path: str) -> threading.RLock:
    real = os.path.realpath(os.path.abspath(path))
    # Case/unicode respellings share one lock (win6c); the real
    # spelling still stats for the hardlink-inode alias below.
    key = unicodedata.normalize("NFC", real).casefold()
    # Hardlink aliases share an inode but not a realpath: two
    # spellings took different locks and concurrent appends
    # forked the chain (journal5a).  Alias by (dev, ino) once
    # the file exists; the path key covers pre-creation.
    try:
        st = os.stat(real)
        inode = (st.st_dev, st.st_ino)
    except OSError:
        inode = None
    with _path_locks_guard:
        if inode is not None and inode in _inode_locks:
            lock = _inode_locks[inode]
            _path_locks.setdefault(key, lock)
            return lock
        lock = _path_locks.setdefault(key, threading.RLock())
        if inode is not None:
            _inode_locks.setdefault(inode, lock)
        return lock


_U64_MAX = 2 ** 64 - 1
_U32_MAX = 2 ** 32 - 1


def _exact_int(value, name: str, maximum: int = _U64_MAX) -> int:
    """Fencing numbers are exact ints in wire range: 1.9
    truncating to 1 or True reading as epoch 1 is a stale
    writer passing the fence by coercion, and a negative or
    >u64 epoch passed the fence then died in struct.pack —
    after validation, as an untyped crash."""
    # Exact type: an int subclass with lying __le__/__ge__
    # passed the range check at 2**70 (journal5a).
    if type(value) is not int:
        raise TypeError(
            f"{name} must be an exact int, "
            f"got {type(value).__name__}")
    if not 0 <= value <= maximum:
        raise ValueError(
            f"{name} must be in [0, {maximum}], got {value}")
    return value


class JournalError(Exception):
    """Base journal failure."""


class FencingError(JournalError):
    """Stale epoch / leader / token — rejected before durability."""


class CorruptionError(JournalError):
    """Middle corruption — fail closed, never skip."""


class IdempotencyConflict(JournalError):
    """Same idempotency key, different payload hash (409)."""

    def __init__(self, key: str, committed_seq: int):
        super().__init__(f"idempotency_key_conflict: {key} at seq {committed_seq}")
        self.key = key
        self.committed_seq = committed_seq


def fencing_token(secret: bytes, epoch: int, term: int, leader_id: str,
                  token_version: int) -> str:
    """HMAC fencing token for one (epoch, term, leader, version)."""
    if type(secret) not in (bytes, bytearray) or not secret:
        raise TypeError("secret must be non-empty bytes")
    if type(leader_id) is not str or not leader_id:
        raise TypeError("leader_id must be a non-empty str")
    epoch = _exact_int(epoch, "epoch")
    term = _exact_int(term, "term")
    token_version = _exact_int(token_version, "token_version",
                               _U32_MAX)
    msg = f"{epoch}|{term}|{leader_id}|{token_version}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def _check_str_keys(value) -> None:
    """JSON object keys are exact strings, nesting is bounded.

    {1: "a"} and {"1": "a"} hashed identically and replayed as
    each other; a str-subclass key with lying __eq__/__hash__
    collapses distinct keys; unbounded nesting crashed with
    RecursionError instead of a typed refusal (journal5a)."""
    seen: set[int] = set()
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 64:
            raise TypeError("payload nesting too deep")
        if id(node) in seen:
            continue
        if isinstance(node, dict):
            seen.add(id(node))
            for key, sub in dict.items(node):
                if type(key) is not str:
                    raise TypeError(
                        "payload keys must be exact str, got "
                        f"{type(key).__name__}")
                stack.append((sub, depth + 1))
        elif isinstance(node, (list, tuple)):
            seen.add(id(node))
            stack.extend((sub, depth + 1) for sub in node)


def payload_hash(payload: dict) -> str:
    """Canonical payload hash — same payload, same hash."""
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dict")
    _check_str_keys(payload)
    blob = json.dumps(sanitize_finite(payload), sort_keys=True,
                      separators=(",", ":"),
                      allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _parse_payload(raw: bytes) -> dict:
    """A committed frame's payload, validated or CorruptionError.

    CRC+chain are unkeyed: a forged frame can carry both, so
    the payload shape is part of the chain's meaning.  The
    loader trusted a stored ``payload_hash`` that lied about
    ``data`` (a different payload then replayed under the
    key) and blessed non-JSON payloads outright (journal4a).
    Every frame this journal writes is
    ``{"data": dict, "payload_hash": hash(data)[, key]}``."""
    def reject_constant(token):
        raise ValueError(f"non-strict JSON constant {token!r}")

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def finite_float(token):
        # 1e999 overflows to inf WITHOUT parse_constant firing:
        # a forged frame carried inf data whose sanitized hash
        # (inf -> None) matched, and verified clean (journal5a).
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {token!r}")
        return value

    try:
        payload = json.loads(raw.decode("utf-8-sig"),
                             parse_constant=reject_constant,
                             parse_float=finite_float,
                             object_pairs_hook=no_duplicates)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise CorruptionError(f"frame payload is not JSON: {exc}") \
            from exc
    if not isinstance(payload, dict) \
            or not isinstance(payload.get("data"), dict):
        raise CorruptionError("frame payload has no data dict")
    if set(payload) - {"data", "payload_hash", "idempotency_key"}:
        # Unsigned extra fields rode a forged frame clean.
        raise CorruptionError("frame payload has extra fields")
    try:
        actual_hash = payload_hash(payload["data"])
    except (TypeError, ValueError, RecursionError) as exc:
        raise CorruptionError(
            f"frame payload unhashable: {exc}") from exc
    if payload.get("payload_hash") != actual_hash:
        raise CorruptionError(
            "frame payload_hash does not match its data")
    key = payload.get("idempotency_key")
    if key is not None and not (type(key) is str and key):
        raise CorruptionError(
            "frame idempotency_key is not a non-empty str")
    return payload


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def encode_frame(seq: int, epoch: int, term: int, token_version: int,
                 payload: bytes, prev_chain: bytes) -> bytes:
    """Encode one frame (caller owns fencing/seq assignment)."""
    seq = _exact_int(seq, "seq")
    epoch = _exact_int(epoch, "epoch")
    term = _exact_int(term, "term")
    token_version = _exact_int(token_version, "token_version",
                               _U32_MAX)
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("payload must be bytes")
    if not isinstance(prev_chain, (bytes, bytearray)) \
            or len(prev_chain) != _CHAIN_LEN:
        raise ValueError("prev_chain must be 32 bytes")
    prev_chain = bytes(prev_chain)
    payload = bytes(payload)
    header = _HEADER.pack(MAGIC, len(payload), seq, epoch, term,
                          token_version, len(payload))
    crc = _crc(header + payload)
    chain = hashlib.sha256(prev_chain + header + payload +
                           struct.pack(">I", crc)).digest()
    return header + payload + struct.pack(">I", crc) + chain


def decode_frame(buf: bytes, offset: int):
    """Decode one frame at ``offset``.

    Returns ``(frame_dict, next_offset)`` or ``(None, offset)`` for a
    torn tail (fewer bytes than a complete frame).  Raises
    :class:`CorruptionError` for bad magic / CRC / chain.
    """
    if not isinstance(buf, (bytes, bytearray)):
        raise CorruptionError("frame buffer must be bytes")
    buf = bytes(buf)
    if isinstance(offset, bool) or not isinstance(offset, int) \
            or offset < 0 or offset > len(buf):
        raise CorruptionError(f"bad frame offset {offset!r}")
    if len(buf) - offset < _HEADER.size + _CRC_LEN + _CHAIN_LEN:
        return None, offset  # torn tail: not enough bytes for any frame
    header = buf[offset:offset + _HEADER.size]
    magic, length, seq, epoch, term, token_version, plen = \
        _HEADER.unpack(header)
    if magic != MAGIC:
        raise CorruptionError(f"bad magic at offset {offset}")
    if length != plen:
        # The header carries the payload length twice; a
        # disagreement is corruption in one of them.  Reading
        # plen alone turned a corrupted plen into a "torn
        # tail" and truncated every committed frame after it.
        raise CorruptionError(
            f"length mismatch at offset {offset}: "
            f"{length} != {plen}")
    total = _HEADER.size + plen + _CRC_LEN + _CHAIN_LEN
    if len(buf) - offset < total:
        return None, offset  # torn tail: partial frame
    payload = buf[offset + _HEADER.size: offset + _HEADER.size + plen]
    crc_off = offset + _HEADER.size + plen
    (crc_stored,) = struct.unpack(">I", buf[crc_off:crc_off + 4])
    if _crc(header + payload) != crc_stored:
        raise CorruptionError(f"CRC mismatch at seq {seq} offset {offset}")
    chain = buf[crc_off + 4: crc_off + 4 + _CHAIN_LEN]
    return {
        "seq": seq, "epoch": epoch, "term": term,
        "token_version": token_version, "payload": payload,
        "crc": crc_stored, "chain": chain, "offset": offset,
    }, offset + total


class FencedAuthority:
    """Current fenced authority (epoch/term/leader/token_version)."""

    def __init__(self, epoch: int, term: int, leader_id: str,
                 token_version: int, secret: bytes):
        self.epoch = _exact_int(epoch, "epoch")
        self.term = _exact_int(term, "term")
        if type(leader_id) is not str or not leader_id:
            raise TypeError("leader_id must be a non-empty str")
        self.leader_id = leader_id
        self.token_version = _exact_int(token_version,
                                        "token_version", _U32_MAX)
        if type(secret) not in (bytes, bytearray) or not secret:
            raise TypeError("secret must be non-empty bytes")
        self.secret = bytes(secret)

    def token(self) -> str:
        return fencing_token(self.secret, self.epoch, self.term,
                             self.leader_id, self.token_version)

    def validate(self, epoch: int, term: int, leader_id: str,
                 token_version: int, token: str) -> None:
        """Raise FencingError unless the proposal matches authority."""
        # Re-validate the authority itself: a mutated field
        # (epoch="x") crashed the comparison or widened the
        # fence after construction.
        try:
            cur_epoch = _exact_int(self.epoch, "epoch")
            cur_term = _exact_int(self.term, "term")
            cur_version = _exact_int(self.token_version,
                                     "token_version", _U32_MAX)
            epoch = _exact_int(epoch, "epoch")
            term = _exact_int(term, "term")
            token_version = _exact_int(token_version,
                                       "token_version", _U32_MAX)
        except ValueError as exc:
            # Range junk is a fence refusal; type junk keeps
            # the historical TypeError contract.
            raise FencingError(str(exc)) from exc
        if type(self.leader_id) is not str \
                or not self.leader_id \
                or type(self.secret) not in (bytes, bytearray) \
                or not self.secret:
            raise FencingError("authority is corrupt")
        if type(leader_id) is not str:
            # A str subclass with lying __eq__ read as the
            # leader while naming someone else (journal5a).
            raise FencingError("leader_id must be an exact str")
        if term < cur_term or epoch < cur_epoch:
            raise FencingError(
                f"stale epoch/term: got epoch={epoch} term={term}, "
                f"current epoch={cur_epoch} term={cur_term}")
        if term == cur_term and leader_id != self.leader_id:
            raise FencingError(
                f"wrong leader for term {term}: {leader_id!r} != "
                f"{self.leader_id!r}")
        if token_version < cur_version:
            raise FencingError(
                f"stale token_version: {token_version} < {cur_version}")
        expected = fencing_token(self.secret, epoch, term,
                                 leader_id, token_version)
        if type(token) is not str or not hmac.compare_digest(
                token, expected):
            raise FencingError("fencing token HMAC mismatch")


class DeterministicJournal:
    """Append-only journal file with fencing + idempotency + chain."""

    def __init__(self, path: str, authority: FencedAuthority):
        if not isinstance(authority, FencedAuthority):
            raise TypeError(
                "authority must be a FencedAuthority")
        # Same device/ADS refusal as the legacy journal: a
        # deterministic journal on NUL is silent record loss.
        self.path = str(validate_state_path(
            path, what="deterministic journal path"))
        self.authority = authority
        self._lock = threading.RLock()
        self._frames: list[dict] = []
        self._head_chain = _ZERO_CHAIN
        self._idempotency: dict[str, dict] = {}
        self._file_size = 0
        self._fingerprint: tuple | None = None
        self._poisoned: str | None = None
        os.makedirs(os.path.dirname(os.path.abspath(self.path)),
                    exist_ok=True)
        with _lock_for_path(self.path):
            self._load()

    # ---------------------------------------------------------- load / verify
    def _load(self) -> None:
        """Load + verify; truncate ONLY a torn final frame."""
        if not os.path.lexists(self.path):
            self._fingerprint = None
            return
        try:
            mode = os.stat(self.path).st_mode
        except FileNotFoundError:
            # Dangling symlink (win6c): append would create the
            # target wherever it points.  A symlink to an
            # existing regular file is the pinned alias spelling.
            raise CorruptionError(
                f"journal path is a dangling symlink: {self.path}")
        if not stat.S_ISREG(mode):
            # FIFO/device at the journal path hung the open
            # forever instead of failing closed (journal5a).
            raise CorruptionError(
                f"journal path is not a regular file: {self.path}")
        with open(self.path, "rb") as fh:
            buf = fh.read()
        offset = 0
        prev_chain = _ZERO_CHAIN
        frames: list[dict] = []
        while offset < len(buf):
            try:
                frame, nxt = decode_frame(buf, offset)
            except CorruptionError:
                # decode_frame raises only for a COMPLETE-length frame
                # with bad magic/CRC — that is middle corruption if any
                # bytes follow, torn tail only if it is the last frame.
                # Re-raise as middle corruption unless the remainder
                # is shorter than a full frame (already handled by the
                # torn-tail path returning None).
                raise
            if frame is None:
                break  # torn tail
            expected = hashlib.sha256(
                prev_chain + buf[offset:offset + _HEADER.size +
                                 len(frame["payload"]) + 4]).digest()
            if frame["chain"] != expected:
                raise CorruptionError(
                    f"chain mismatch at seq {frame['seq']} offset {offset}")
            if frames and frame["seq"] != frames[-1]["seq"] + 1:
                raise CorruptionError(
                    f"sequence gap: {frames[-1]['seq']} -> {frame['seq']}")
            if not frames and frame["seq"] != 1:
                raise CorruptionError(
                    f"first seq must be 1, got {frame['seq']}")
            if frames and (frame["epoch"] < frames[-1]["epoch"]
                           or frame["term"] < frames[-1]["term"]
                           or frame["token_version"]
                           < frames[-1]["token_version"]):
                # Fencing fields only ever move forward; a
                # regression is a stale writer's frame or
                # corruption, never a journal to build on.
                raise CorruptionError(
                    f"fencing regression at seq {frame['seq']}")
            _parse_payload(frame["payload"])  # shape is chain meaning
            frames.append(frame)
            prev_chain = frame["chain"]
            offset = nxt
        if offset < len(buf):
            # Torn tail: truncate to the last valid frame boundary.
            with open(self.path, "r+b") as fh:
                fh.truncate(offset)
                fh.flush()
                os.fsync(fh.fileno())
        self._frames = frames
        self._head_chain = prev_chain if frames else _ZERO_CHAIN
        self._file_size = offset
        self._fingerprint = self._stat_fingerprint()
        self._rebuild_idempotency()

    def _stat_fingerprint(self) -> tuple | None:
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

    def _rebuild_idempotency(self) -> None:
        self._idempotency = {}
        for frame in self._frames:
            payload = _parse_payload(frame["payload"])
            key = payload.get("idempotency_key")
            if isinstance(key, str) and key:
                if key in self._idempotency:
                    # Append can never write a second frame
                    # for a key; one on disk is forged/corrupt
                    # and last-wins silently rewrote which
                    # payload the key replays.
                    raise CorruptionError(
                        f"duplicate idempotency_key {key!r} "
                        f"at seq {frame['seq']}")
                self._idempotency[key] = {
                    # _parse_payload already proved the stored
                    # hash equals hash(data); never trust it
                    # beyond that proof (journal4a).
                    "payload_hash": payload["payload_hash"],
                    "seq": frame["seq"],
                    "payload": payload,
                }

    # ---------------------------------------------------------- properties
    @property
    def head(self) -> int:
        with _lock_for_path(self.path):
            return self._frames[-1]["seq"] if self._frames else 0

    @property
    def head_chain(self) -> bytes:
        with _lock_for_path(self.path):
            return self._head_chain

    @property
    def head_chain_hex(self) -> str:
        return self._head_chain.hex()

    def frames(self) -> list[dict]:
        with _lock_for_path(self.path):
            # Copy each frame: the list copy alone let a
            # caller rewrite seq/chain in the live head.
            return [dict(frame) for frame in self._frames]

    # ---------------------------------------------------------- idempotency
    def idempotency_lookup(self, key: str):
        """Committed-only lookup: None, or the committed record."""
        with _lock_for_path(self.path):
            if type(key) is not str:
                return None
            rec = self._idempotency.get(key)
            return copy.deepcopy(rec) if rec is not None else None

    def check_idempotency(self, key: str, phash: str):
        """Return (action, record).

        action: "new" | "replay" | "conflict".  Conflict raises
        :class:`IdempotencyConflict` (409).
        """
        if type(key) is not str or not key:
            raise TypeError("idempotency key must be a non-empty str")
        # win5b: public callers raced append's dict mutation;
        # the path lock is an RLock, append's internal call
        # re-enters freely.
        with _lock_for_path(self.path):
            return self._check_idempotency_locked(key, phash)

    def _check_idempotency_locked(self, key: str, phash: str):
        rec = self._idempotency.get(key)
        if rec is None:
            return "new", None
        if type(phash) is str and rec["payload_hash"] == phash:
            return "replay", copy.deepcopy(rec)
        raise IdempotencyConflict(key, rec["seq"])

    # ---------------------------------------------------------- append
    def append(self, *, epoch: int, term: int, leader_id: str,
               token_version: int, token: str, data: dict,
               idempotency_key: str | None = None) -> dict:
        """Append one frame.  Fencing validated BEFORE durability;
        sequence assigned in the same lock.  Returns the frame meta.
        """
        return self.append_batch([{
            "epoch": epoch, "term": term, "leader_id": leader_id,
            "token_version": token_version, "token": token,
            "data": data, "idempotency_key": idempotency_key,
        }])[0]

    def append_batch(self, items: list[dict]) -> list[dict]:
        """Append a batch with ONE fsync (group commit)."""
        if isinstance(items, (str, bytes, dict)) or not hasattr(
                items, "__iter__"):
            raise TypeError("items must be a list of dicts")
        items = list(items)
        if not items:
            return []
        for _idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise TypeError("batch items must be dicts")
            missing = [f for f in ("epoch", "term", "leader_id",
                                   "token_version", "token",
                                   "data") if f not in item]
            if missing:
                raise TypeError(
                    f"batch item missing fields: {missing}")
            if not isinstance(item.get("data"), dict):
                raise TypeError("batch item data must be a dict")
            _check_str_keys(item["data"])
            # win5b: snapshot ONCE.  Hash, payload and meta each
            # re-read the caller's live dict — a concurrent (or
            # dict-subclass) mutation between reads wrote a frame
            # whose payload_hash lied about its data, i.e.
            # permanent CorruptionError on reload.
            item = {**item, "data": sanitize_finite(item["data"])}
            items[_idx] = item
            key = item.get("idempotency_key")
            if key is not None and not (type(key) is str and key):
                raise TypeError(
                    "idempotency_key must be a non-empty str or None")
        with _lock_for_path(self.path), self._lock:
            self._adopt_external_locked()
            # 1. Validate fencing for EVERY item before ANY durability.
            for item in items:
                self.authority.validate(
                    item["epoch"], item["term"], item["leader_id"],
                    item["token_version"], item["token"])
            # 2. Validate idempotency for every item before
            # durability.  Same key + same payload replays the
            # committed frame without allocating a new seq (no
            # duplicate) — per item: a replayed item never drops
            # the rest of the batch.  Same key + different
            # payload raises 409.  Keys repeated INSIDE the
            # batch obey the same rule against the batch's own
            # first occurrence.
            plan: list[dict | None] = [None] * len(items)
            batch_keys: dict[str, tuple[str, int]] = {}
            for idx, item in enumerate(items):
                key = item.get("idempotency_key")
                if not key:
                    continue
                key = str(key)
                ph = payload_hash(item["data"])
                if key in batch_keys:
                    first_hash, first_idx = batch_keys[key]
                    if first_hash != ph:
                        raise IdempotencyConflict(
                            key, self.head + first_idx + 1)
                    plan[idx] = {"replay_of": first_idx}
                    continue
                action, rec = self.check_idempotency(key, ph)
                if action == "replay":
                    # The COMMITTED frame's meta, not the new
                    # proposal's fencing beside the head chain:
                    # a replay naming seq 1 with the head chain
                    # is a forged anchor point (journal4a).
                    committed = self._frames[rec["seq"] - 1]
                    plan[idx] = {"seq": rec["seq"],
                                 "epoch": committed["epoch"],
                                 "term": committed["term"],
                                 "token_version":
                                     committed["token_version"],
                                 "payload": committed["payload"],
                                 "chain": committed["chain"],
                                 "data": copy.deepcopy(sanitize_finite(item["data"])),
                                 "idempotency_key": key,
                                 "replayed": True}
                batch_keys[key] = (ph, idx)
            # 3. Encode + write + single fsync.
            blobs: list[bytes] = []
            prev_chain = self._head_chain
            seq = self.head
            for idx, item in enumerate(items):
                if plan[idx] is not None:
                    continue
                seq += 1
                payload_obj = {
                    "data": item["data"],
                    "payload_hash": payload_hash(item["data"]),
                }
                if item.get("idempotency_key"):
                    payload_obj["idempotency_key"] = str(
                        item["idempotency_key"])
                payload = json.dumps(
                    sanitize_finite(payload_obj), sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False).encode("utf-8")
                blob = encode_frame(seq, int(item["epoch"]),
                                    int(item["term"]),
                                    int(item["token_version"]),
                                    payload, prev_chain)
                # Chain for the NEXT frame is this frame's chain.
                prev_chain = hashlib.sha256(
                    prev_chain + blob[:_HEADER.size + len(payload) + 4]
                ).digest()
                blobs.append(blob)
                meta = {"seq": seq, "epoch": int(item["epoch"]),
                        "term": int(item["term"]),
                        "token_version": int(item["token_version"]),
                        "payload": payload, "chain": prev_chain,
                        "data": copy.deepcopy(
                            sanitize_finite(item["data"]))}
                if item.get("idempotency_key"):
                    meta["idempotency_key"] = str(item["idempotency_key"])
                plan[idx] = meta
            if blobs:
                # A write/fsync failure mid-batch (disk full,
                # crash) must not leave complete orphan frames
                # the in-memory head never adopted: the next
                # append would reuse their seq/chain and the
                # file would fail chain verification forever.
                # Roll the file back to its pre-batch size.
                existed = os.path.lexists(self.path)
                size_before = (os.path.getsize(self.path)
                               if existed and os.path.exists(self.path)
                               and stat.S_ISREG(
                                   os.stat(self.path).st_mode)
                               else 0)
                if existed and (not os.path.exists(self.path)
                                or not stat.S_ISREG(
                                    os.stat(self.path).st_mode)):
                    raise CorruptionError(
                        "journal path is not a regular file: "
                        f"{self.path}")
                try:
                    with open(self.path, "ab") as fh:
                        for blob in blobs:
                            fh.write(blob)
                        fh.flush()
                        os.fsync(fh.fileno())
                except BaseException:
                    try:
                        with open(self.path, "r+b") as fh:
                            fh.truncate(size_before)
                            fh.flush()
                            os.fsync(fh.fileno())
                    except OSError:
                        pass
                    raise
                self._file_size = size_before + sum(
                    len(b) for b in blobs)
                self._fingerprint = self._stat_fingerprint()
                if not existed:
                    fsync_dir(os.path.dirname(
                        os.path.abspath(self.path)))
            for meta in plan:
                if meta is None or meta.get("replayed") \
                        or "replay_of" in meta:
                    continue
                frame = {"seq": meta["seq"], "epoch": meta["epoch"],
                         "term": meta["term"],
                         "token_version": meta["token_version"],
                         "payload": meta["payload"],
                         "chain": meta["chain"],
                         "offset": 0}
                self._frames.append(frame)
                key = meta.get("idempotency_key")
                if key:
                    self._idempotency[key] = {
                        "payload_hash": payload_hash(meta["data"]),
                        "seq": meta["seq"],
                        "payload": {"data": meta["data"]},
                    }
            self._head_chain = prev_chain
            # Resolve intra-batch replays to the frame their
            # first occurrence committed (same seq, replayed).
            for idx, meta in enumerate(plan):
                if meta is not None and "replay_of" in meta:
                    first = plan[meta["replay_of"]]
                    plan[idx] = {**first, "replayed": True}
            return plan

    def _adopt_external_locked(self) -> None:
        """Reconcile with the file before appending.

        Another instance (or process) may have appended since
        this handle loaded: appending at the cached head
        would reuse a seq and fork the chain into permanent
        corruption.  Adopt committed external frames by
        reloading; a head that regressed or a chain that
        diverged is fail-closed poison, never built on.
        Caller holds the path lock."""
        if self._poisoned is not None:
            raise CorruptionError(self._poisoned)
        fingerprint = self._stat_fingerprint()
        if fingerprint is None:
            if self._file_size or self._frames:
                self._poisoned = (
                    "journal file vanished under a live handle")
                raise CorruptionError(self._poisoned)
            return
        # Fingerprint, not size alone (conc4a): a same-size
        # foreign chain swapped in (restore/quarantine) was
        # invisible to the size check and the next append
        # forked onto it.
        if fingerprint == self._fingerprint:
            return
        old_head, old_chain = self.head, self._head_chain
        snapshot = (self._frames, self._head_chain,
                    self._idempotency, self._file_size,
                    self._fingerprint)
        self._load()  # truncates only a torn tail; raises on rot
        if self.head < old_head or (old_head and (
                self._frames[old_head - 1]["chain"] != old_chain)):
            # A LONGER forged chain swapped in was adopted
            # wholesale: only regression / same-head divergence
            # were poison.  The prefix at the old head must be
            # the chain this handle committed (journal5a).
            diverged_head = self.head
            (self._frames, self._head_chain, self._idempotency,
             self._file_size, self._fingerprint) = snapshot
            self._poisoned = (
                f"journal head regressed/diverged externally: "
                f"{old_head} -> {diverged_head}")
            raise CorruptionError(self._poisoned)

    # ---------------------------------------------------------- verify / replay
    def verify(self) -> bool:
        """Re-read from disk and verify the full chain.  True = clean."""
        with _lock_for_path(self.path):
            return self._verify_locked()

    def _verify_locked(self) -> bool:
        try:
            other = DeterministicJournal.__new__(DeterministicJournal)
            other.path = self.path
            other._frames = []
            other._head_chain = _ZERO_CHAIN
            other._idempotency = {}
            other._lock = threading.RLock()
            other.authority = self.authority
            # Bypass __init__ load (which truncates); do a pure
            # verify.  lstat first: a FIFO swapped in after init
            # blocked verify's open forever (win6c).
            if not stat.S_ISREG(os.stat(self.path).st_mode):
                return False
            with open(self.path, "rb") as fh:
                buf = fh.read()
            offset = 0
            prev = _ZERO_CHAIN
            expect_seq = 1
            prev_fencing = None
            seen_keys: set = set()
            while offset < len(buf):
                frame, nxt = decode_frame(buf, offset)
                if frame is None:
                    return False  # torn tail present
                expected = hashlib.sha256(
                    prev + buf[offset:offset + _HEADER.size +
                               len(frame["payload"]) + 4]).digest()
                if frame["chain"] != expected or frame["seq"] != expect_seq:
                    return False
                fencing = (frame["epoch"], frame["term"],
                           frame["token_version"])
                if prev_fencing is not None and any(
                        a < b for a, b in zip(fencing,
                                              prev_fencing)):
                    return False
                prev_fencing = fencing
                payload = _parse_payload(frame["payload"])
                key = payload.get("idempotency_key")
                if key:
                    if key in seen_keys:
                        return False
                    seen_keys.add(key)
                if frame["seq"] == self.head and self.head \
                        and frame["chain"] != self._head_chain:
                    return False  # diverged at this handle's head
                prev = frame["chain"]
                offset = nxt
                expect_seq += 1
            if offset != len(buf):
                return False
            # A valid PREFIX is still a rollback when this
            # handle committed beyond it: truncation to an
            # earlier chain verified clean (journal4a).
            disk_head = expect_seq - 1
            return disk_head >= self.head and not (
                disk_head == self.head and self.head
                and prev != self._head_chain)
        except (CorruptionError, OSError, RecursionError):
            return False
