"""Deterministic runtime: binds journal + snapshot + replication +
reconciliation into the REPLAY -> RECONCILING -> LIVE lifecycle.

This is the bridge the live MT5 runner uses.  The runner keeps its
existing TradeJournal (human-readable JSONL audit) AND writes every
decision-critical frame to the deterministic journal (binary chained,
fenced, idempotent).  The deterministic journal is the authority for
seq / chain / fencing / idempotency; the legacy journal is the audit
view.  Dual-write failures never break the live loop: the legacy
path continues and the failure is noted.

Fencing secret: loaded from GS_ENGINE_SECRET, else from
<data_dir>/.engine_secret (0600, created once).  Changing the secret
after frames exist makes old frames fail validation on a fresh
authority, so the file is created once and never rotated by code.
Single-node default: cluster_size=1, leader is this node.  Multi-node
quorum uses the same Leader class with real follower acks.

Journal anchoring (live/anchor.py, wired here): every
``ANCHOR_EPOCH_FRAMES`` committed frames form one Merkle epoch —
one leaf per frame binding (seq, chain head, epoch timestamp) —
threshold-signed (simulated M-of-N, seed derived from the engine
secret so the signatures are not forgeable from the public default)
and appended to ``<data_dir>/anchors.jsonl``, then fanned out to
the local publisher stand-in under ``<data_dir>/anchor_publish/``.
The remainder is anchored on begin_live and on snapshot.  This is
the one integrity mechanism over the journal chain: leaves bind the
chain heads the journal already computes, no parallel payload hash.
Anchoring NEVER blocks or corrupts trading: it runs after the frame
is fsynced, every failure is caught, counted and named in
:meth:`status` (and journaled by the runner), and a broken anchor
chain HALTS further anchoring — appending onto a tampered chain
would launder it — while journal appends continue untouched.
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from ..live.anchor import (AnchorPublisher, AnchorStore, ThresholdSigner,
                           leaf_hash)
from .journal import (DeterministicJournal, FencedAuthority,
                      IdempotencyConflict, payload_hash)
from .reconciliation import Reconciler
from .replication import Leader
from .snapshot import SnapshotStore

#: Committed journal frames per anchored epoch.  Decision-critical
#: frames only reach this journal, so 128 frames is a small,
#: bounded unanchored tail; begin_live/snapshot anchor the rest.
ANCHOR_EPOCH_FRAMES = 128


def load_or_create_secret(path: str | Path) -> bytes:
    path = Path(path)
    env = os.environ.get("GS_ENGINE_SECRET", "")
    # A whitespace-only env secret is no secret: fencing with
    # b"   " is fencing with a public value.
    if env and env.strip():
        return env.encode()
    if path.exists():
        existing = path.read_bytes()
        if existing.strip():
            return existing
        # An empty/whitespace secret file (torn create, editor
        # truncation) must not fence with b"" forever:
        # regenerate below and overwrite it.
    secret = secrets.token_hex(32).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(secret)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return secret


class DeterministicRuntime:
    """REPLAY -> RECONCILING -> LIVE over the deterministic journal."""

    def __init__(self, data_dir: str | Path, *, node_id: str = "goldenswing-1",
                 epoch: int = 1, term: int = 1, cluster_size: int = 1,
                 secret: bytes | None = None,
                 anchor_epoch_frames: int = ANCHOR_EPOCH_FRAMES):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.node_id = node_id
        self.secret = secret if secret is not None else \
            load_or_create_secret(self.data_dir / ".engine_secret")
        self.authority = FencedAuthority(epoch=epoch, term=term,
                                         leader_id=node_id, token_version=1,
                                         secret=self.secret)
        self.journal = DeterministicJournal(
            str(self.data_dir / "deterministic.gsj"), self.authority)
        self.snapshots = SnapshotStore(self.data_dir / "deterministic_snapshots")
        self.reconciler = Reconciler()
        self.leader = Leader(node_id=node_id, cluster_size=cluster_size,
                             term=term, epoch=epoch, head=self.journal.head)
        for frame in self.journal.frames():
            self.leader.record_chain(frame["seq"], frame["chain"].hex())
            self.leader.record_term(frame["seq"], frame["term"])
        self.phase = "REPLAY"
        self._replayed = 0
        # ------------------------------------------------ anchoring
        self.anchor_epoch_frames = max(1, int(anchor_epoch_frames))
        self.anchor_store = AnchorStore(
            str(self.data_dir / "anchors.jsonl"),
            signer=ThresholdSigner(seed=b"gs-anchor|" + self.secret))
        self.anchor_publisher = AnchorPublisher(
            str(self.data_dir / "anchor_publish"))
        #: Journal seq anchored through (0 = nothing anchored yet).
        self._anchored_through = 0
        self._anchor_epochs = 0
        self._anchor_last_root: str | None = None
        #: Named anchoring failure; None = anchoring healthy.  A
        #: broken/unreadable anchor chain also sets _anchor_halted:
        #: no new epoch is ever appended onto a chain that does not
        #: verify, and the watermark is never guessed.
        self._anchor_error: str | None = None
        self._anchor_publish_error: str | None = None
        self._anchor_failures = 0
        self._anchor_halted = False
        self._load_anchor_state()

    # ---------------------------------------------------------- anchoring
    def _load_anchor_state(self) -> None:
        """Verify the anchor log against the journal at startup.

        Full check: chain structure + threshold signatures
        (verify_chain), then every epoch's leaves recomputed from
        the journal frames its signed range claims.  Any break
        halts anchoring and is named; the journal itself is never
        touched here.
        """
        try:
            ok, reason = self.anchor_store.verify_chain()
            records = self.anchor_store.records() if ok else []
        except Exception as exc:  # noqa: BLE001 - named, never raised
            ok, reason, records = False, f"anchor log unreadable: {exc}", []
        if not ok:
            self._anchor_halted = True
            self._anchor_error = f"anchor chain broken — {reason}"
            self._anchor_failures += 1
            return
        frames = {f["seq"]: f for f in self.journal.frames()}
        for rec in records:
            lo, hi = rec.get("journal_from"), rec.get("journal_to")
            if lo is None or hi is None:
                continue  # pre-wiring epoch: chain-verified only
            if int(hi) > self.journal.head or int(lo) < 1 or int(lo) > int(hi):
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} claims journal "
                    f"{lo}-{hi} but journal head is {self.journal.head}")
                self._anchor_failures += 1
                return
            expect = [leaf_hash(seq, frames[seq]["chain"].hex(),
                                str(rec["timestamp"]))
                      for seq in range(int(lo), int(hi) + 1)]
            if expect != list(rec.get("leaves") or []):
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} leaves do not "
                    f"match journal frames {lo}-{hi} — journal or anchor "
                    f"log was altered after anchoring")
                self._anchor_failures += 1
                return
            self._anchored_through = int(hi)
        self._anchor_epochs = len(records)
        if records:
            self._anchor_last_root = str(records[-1].get("epoch_root"))

    def anchor_pending(self, *, force: bool = False) -> int:
        """Anchor committed frames in epochs.  Returns epochs written.

        Anchors while at least one full epoch is pending, or every
        pending frame when ``force`` (begin_live / snapshot).  Never
        raises: a failure is counted, named in status, and the
        watermark stays where it was so the next call retries the
        same frames — trading and the journal are unaffected.
        """
        if self._anchor_halted:
            return 0
        written = 0
        try:
            while True:
                pending = self.journal.head - self._anchored_through
                if pending <= 0:
                    break
                if pending < self.anchor_epoch_frames and not force:
                    break
                take = min(pending, self.anchor_epoch_frames)
                lo = self._anchored_through + 1
                hi = lo + take - 1
                ts = datetime.now(timezone.utc).isoformat()
                # Frames are seq-contiguous from 1 (journal-enforced),
                # so the epoch's frames are a slice, not a full scan —
                # anchoring a large backlog stays linear.
                epoch_frames = self.journal.frames()[lo - 1:hi]
                if [f["seq"] for f in epoch_frames] != list(range(lo, hi + 1)):
                    raise RuntimeError(
                        f"journal frames {lo}-{hi} not contiguous")
                leaves = [leaf_hash(f["seq"], f["chain"].hex(), ts)
                          for f in epoch_frames]
                record = self.anchor_store.append_epoch(
                    leaves, timestamp=ts, journal_from=lo, journal_to=hi)
                self._anchored_through = hi
                self._anchor_epochs += 1
                self._anchor_last_root = str(record["epoch_root"])
                self._anchor_error = None
                written += 1
                try:
                    self.anchor_publisher.publish(record)
                    self._anchor_publish_error = None
                except Exception as exc:  # noqa: BLE001 - named below
                    # The epoch IS anchored in the log (the authority);
                    # only the fan-out copy failed.  Named, not hidden,
                    # and it does not stop later epochs.
                    self._anchor_publish_error = (
                        f"anchor epoch {record['anchor_seq']} publish "
                        f"failed: {exc}")
                    self._anchor_failures += 1
        except Exception as exc:  # noqa: BLE001 - anchoring never blocks
            self._anchor_error = f"anchoring failed: {exc}"
            self._anchor_failures += 1
        return written

    def anchor_status(self) -> dict:
        """Plain-words anchor state, verdict first."""
        pending = max(0, self.journal.head - self._anchored_through)
        if self._anchor_halted:
            verdict = ("ANCHORING HALTED — anchor chain does not verify; "
                       "journal keeps trading, nothing new is anchored")
        elif self._anchor_error:
            verdict = "ANCHORING FAILING — journal keeps trading"
        elif self._anchor_epochs == 0:
            verdict = "not anchored yet — no epoch written"
        elif pending:
            verdict = (f"anchored through journal seq "
                       f"{self._anchored_through}, {pending} frame(s) "
                       f"waiting for the next epoch")
        else:
            verdict = (f"anchored — journal fully covered through seq "
                       f"{self._anchored_through}")
        return {
            "verdict": verdict,
            "epochs": self._anchor_epochs,
            "anchored_through": self._anchored_through,
            "pending_frames": pending,
            "epoch_frames": self.anchor_epoch_frames,
            "last_epoch_root": (self._anchor_last_root or "")[:16] or None,
            "halted": self._anchor_halted,
            "error": self._anchor_error,
            "publish_error": self._anchor_publish_error,
            "failures": self._anchor_failures,
            # Honest trust shape: simulated M-of-N on this one node,
            # local publisher stand-in — not distributed trust, not
            # Object Lock.
            "trust": "simulated 2-of-3 threshold on this node; "
                     "local publish copy only",
        }

    # ---------------------------------------------------------- helpers
    def _token(self) -> str:
        return self.authority.token()

    def _append(self, data: dict, *, idempotency_key: str | None = None) -> dict:
        meta = self.journal.append(
            epoch=self.authority.epoch, term=self.authority.term,
            leader_id=self.node_id, token_version=self.authority.token_version,
            token=self._token(), data=data, idempotency_key=idempotency_key)
        self.leader.head = meta["seq"]
        self.leader.record_chain(meta["seq"], meta["chain"].hex())
        self.leader.record_term(meta["seq"], meta["term"])
        # Single-node: commit advances to head once the frame is fsynced.
        if self.leader.cluster_size <= 1:
            self.leader.commit_index = meta["seq"]
        # Anchor full epochs of committed frames.  Runs after the
        # frame is durable and never raises (see anchor_pending), so
        # an anchoring failure can neither lose nor block this frame.
        self.anchor_pending()
        return meta

    # ---------------------------------------------------------- lifecycle
    def replay(self) -> dict:
        """REPLAY: re-read committed frames with effects suppressed.

        The journal already verified the chain on load.  Replay here
        counts frames and restores leader state; no broker calls.
        """
        self._replayed = len(self.journal.frames())
        self.phase = "RECONCILING"
        self.reconciler.phase = "RECONCILING"
        return {"phase": self.phase, "replayed_frames": self._replayed,
                "head": self.journal.head,
                "head_chain": self.journal.head_chain_hex}

    def reconcile(self, broker_query=None) -> dict:
        """RECONCILING: reconcile unresolved outbox via broker truth."""
        if broker_query is not None:
            outcomes = self.reconciler.reconcile_all(broker_query)
        else:
            outcomes = []
        completed = self.reconciler.try_complete()
        if completed:
            self._append({"type": "reconciliation_complete",
                          "head": self.journal.head})
            self.phase = "LIVE"
        else:
            self.phase = "RECONCILING"
        return {"phase": self.phase, "outcomes": outcomes,
                "reconciliation_complete": completed,
                "unresolved": len(self.reconciler.unresolved())}

    def begin_live(self, broker_query=None) -> dict:
        """REPLAY -> RECONCILING -> LIVE (no-op reconcile when empty)."""
        replayed = self.replay()
        result = self.reconcile(broker_query)
        # Anchor the whole backlog (including any pre-wiring journal
        # history) once live, remainder included.
        self.anchor_pending(force=True)
        return {**replayed, **result, "anchor": self.anchor_status()}

    # ---------------------------------------------------------- intents
    def submit_intent(self, key: str, data: dict) -> dict:
        """Journal-first order intent. Returns {action, seq?, ...}."""
        # Journal stores the wrapped frame {"type": "order_intent",
        # "data": data}, so the idempotency hash must be over the
        # same wrapped payload the journal will store.
        wrapped = {"type": "order_intent", "data": data}
        try:
            action, rec = self.journal.check_idempotency(
                key, payload_hash(wrapped))
        except IdempotencyConflict as exc:
            return {"action": "conflict", "key": key,
                    "committed_seq": exc.committed_seq}
        if action == "replay":
            return {"action": "replay", "key": key,
                    "committed_seq": rec["seq"]}
        meta = self._append({"type": "order_intent", "data": data},
                            idempotency_key=key)
        self.reconciler.submit(key, data)
        return {"action": "new", "key": key, "seq": meta["seq"]}

    def journal_event(self, kind: str, data: dict,
                      *, idempotency_key: str | None = None) -> dict | None:
        """Journal a decision-critical event. Returns meta or None on
        fencing/idempotency rejection (caller falls back to legacy)."""
        try:
            return self._append({"type": kind, "data": data},
                                idempotency_key=idempotency_key)
        except Exception:
            return None

    def mark_unconfirmed(self, key: str) -> None:
        self.reconciler.mark_unconfirmed(key)

    def snapshot(self) -> dict:
        """Write a snapshot of head state (pages = one JSON page).

        A snapshot is a checkpoint: anchor every pending frame first
        so the snapshot head is covered by an epoch.
        """
        self.anchor_pending(force=True)
        import json as _json
        payload = _json.dumps(
            {"head": self.journal.head,
             "head_chain": self.journal.head_chain_hex,
             "phase": self.phase}, sort_keys=True).encode()
        page = payload + b"\x00" * (4096 - len(payload) % 4096) \
            if len(payload) % 4096 else payload
        pages = [page[i:i + 4096] for i in range(0, len(page), 4096)]
        manifest = self.snapshots.write_snapshot(
            self.journal.head,
            bytes.fromhex(self.journal.head_chain_hex)
            if self.journal.head else b"\x00" * 32, pages)
        return {"watermark": self.journal.head, "manifest": manifest}

    def status(self) -> dict:
        return {"phase": self.phase, "head": self.journal.head,
                "head_chain": self.journal.head_chain_hex[:16],
                "commit_index": self.leader.commit_index,
                "unresolved": len(self.reconciler.unresolved()),
                "holding": len(self.reconciler.holding),
                "anchor": self.anchor_status()}
