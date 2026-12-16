"""Pragmatic Anchor v1: per-epoch Merkle anchoring of the journal.

What this is
------------
Each epoch covers a batch of journal anchor hashes (one leaf per journal
record, or per checkpoint — the caller decides the batching). The epoch's
Merkle root is chained into the previous epoch root, so tampering with ANY
earlier epoch breaks every later link. The epoch record is threshold-signed
and appended to an append-only JSONL anchor log.

Merkle construction (documented, deterministic)
------------------------------------------------
- Leaf: ``leaf_hash(anchor_seq, chain_head_hash, timestamp)`` =
  ``sha256(f"{anchor_seq}|{chain_head_hash}|{timestamp}")``.
  The leaf binds the journal seq, the journal chain head at anchor time,
  and the anchor timestamp — a leaf cannot be transplanted to another seq.
- Tree: leaves are hashed pairwise bottom-up. Within each pair the two
  children are SORTED lexicographically before concatenation, so the tree
  is independent of left/right insertion order and a proof verifier only
  needs the sibling + a flag. An ODD node at any level is DUPLICATED
  (hashed with itself) to form a complete pair — never promoted bare, so
  every internal node is always sha256 of exactly two children.
- A single leaf is its own root. An empty batch hashes to sha256(b"").

Epoch chain
-----------
``epoch_root_i = sha256(epoch_root_{i-1} || merkle_root_i)`` (raw bytes),
with ``epoch_root_0 = sha256(b"goldenswing-genesis")``. The first epoch's
``prev_epoch_root`` is the genesis root.

Threshold signing (SIMULATED M-of-N on a single node)
------------------------------------------------------
``ThresholdSigner`` is an interface shaped like a real N-provider DKG
setup: N signer identities, M required. For the pragmatic single-node
build each signer's key is HMAC-SHA256 key material derived from a seed
via hashlib — NOT real secret storage, NOT a distributed key. The interface
(sign over a canonical message, verify requires >= M distinct valid
signers) is kept identical so a later real DKG/VSS implementation can swap
in without changing AnchorStore or the anchor log format. Simulation must
never be mistaken for distributed trust: all N keys live on this node.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
from datetime import datetime, timezone

from ..state_io import fsync_dir, validate_state_path

GENESIS_SEED = b"goldenswing-genesis"
GENESIS_EPOCH_ROOT = hashlib.sha256(GENESIS_SEED).hexdigest()

DEFAULT_N = 3
DEFAULT_M = 2
SIGNER_IDS = ("signer-1", "signer-2", "signer-3")


# ---------------------------------------------------------------------------
# Leaves / Merkle tree
# ---------------------------------------------------------------------------

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _exact_int(value, name: str, minimum: int = 0,
               maximum: int | None = None) -> int:
    # Exact type: a lying int subclass passed range checks.
    if type(value) is not int or value < minimum \
            or (maximum is not None and value > maximum):
        raise TypeError(
            f"{name} must be an exact int >= {minimum}, "
            f"got {value!r}")
    return value


def _hex64(value, name: str) -> str:
    if not isinstance(value, str) or not _HEX64_RE.match(value):
        raise ValueError(f"{name} must be a 64-char hex hash")
    return value.lower()


def _field_text(value, name: str) -> str:
    # "|" is the signing/leaf field separator: a value
    # carrying one aliases a different field split
    # (leaf_hash(1, "a|b", "c") == leaf_hash(1, "a", "b|c"))
    # — a leaf transplantable to another seq (journal4a).
    if type(value) is not str or not value or len(value) > 512 \
            or "|" in value \
            or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise TypeError(
            f"{name} must be a non-empty str without '|'")
    return value


def _validated_leaves(leaves, *, allow_empty: bool = False) -> list[str]:
    if isinstance(leaves, (str, bytes, dict)) or not isinstance(
            leaves, (list, tuple)):
        raise TypeError("leaves must be a list of hex hashes")
    if not leaves and not allow_empty:
        raise ValueError("leaves must not be empty")
    return [_hex64(leaf, "leaf") for leaf in leaves]


def leaf_hash(anchor_seq: int, chain_head_hash: str, timestamp: str) -> str:
    """Bind one journal anchor point into a leaf hash.

    ``sha256(f"{anchor_seq}|{chain_head_hash}|{timestamp}")`` (UTF-8).
    """
    anchor_seq = _exact_int(anchor_seq, "anchor_seq", 1)
    chain_head_hash = _field_text(chain_head_hash, "chain_head_hash")
    timestamp = _field_text(timestamp, "timestamp")
    payload = f"{anchor_seq}|{chain_head_hash}|{timestamp}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def leaves_from_entries(entries: list[dict]) -> list[str]:
    """Build leaf hashes from entry dicts.

    Each entry needs ``anchor_seq``, ``chain_head_hash`` and ``timestamp``.
    """
    if isinstance(entries, (str, bytes, dict)) or not isinstance(
            entries, (list, tuple)):
        raise TypeError("entries must be a list of dicts")
    out = []
    for e in entries:
        if not isinstance(e, dict):
            raise TypeError("anchor entries must be dicts")
        if not {"anchor_seq", "chain_head_hash",
                "timestamp"} <= set(e):
            raise TypeError(
                "anchor entry missing anchor_seq/"
                "chain_head_hash/timestamp")
        # No int()/str() coercion: "1", True and 1.9 all
        # anchored as seq 1 (journal4a).
        out.append(leaf_hash(e["anchor_seq"],
                             e["chain_head_hash"],
                             e["timestamp"]))
    return out


def _hash_pair(left_hex: str, right_hex: str) -> str:
    """sha256 of a pair, children sorted lexicographically first."""
    a, b = sorted((left_hex, right_hex))
    return hashlib.sha256(bytes.fromhex(a) + bytes.fromhex(b)).hexdigest()


def merkle_root(leaves: list[str]) -> str:
    """Merkle root over leaf hashes.

    Sorted-pair rule + duplicate-last-odd-node rule (see module docstring).
    Empty batch -> sha256(b""). Single leaf -> the leaf itself.
    """
    # A single garbage leaf was its own "root" ("abc", 123)
    # and a str iterated as char leaves (journal4a).
    level = _validated_leaves(leaves, allow_empty=True)
    if not level:
        return hashlib.sha256(b"").hexdigest()
    while len(level) > 1:
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left  # duplicate odd
            nxt.append(_hash_pair(left, right))
        level = nxt
    return level[0]


def merkle_proof(leaves: list[str], idx: int) -> list[tuple[str, bool]]:
    """Inclusion proof for the leaf at ``idx``.

    Returns [(sibling_hash, is_left), ...] bottom-up, where ``is_left`` is
    True when the sibling sorts to the LEFT of the current node in the
    sorted pair (i.e. the pair hashes as sibling || current).
    """
    level = _validated_leaves(leaves, allow_empty=True)
    if not level:
        raise ValueError("cannot prove membership in an empty tree")
    idx = _exact_int(idx, "leaf index")
    if not 0 <= idx < len(level):
        raise IndexError(f"leaf index {idx} out of range for {len(level)} leaves")
    pos = idx
    proof: list[tuple[str, bool]] = []
    while len(level) > 1:
        if pos % 2 == 0:
            sib_pos = pos + 1 if pos + 1 < len(level) else pos  # duplicated odd
        else:
            sib_pos = pos - 1
        sibling = level[sib_pos]
        cur = level[pos]
        # In the sorted pair, the smaller hash is left.
        is_left = sibling <= cur
        proof.append((sibling, is_left))
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(_hash_pair(left, right))
        level = nxt
        pos //= 2
    return proof


def verify_proof(leaf: str, proof: list[tuple[str, bool]],
                 expected_root: str) -> bool:
    """Verify an inclusion proof against ``expected_root``."""
    try:
        cur = _hex64(leaf, "leaf")
        root = _hex64(expected_root, "expected_root")
        if isinstance(proof, (str, bytes, dict)) or not isinstance(
                proof, (list, tuple)):
            return False
        for pair in proof:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                return False
            sibling, is_left = pair
            sib = _hex64(sibling, "proof sibling")
            if not isinstance(is_left, bool):
                return False
            if is_left:
                cur = hashlib.sha256(bytes.fromhex(sib) + bytes.fromhex(cur)).hexdigest()
            else:
                cur = hashlib.sha256(bytes.fromhex(cur) + bytes.fromhex(sib)).hexdigest()
        return cur == root
    except (ValueError, TypeError):
        return False


def chain_epoch_root(prev_epoch_root: str, merkle_root_hex: str) -> str:
    """``epoch_root_i = sha256(epoch_root_{i-1} || merkle_root_i)`` (bytes)."""
    return hashlib.sha256(
        bytes.fromhex(_hex64(prev_epoch_root, "prev_epoch_root"))
        + bytes.fromhex(_hex64(merkle_root_hex, "merkle_root"))
    ).hexdigest()


# ---------------------------------------------------------------------------
# Threshold signing (SIMULATED M-of-N — see module docstring)
# ---------------------------------------------------------------------------

class ThresholdSigner:
    """Simulated M-of-N threshold signer with N-provider shape.

    Each signer id gets HMAC-SHA256 key material derived from a seed:
    ``key_i = sha256(seed || "|" || signer_id)``. This is a simulation for
    the pragmatic single-node build — all keys live on this node — but the
    sign/verify interface (M distinct signatures required) is what a real
    DKG implementation must satisfy, so callers never depend on simulation
    details.
    """

    def __init__(self, seed: bytes = b"goldenswing-anchor-sim",
                 n: int = DEFAULT_N, m: int = DEFAULT_M,
                 signer_ids: tuple[str, ...] | None = None):
        # A huge n generated that many signer keys (hang /
        # memory) before any validation could refuse it.
        n = _exact_int(n, "n", 1, 64)
        m = _exact_int(m, "m", 1, 64)
        if m > n:
            raise ValueError(f"m must satisfy 1 <= m <= n, got m={m} n={n}")
        if type(seed) not in (bytes, bytearray) or not seed:
            # An empty seed is public key material: anyone
            # could forge the threshold set (journal4a).
            raise TypeError("seed must be non-empty bytes")
        self.seed = bytes(seed)
        self.n = n
        self.m = m
        if signer_ids is None:
            if n != DEFAULT_N:
                signer_ids = tuple(f"signer-{i + 1}" for i in range(n))
            else:
                signer_ids = SIGNER_IDS
        if isinstance(signer_ids, (str, bytes)) or not isinstance(
                signer_ids, (list, tuple)):
            raise TypeError("signer_ids must be a list/tuple of ids")
        signer_ids = tuple(
            _field_text(sid, "signer_id") for sid in signer_ids)
        if len(signer_ids) != n or len(set(signer_ids)) != n:
            raise ValueError("signer_ids must be n distinct ids")
        self.signer_ids = tuple(signer_ids)
        self._keys = {
            sid: hashlib.sha256(self.seed + b"|" + sid.encode("utf-8")).digest()
            for sid in self.signer_ids
        }

    def sign(self, message: bytes, signer_ids: list[str] | None = None) -> dict:
        """Produce signatures for ``message``.

        Defaults to the first M signers. Raises ValueError if fewer than M
        distinct known signer ids are requested — a sub-threshold signature
        set must never be produced as if it were valid.
        """
        if type(message) not in (bytes, bytearray):
            raise TypeError("message must be bytes")
        if signer_ids is not None and (
                isinstance(signer_ids, (str, bytes))
                or not isinstance(signer_ids, (list, tuple))):
            raise TypeError("signer_ids must be a list/tuple of ids")
        ids = list(self.signer_ids[: self.m]) if signer_ids is None else list(signer_ids)
        if any(type(sid) is not str for sid in ids):
            raise ValueError("signer ids must be exact strs")
        unique = list(dict.fromkeys(ids))
        unknown = [s for s in unique if s not in self._keys]
        if unknown:
            raise ValueError(f"unknown signer(s): {unknown}")
        if len(unique) < self.m:
            raise ValueError(
                f"threshold signing requires >= {self.m} distinct signers, "
                f"got {len(unique)}")
        return {
            sid: hmac.new(self._keys[sid], bytes(message), hashlib.sha256).hexdigest()
            for sid in unique
        }

    def verify(self, message: bytes, signatures: dict) -> bool:
        """True iff >= M DISTINCT known signers have valid signatures."""
        if not isinstance(signatures, dict) or type(message) \
                not in (bytes, bytearray):
            return False
        valid: set[str] = set()
        for sid, sig in signatures.items():
            key = self._keys.get(sid) if type(sid) is str else None
            if key is None:
                continue  # unknown signer never counts toward threshold
            expect = hmac.new(key, bytes(message),
                              hashlib.sha256).hexdigest()
            # compare_digest raises on non-ASCII str: a forged
            # signature must read False, never crash verify.
            if type(sig) is str and sig.isascii() \
                    and hmac.compare_digest(expect, sig):
                valid.add(sid)
        return len(valid) >= self.m


# ---------------------------------------------------------------------------
# Anchor store: append-only JSONL anchor log
# ---------------------------------------------------------------------------

def _signing_message(record: dict) -> bytes:
    """Canonical message the threshold signatures cover.

    Covers every chain-relevant field EXCEPT the signatures themselves, so
    verify_chain() can recompute it from the stored record alone.
    """
    parts = [
        str(record["anchor_seq"]),
        str(record["merkle_root"]),
        str(record["epoch_root"]),
        str(record["prev_epoch_root"]),
        str(record["timestamp"]),
        str(record["leaf_count"]),
        ",".join(record["leaves"]),
    ]
    # Journal range (live wiring): covered by the signature when
    # present, so the watermark an epoch claims cannot be edited
    # after the fact.  Records written before the wiring carry no
    # range and sign exactly as they always did.
    if record.get("journal_from") is not None or \
            record.get("journal_to") is not None:
        parts.append(f"journal:{record.get('journal_from')}"
                     f"-{record.get('journal_to')}")
    return "|".join(parts).encode("utf-8")


def _parse_ts(value):
    """ISO timestamp as an aware datetime, or None if unparseable."""
    if type(value) is not str:
        return None
    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class AnchorStore:
    """Append-only anchor log.

    Each line is one epoch record:
    ``{anchor_seq, merkle_root, epoch_root, prev_epoch_root, timestamp,
    signatures, leaf_count, leaves}``.

    Append-only discipline: new epochs are APPENDED + fsynced, never
    rewritten. There is no update/delete path — a tampered log is detected
    by verify_chain(), never silently repaired.
    """

    def __init__(self, log_path: str, signer: ThresholdSigner | None = None):
        # Device/ADS/trailing-dot anchor path writes the epoch
        # somewhere verify never reads (journal4a).
        self.log_path = str(validate_state_path(
            log_path, what="anchor log path"))
        if signer is not None and not isinstance(
                signer, ThresholdSigner):
            raise TypeError("signer must be a ThresholdSigner")
        self.signer = signer or ThresholdSigner()
        parent = os.path.dirname(os.path.abspath(self.log_path))
        os.makedirs(parent, exist_ok=True)

    def _read_all(self) -> list[dict]:
        if not os.path.exists(self.log_path):
            return []
        if not stat.S_ISREG(os.stat(self.log_path).st_mode):
            # FIFO/device anchor log hung verify forever.
            raise OSError(
                f"anchor log is not a regular file: {self.log_path}")
        records = []
        with open(self.log_path, "rb") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                # Strict: NaN tokens / duplicate keys / a
                # non-object line are a corrupt log, and
                # verify_chain must answer False — the old
                # read let a list record crash it (journal4a).
                def reject_constant(token):
                    raise ValueError(
                        f"non-strict JSON constant {token!r}")

                def no_duplicates(pairs):
                    obj = {}
                    for key, value in pairs:
                        if key in obj:
                            raise ValueError(
                                f"duplicate JSON key {key!r}")
                        obj[key] = value
                    return obj

                try:
                    rec = json.loads(
                        line.decode("utf-8-sig"),
                        parse_constant=reject_constant,
                        object_pairs_hook=no_duplicates)
                except RecursionError as exc:
                    raise ValueError(
                        "anchor record nesting too deep") from exc
                if not isinstance(rec, dict):
                    raise TypeError("anchor record is not an object")
                records.append(rec)
        return records

    def last_record(self) -> dict | None:
        records = self._read_all()
        return records[-1] if records else None

    def records(self) -> list[dict]:
        """Every epoch record, oldest first (raises on unreadable log)."""
        return self._read_all()

    def append_epoch(self, leaves: list[str] | list[dict],
                     timestamp: str | None = None,
                     journal_from: int | None = None,
                     journal_to: int | None = None) -> dict:
        """Anchor one epoch and append its record to the log.

        ``leaves`` may be leaf-hash hex strings, or entry dicts (converted
        via leaves_from_entries). ``journal_from``/``journal_to`` name the
        journal seq range the leaves cover (live wiring); when given they
        are stored on the record and covered by the threshold signature,
        so a restart can resume the anchored watermark from the log alone.
        Returns the epoch record.
        """
        if isinstance(leaves, (str, bytes, dict)) or not isinstance(
                leaves, (list, tuple)):
            raise TypeError("leaves must be a list")
        if not leaves:
            # An epoch anchoring nothing still advanced the
            # seq and verified clean — empty success (journal4a).
            raise ValueError("cannot anchor an empty epoch")
        if any(isinstance(leaf, dict) for leaf in leaves):
            if not all(isinstance(leaf, dict) for leaf in leaves):
                raise TypeError("leaves must not mix dicts and hashes")
            leaf_hashes = leaves_from_entries(list(leaves))
        else:
            leaf_hashes = _validated_leaves(list(leaves))
        ts = _field_text(
            timestamp if timestamp is not None
            else datetime.now(timezone.utc).isoformat(), "timestamp")
        if (journal_from is None) != (journal_to is None):
            raise ValueError(
                "journal_from/journal_to must be given together")
        if journal_from is not None:
            journal_from = _exact_int(journal_from, "journal_from", 1)
            journal_to = _exact_int(journal_to, "journal_to", 1)
            if journal_to < journal_from:
                raise ValueError("journal_to < journal_from")
            if journal_to - journal_from + 1 != len(leaf_hashes):
                raise ValueError(
                    "leaf count does not match journal range")
        prev = self.last_record()
        if prev is not None:
            # Shape alone let append chain onto a forged-
            # signature tail, laundering it under a new signed
            # epoch (journal5a).  The whole existing chain
            # must verify before it gains a successor.
            ok, reason = self.verify_chain()
            if not ok:
                raise ValueError(
                    f"refusing to anchor onto broken chain: {reason}")
            if journal_from is not None and isinstance(
                    prev.get("journal_to"), int) and \
                    journal_from != prev["journal_to"] + 1:
                raise ValueError(
                    "journal range gap/overlap after prev epoch: "
                    f"{prev['journal_to']} -> {journal_from}")
            prev_ts = _parse_ts(prev.get("timestamp"))
            new_ts = _parse_ts(ts)
            if prev_ts is not None and new_ts is not None \
                    and new_ts < prev_ts:
                raise ValueError(
                    "anchor timestamp goes backwards: "
                    f"{ts} < {prev.get('timestamp')}")
            # Never chain onto a corrupt/forged tail record:
            # its seq/root shape is validated before it can
            # become this epoch's prev link (journal4a).
            _exact_int(prev.get("anchor_seq"), "prev anchor_seq", 1)
            _hex64(prev.get("epoch_root"), "prev epoch_root")
            _validated_leaves(prev.get("leaves"))
            if prev.get("leaf_count") != len(prev["leaves"]):
                raise ValueError("prev epoch leaf_count mismatch")
        prev_root = prev["epoch_root"].lower() if prev \
            else GENESIS_EPOCH_ROOT
        seq = (prev["anchor_seq"] + 1) if prev else 1
        root = merkle_root(leaf_hashes)
        epoch_root = chain_epoch_root(prev_root, root)
        record = {
            "anchor_seq": seq,
            "merkle_root": root,
            "epoch_root": epoch_root,
            "prev_epoch_root": prev_root,
            "timestamp": ts,
            "leaf_count": len(leaf_hashes),
            "leaves": leaf_hashes,
        }
        if journal_from is not None or journal_to is not None:
            record["journal_from"] = journal_from
            record["journal_to"] = journal_to
        record["signatures"] = self.signer.sign(_signing_message(record))
        # Append-only: open in append mode, write one line, fsync. Never
        # rewrite the file — a rewrite would destroy the tamper evidence
        # that verify_chain() relies on.  A complete last record
        # with no trailing newline gets terminated first, never
        # glued into one unparseable line (journal4a); a torn
        # fragment already failed _read_all above.
        prefix = ""
        existed = os.path.exists(self.log_path)
        if existed and not stat.S_ISREG(
                os.stat(self.log_path).st_mode):
            raise OSError(
                f"anchor log is not a regular file: {self.log_path}")
        if existed and os.path.getsize(self.log_path) > 0:
            with open(self.log_path, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    prefix = "\n"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(prefix + json.dumps(record, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if not existed:
            fsync_dir(os.path.dirname(os.path.abspath(self.log_path)))
        return record

    def verify_chain(self, check_signatures: bool = True) -> tuple[bool, str]:
        """Recompute EVERYTHING and report the first break, if any.

        Checks, in order per epoch: seq monotonic from 1, merkle root
        recomputed from stored leaves, prev_epoch_root links to the prior
        epoch (genesis for epoch 1), epoch_root recomputed from the chain
        rule, and >= M valid threshold signatures over the canonical
        message. Any mismatch -> (False, reason). Never auto-picks a
        "correct" side — the caller decides what a break means.
        ``check_signatures=False`` verifies structure only (roots,
        links, seq) for readers that must not hold signer material —
        e.g. the journal export, which never carries the engine
        secret; callers must say signatures were not checked.
        """
        try:
            records = self._read_all()
        except (OSError, ValueError, TypeError,
                RecursionError) as exc:
            return False, f"anchor log unreadable: {exc}"
        prev_root = GENESIS_EPOCH_ROOT
        prev_journal_to = 0
        prev_ts = None
        for i, rec in enumerate(records):
            expect_seq = i + 1
            # Exact types: True == 1 passed as anchor_seq, and
            # non-hex leaves crashed merkle_root instead of
            # answering False on a forged log (journal4a).
            if isinstance(rec.get("anchor_seq"), bool) \
                    or not isinstance(rec.get("anchor_seq"), int) \
                    or rec.get("anchor_seq") != expect_seq:
                return False, (
                    f"epoch {i + 1}: anchor_seq {rec.get('anchor_seq')!r} "
                    f"!= expected {expect_seq} (seq not monotonic)")
            if set(rec) - {"anchor_seq", "merkle_root",
                           "epoch_root", "prev_epoch_root",
                           "timestamp", "signatures",
                           "leaf_count", "leaves",
                           "journal_from", "journal_to"}:
                # Unsigned extra fields verified clean.
                return False, (
                    f"epoch {expect_seq}: unsigned extra fields "
                    f"{sorted(set(rec) - {'anchor_seq', 'merkle_root', 'epoch_root', 'prev_epoch_root', 'timestamp', 'signatures', 'leaf_count', 'leaves', 'journal_from', 'journal_to'})}")
            try:
                leaves = _validated_leaves(rec.get("leaves"))
                _hex64(rec.get("merkle_root"), "merkle_root")
                _hex64(rec.get("prev_epoch_root"), "prev_epoch_root")
                _hex64(rec.get("epoch_root"), "epoch_root")
                _field_text(rec.get("timestamp"), "timestamp")
            except (TypeError, ValueError) as exc:
                return False, f"epoch {expect_seq}: {exc}"
            if rec.get("leaf_count") != len(leaves) \
                    or isinstance(rec.get("leaf_count"), bool):
                return False, (
                    f"epoch {expect_seq}: leaf_count "
                    f"{rec.get('leaf_count')!r} != {len(leaves)} leaves")
            journal_from = rec.get("journal_from")
            journal_to = rec.get("journal_to")
            if (journal_from is None) != (journal_to is None):
                return False, (
                    f"epoch {expect_seq}: journal range half-given")
            if journal_from is not None:
                if isinstance(journal_from, bool) \
                        or isinstance(journal_to, bool) \
                        or not isinstance(journal_from, int) \
                        or not isinstance(journal_to, int) \
                        or journal_from < 1 \
                        or journal_to < journal_from \
                        or journal_to - journal_from + 1 != len(leaves) \
                        or journal_from <= prev_journal_to \
                        or (prev_journal_to
                            and journal_from != prev_journal_to + 1):
                    return False, (
                        f"epoch {expect_seq}: journal range "
                        f"{journal_from!r}-{journal_to!r} invalid "
                        f"or overlapping")
                prev_journal_to = journal_to
            recomputed_root = merkle_root(leaves)
            if rec["merkle_root"].lower() != recomputed_root:
                return False, (
                    f"epoch {expect_seq}: merkle_root mismatch "
                    f"(stored {rec.get('merkle_root')!r} != "
                    f"recomputed {recomputed_root!r})")
            if rec["prev_epoch_root"].lower() != prev_root:
                return False, (
                    f"epoch {expect_seq}: prev_epoch_root mismatch "
                    f"(stored {rec.get('prev_epoch_root')!r} != "
                    f"expected {prev_root!r})")
            recomputed_epoch = chain_epoch_root(prev_root, recomputed_root)
            if rec["epoch_root"].lower() != recomputed_epoch:
                return False, (
                    f"epoch {expect_seq}: epoch_root mismatch "
                    f"(stored {rec.get('epoch_root')!r} != "
                    f"recomputed {recomputed_epoch!r})")
            rec_ts = _parse_ts(rec.get("timestamp"))
            if prev_ts is not None and rec_ts is not None \
                    and rec_ts < prev_ts:
                return False, (
                    f"epoch {expect_seq}: timestamp goes backwards")
            if rec_ts is not None:
                prev_ts = rec_ts
            try:
                msg = _signing_message(rec)
            except KeyError as exc:
                return False, f"epoch {expect_seq}: record missing field {exc}"
            if check_signatures and isinstance(
                    rec.get("signatures"), dict) and any(
                    sid not in self.signer.signer_ids
                    for sid in rec["signatures"]):
                return False, (
                    f"epoch {expect_seq}: unknown signer in "
                    "signature set")
            if check_signatures and not self.signer.verify(
                    msg, rec.get("signatures") or {}):
                return False, (
                    f"epoch {expect_seq}: threshold signature check failed "
                    f"(need >= {self.signer.m} valid signatures)")
            prev_root = rec["epoch_root"].lower()
        return True, f"chain valid: {len(records)} epoch(s) verified"


# ---------------------------------------------------------------------------
# Publisher: local stand-in for S3 Object Lock
# ---------------------------------------------------------------------------

class AnchorPublisher:
    """Fan-out for anchored epoch records.

    ``publish(epoch_record)`` writes the record to the local provider dir
    (``<base_dir>/<provider>/epochs.jsonl``). ``publish_to_provider`` is
    the hook a real S3 Object Lock implementation plugs into — same
    interface, same record shape — without this module ever attempting a
    real AWS call. Local files are NOT Object Lock: they are a stand-in
    for interface parity, not for immutability guarantees.
    """

    def __init__(self, base_dir: str, default_provider: str = "local"):
        if not isinstance(base_dir, (str, os.PathLike)) \
                or not str(base_dir):
            raise TypeError("base_dir must be a non-empty path")
        self.base_dir = str(base_dir)
        self.default_provider = self._provider_name(default_provider)

    @staticmethod
    def _provider_name(provider_name) -> str:
        # One safe component: "C:evil" is drive-relative on
        # Windows, "CON" a device, trailing dot/space a
        # different dir than named (journal4a).
        if not isinstance(provider_name, str) or not provider_name \
                or provider_name in (".", "..") \
                or any(c in provider_name for c in '/\\:<>|?*') \
                or any(ord(c) < 32 for c in provider_name) \
                or provider_name != provider_name.rstrip(". "):
            raise ValueError(
                f"invalid provider name: {provider_name!r}")
        validate_state_path(provider_name, what="provider name")
        return provider_name

    def publish_to_provider(self, provider_name: str, record: dict) -> str:
        provider_name = self._provider_name(provider_name)
        if not isinstance(record, dict):
            raise TypeError("epoch record must be a dict")
        # An empty/garbage record published as a successful
        # epoch (journal5a): require the epoch identity fields.
        if type(record.get("anchor_seq")) is not int \
                or record["anchor_seq"] < 1:
            raise ValueError(
                "epoch record needs anchor_seq exact int >= 1")
        _hex64(record.get("epoch_root"), "epoch_root")
        # Strict JSON, str keys: a NaN record published as a
        # bare NaN token no strict reader can load, and
        # {1:..,"1":..} aliased to one key (journal4a).
        def check_keys(value):
            seen: set[int] = set()
            stack = [(value, 0)]
            while stack:
                node, depth = stack.pop()
                if depth > 64:
                    raise TypeError("epoch record nesting too deep")
                if id(node) in seen:
                    continue
                if isinstance(node, dict):
                    seen.add(id(node))
                    for key, sub in dict.items(node):
                        if type(key) is not str:
                            raise TypeError(
                                "epoch record keys must be exact str")
                        stack.append((sub, depth + 1))
                elif isinstance(node, (list, tuple)):
                    seen.add(id(node))
                    stack.extend(
                        (sub, depth + 1) for sub in node)

        check_keys(record)
        line = json.dumps(record, allow_nan=False)
        out_dir = os.path.join(self.base_dir, provider_name)
        # A pre-planted symlinked provider dir/file writes
        # outside the publisher base (journal4a, scratch-probed).
        if os.path.islink(out_dir):
            raise ValueError(
                f"provider dir is a symlink: {out_dir}")
        os.makedirs(out_dir, exist_ok=True)
        if os.path.islink(out_dir):
            raise ValueError(
                f"provider dir is a symlink: {out_dir}")
        path = os.path.join(out_dir, "epochs.jsonl")
        if os.path.islink(path):
            raise ValueError(f"epochs file is a symlink: {path}")
        if os.path.exists(path) and not stat.S_ISREG(
                os.stat(path).st_mode):
            raise ValueError(
                f"epochs file is not a regular file: {path}")
        prefix = ""
        existed = os.path.exists(path)
        if existed and os.path.getsize(path) > 0:
            with open(path, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    prefix = "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(prefix + line + "\n")
            f.flush()
            os.fsync(f.fileno())
        if not existed:
            fsync_dir(out_dir)
        return path

    def publish(self, epoch_record: dict) -> str:
        """Publish one epoch record to the default provider. Returns path."""
        return self.publish_to_provider(self.default_provider, epoch_record)
