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
import re
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

from ..live.anchor import (AnchorPublisher, AnchorStore, ThresholdSigner,
                           leaf_hash)
from ..state_io import validate_state_path
from .journal import (DeterministicJournal, FencedAuthority,
                      IdempotencyConflict, payload_hash)
from .reconciliation import Reconciler
from .replication import Leader
from .snapshot import SnapshotStore

#: Committed journal frames per anchored epoch.  Decision-critical
#: frames only reach this journal, so 128 frames is a small,
#: bounded unanchored tail; begin_live/snapshot anchor the rest.
ANCHOR_EPOCH_FRAMES = 128

_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _pinned_absolute(path) -> Path:
    """Pin a relative path absolute at config time (config4c)
    without mangling a Windows-drive/UNC shape on a POSIX
    host (Path.absolute() would prepend the cwd to C:\\...)."""
    text = str(path)
    if re.match(r"^[A-Za-z]:[\\/]", text) \
            or text.startswith("\\\\"):
        return Path(text)
    return Path(text).absolute()


def _exact_int_in(value, name: str, lo: int, hi: int) -> int:
    """Exact-int constructor arg in [lo, hi] (config4c): bool /
    float / str / NaN coercions read as authority the caller never
    exactly granted (cluster_size=True was single-node quorum,
    anchor_epoch_frames=2.9 truncated), and a huge int is a
    quorum/epoch that can never complete."""
    # Exact int only (config5c): a lying int subclass carried
    # cluster_size=999 past the quorum bound.
    if type(value) is not int:
        raise TypeError(
            f"{name} must be an exact int, got "
            f"{type(value).__name__}")
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}], "
                         f"got {value}")
    return value


def _checked_data_dir(data_dir) -> Path:
    """Deterministic data dir, refused BEFORE any side effect
    (config4c): \"\" resolved to the cwd and journaled there, a
    reserved/ADS name writes to a device / alternate stream on
    the MT5 box, bytes/int crashed unnamed inside Path().  A
    relative dir is pinned absolute at construction so a later
    cwd change cannot move the journal."""
    # Snapshot path text ONCE (config5c flip PathLike showed
    # one dir to validation and another to the journal).
    if type(data_dir) is str:
        raw = data_dir
    elif isinstance(data_dir, os.PathLike) and not isinstance(
            data_dir, (bytes, bytearray)):
        raw = os.fspath(data_dir)
        if type(raw) is not str:
            raise TypeError("data_dir must be a path")
    else:
        raise TypeError(
            f"data_dir must be a path, got "
            f"{type(data_dir).__name__}")
    if not raw.strip():
        raise ValueError("data_dir is empty")
    checked = validate_state_path(
        raw, what="deterministic data_dir", allow_dir=True)
    pinned = _pinned_absolute(checked)
    # An existing file/FIFO/device squatting on the data_dir
    # refused named BEFORE mkdir/secret side effects (config5c:
    # mkdir raised unnamed, a FIFO journal dir hung startup).
    try:
        mode = os.lstat(pinned).st_mode
    except FileNotFoundError:
        mode = None
    except OSError:
        mode = None
    if mode is not None and not stat.S_ISDIR(mode) \
            and not stat.S_ISLNK(mode):
        raise ValueError(
            f"data_dir {pinned} exists and is not a directory")
    if mode is not None and stat.S_ISLNK(mode) \
            and not pinned.is_dir():
        raise ValueError(
            f"data_dir {pinned} is a symlink to a non-directory")
    return pinned


def load_or_create_secret(path: str | Path) -> bytes:
    if type(path) is str:
        raw = path
    elif isinstance(path, os.PathLike) and not isinstance(
            path, (bytes, bytearray)):
        raw = os.fspath(path)
        if type(raw) is not str:
            raise TypeError("secret path must be a path")
    else:
        raise TypeError(
            f"secret path must be a path, got "
            f"{type(path).__name__}")
    path = _pinned_absolute(validate_state_path(
        raw, what="engine secret path"))
    # Stored rows only (config6b): a lying environ dict
    # subclass fenced with an attacker's secret over the
    # stored one, and a non-str value crashed startup on
    # .strip().  Junk env is absent — the file secret stands.
    _environ = os.environ
    if isinstance(_environ, dict):
        env = dict.get(_environ, "GS_ENGINE_SECRET", "")
    elif type(_environ).__name__ == "_Environ":
        env = _environ.get("GS_ENGINE_SECRET", "")
    else:
        env = ""
    if isinstance(env, str):
        env = str.__str__(env)
    # A whitespace-only env secret is no secret: fencing with
    # b"   " is fencing with a public value.  Surrounding
    # whitespace is stripped so the env and file spellings of the
    # same secret fence identically.
    if isinstance(env, str) and env.strip():
        return env.strip().encode("utf-8")
    if path.is_symlink():
        # Writing/chmodding through a symlink truncates and
        # re-modes whatever it points at (config4c scratch
        # probe); a dangling link also hides the secret from
        # the path the operator inspects.  Refuse named.
        raise OSError(
            f"engine secret path {path} is a symlink — "
            f"refusing to read or write the secret through it")
    # FIFO/dir/device/hardlink secret (config5c): read_bytes
    # on a FIFO blocked startup forever; a hardlink's chmod
    # re-modes the other name's file.  Regular file or absent.
    try:
        _st = os.lstat(path)
    except FileNotFoundError:
        _st = None
    if _st is not None:
        if not stat.S_ISREG(_st.st_mode):
            raise OSError(
                f"engine secret path {path} is not a regular "
                "file — refusing to read the secret through it")
        if _st.st_nlink > 1:
            raise OSError(
                f"engine secret path {path} is hardlinked "
                f"({_st.st_nlink} names) — refusing to read or "
                "re-mode the secret through an alias")
    path.parent.mkdir(parents=True, exist_ok=True)
    for _attempt in range(50):
        try:
            existing = path.read_bytes()
        except FileNotFoundError:
            existing = None
        if existing is not None and existing.strip():
            # Tighten a loose mode (0644 from an editor/backup
            # restore) before trusting the secret.
            try:
                if path.stat().st_mode & 0o077:
                    os.chmod(path, 0o600)
            except OSError:
                pass
            return existing.strip()
        secret = secrets.token_hex(32).encode("utf-8")
        if existing is None:
            # O_EXCL create at 0600: two starters racing must not
            # each generate a secret and overwrite the other's —
            # the loser re-reads the winner's file.
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                             0o600)
            except FileExistsError:
                continue
        else:
            # Empty/whitespace file (torn create, editor
            # truncation): regenerate in place, tightening the
            # mode BEFORE the secret lands.
            fd = os.open(path, os.O_WRONLY)
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
            os.ftruncate(fd, 0)
        try:
            os.write(fd, secret)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return secret
    # The file kept appearing/disappearing under us: read whatever
    # winner is there rather than fencing with a private guess.
    existing = path.read_bytes().strip()
    if not existing:
        raise OSError(f"engine secret file {path} unreadable after races")
    return existing

class DeterministicRuntime:
    """REPLAY -> RECONCILING -> LIVE over the deterministic journal."""

    def __init__(self, data_dir: str | Path, *, node_id: str = "goldenswing-1",
                 epoch: int = 1, term: int = 1, cluster_size: int = 1,
                 secret: bytes | None = None,
                 anchor_epoch_frames: int = ANCHOR_EPOCH_FRAMES):
        # EVERY constructor arg is validated before the first
        # side effect (config4c): junk authority used to leave
        # a created dir + secret behind, cluster_size<=1
        # committed without quorum, and a whitespace/short
        # explicit secret fenced with a public value.
        self.data_dir = _checked_data_dir(data_dir)
        if type(node_id) is not str \
                or not _NODE_ID_RE.match(node_id):
            raise ValueError(
                f"node_id must be a 1-64 char token "
                f"[A-Za-z0-9._-], got {node_id!r}")
        epoch = _exact_int_in(epoch, "epoch", 1, 2 ** 63 - 1)
        term = _exact_int_in(term, "term", 1, 2 ** 63 - 1)
        cluster_size = _exact_int_in(
            cluster_size, "cluster_size", 1, 100)
        anchor_epoch_frames = _exact_int_in(
            anchor_epoch_frames, "anchor_epoch_frames",
            1, 1_000_000)
        if secret is not None:
            if isinstance(secret, bytearray):
                secret = bytes(secret)
            if not isinstance(secret, bytes) \
                    or len(secret.strip()) < 16:
                raise ValueError(
                    "secret must be bytes of at least 16 "
                    "non-whitespace bytes")
            secret = secret.strip()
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
        #: Last post-commit bookkeeping failure (frame durable,
        #: leader/reconciler state behind) — see _append.
        self._bookkeeping_error: str | None = None
        # ------------------------------------------------ anchoring
        self.anchor_epoch_frames = anchor_epoch_frames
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
        # Ranges must be CONTIGUOUS and monotonic from seq 1: a gap
        # (epoch claims 4-5 after 1-1) left frames 2-3 unanchored
        # while the watermark claimed coverage through 5, and an
        # overlap/backwards range rewound the watermark.  Either
        # halts anchoring — appending on would launder the hole.
        expect_lo = 1
        last_ts: str | None = None
        for rec in records:
            lo, hi = rec.get("journal_from"), rec.get("journal_to")
            if lo is None and hi is None:
                if expect_lo != 1:
                    self._anchor_halted = True
                    self._anchor_error = (
                        f"anchor epoch {rec.get('anchor_seq')} has no "
                        f"journal range after ranged epochs — ranges "
                        f"not contiguous/monotonic")
                    self._anchor_failures += 1
                    return
                continue  # pre-wiring epoch: chain-verified only
            if isinstance(lo, bool) or isinstance(hi, bool) \
                    or not isinstance(lo, int) \
                    or not isinstance(hi, int):
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} journal "
                    f"range {lo!r}-{hi!r} is not integer seqs")
                self._anchor_failures += 1
                return
            if lo != expect_lo:
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} claims "
                    f"journal {lo}-{hi} but contiguous coverage "
                    f"expects from {expect_lo} — gap/overlap in "
                    f"anchored ranges")
                self._anchor_failures += 1
                return
            if hi > self.journal.head or lo < 1 or lo > hi:
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} claims journal "
                    f"{lo}-{hi} but journal head is {self.journal.head}")
                self._anchor_failures += 1
                return
            if rec.get("leaf_count") != hi - lo + 1:
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} leaf_count "
                    f"{rec.get('leaf_count')!r} does not match journal "
                    f"range {lo}-{hi}")
                self._anchor_failures += 1
                return
            ts = str(rec.get("timestamp") or "")
            if last_ts is not None and ts < last_ts:
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} timestamp "
                    f"{ts} goes backwards from {last_ts}")
                self._anchor_failures += 1
                return
            last_ts = ts
            expect = [leaf_hash(seq, frames[seq]["chain"].hex(), ts)
                      for seq in range(lo, hi + 1)]
            if expect != list(rec.get("leaves") or []):
                self._anchor_halted = True
                self._anchor_error = (
                    f"anchor epoch {rec.get('anchor_seq')} leaves do not "
                    f"match journal frames {lo}-{hi} — journal or anchor "
                    f"log was altered after anchoring")
                self._anchor_failures += 1
                return
            self._anchored_through = hi
            expect_lo = hi + 1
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
        force = force is True  # "false" is truthy (config4c)
        if self._anchor_halted:
            return 0
        if self.journal.head < self._anchored_through:
            # Journal rewound below the anchored watermark:
            # monotonicity is broken, halt rather than anchor
            # new frames over a range already claimed.
            self._anchor_halted = True
            self._anchor_error = (
                f"journal head {self.journal.head} is below anchored "
                f"watermark {self._anchored_through}")
            self._anchor_failures += 1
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
        # The frame is DURABLE from here.  Bookkeeping after it
        # (leader chain/term/commit) failing must be DISTINGUISHED
        # from the append itself being rejected: returning/raising
        # as if nothing committed invites a retry that duplicates
        # or conflicts.  Name it on the meta instead.
        try:
            self.leader.head = meta["seq"]
            self.leader.record_chain(meta["seq"], meta["chain"].hex())
            self.leader.record_term(meta["seq"], meta["term"])
            # Single-node: commit advances to head once fsynced.
            if self.leader.cluster_size <= 1:
                self.leader.commit_index = meta["seq"]
        except Exception as exc:  # noqa: BLE001 - named on meta
            meta = {**meta, "bookkeeping_error":
                    f"frame {meta['seq']} committed but leader "
                    f"bookkeeping failed: {type(exc).__name__}: {exc}"}
            self._bookkeeping_error = meta["bookkeeping_error"]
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
        if broker_query is not None and not callable(broker_query):
            # A junk query with an empty outbox used to complete
            # reconciliation and go LIVE on no broker truth.
            raise TypeError(
                f"broker_query must be callable or None, got "
                f"{type(broker_query).__name__}")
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
        """REPLAY -> RECONCILING -> LIVE (no-op reconcile when empty).

        Idempotent once LIVE: a second call appends no second
        reconciliation_complete frame and does not demote the
        phase back through REPLAY."""
        if broker_query is not None and not callable(broker_query):
            raise TypeError(
                f"broker_query must be callable or None, got "
                f"{type(broker_query).__name__}")
        if self.phase == "LIVE":
            return {"phase": "LIVE", "replayed_frames": self._replayed,
                    "head": self.journal.head,
                    "head_chain": self.journal.head_chain_hex,
                    "outcomes": [], "reconciliation_complete": True,
                    "unresolved": len(self.reconciler.unresolved()),
                    "anchor": self.anchor_status()}
        replayed = self.replay()
        result = self.reconcile(broker_query)
        # Anchor the whole backlog (including any pre-wiring journal
        # history) once live, remainder included.
        self.anchor_pending(force=True)
        return {**replayed, **result, "anchor": self.anchor_status()}

    # ---------------------------------------------------------- intents
    def submit_intent(self, key: str, data: dict) -> dict:
        """Journal-first order intent. Returns {action, seq?, ...}.

        Fail-closed outside LIVE: an intent submitted in REPLAY /
        RECONCILING (e.g. after a restart, before reconciliation
        completes) is REFUSED — nothing journaled, nothing queued
        in the reconciler — rather than committed into a journal
        whose unresolved outbox has not been reconciled yet."""
        if not isinstance(key, str) or not key.strip() \
                or not isinstance(data, dict):
            # Junk identity/payload (config4c): an empty/None/
            # int key or a non-dict payload journaled a frame
            # no reconciler could ever match to an order.
            return {"action": "refused", "key": key,
                    "phase": self.phase,
                    "reason": "intent key must be a non-empty "
                              "string and data a dict — intent "
                              "not journaled"}
        if self.phase != "LIVE":
            return {"action": "refused", "key": key,
                    "phase": self.phase,
                    "reason": f"runtime is {self.phase}, not LIVE — "
                              f"intent not journaled"}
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
        result = {"action": "new", "key": key, "seq": meta["seq"]}
        if meta.get("bookkeeping_error"):
            result["bookkeeping_error"] = meta["bookkeeping_error"]
        try:
            self.reconciler.submit(key, data)
        except Exception as exc:  # noqa: BLE001 - frame is durable
            # Distinguished, not raised as a failed submit: the
            # intent IS journaled (a retry replays by key), only
            # the reconciler queue is behind.
            result["bookkeeping_error"] = (
                f"intent {key!r} journaled at seq {meta['seq']} but "
                f"reconciler bookkeeping failed: "
                f"{type(exc).__name__}: {exc}")
            self._bookkeeping_error = result["bookkeeping_error"]
        return result

    def journal_event(self, kind: str, data: dict,
                      *, idempotency_key: str | None = None) -> dict | None:
        """Journal a decision-critical event. Returns meta or None on
        fencing/idempotency rejection (caller falls back to legacy).
        A post-commit bookkeeping failure returns the meta WITH a
        ``bookkeeping_error`` key — the frame is durable, which is
        a different fact from rejection and must not read as one."""
        if not isinstance(kind, str) or not kind.strip() \
                or not isinstance(data, dict) \
                or (idempotency_key is not None
                    and (not isinstance(idempotency_key, str)
                         or not idempotency_key.strip())):
            return None  # junk frame shape: rejected, named upstream
        try:
            return self._append({"type": kind, "data": data},
                                idempotency_key=idempotency_key)
        except Exception:
            return None

    def mark_unconfirmed(self, key: str) -> None:
        if isinstance(key, str) and key.strip():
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
             "phase": self.phase}, sort_keys=True).encode("utf-8")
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
                "bookkeeping_error": self._bookkeeping_error,
                "anchor": self.anchor_status()}
