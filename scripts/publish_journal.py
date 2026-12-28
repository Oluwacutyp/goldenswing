"""Crash-journaled multi-file publish.

A publish that swaps several files (vertical bundle +
sidecar, gate verdict + basis sidecar, context map) used
to be single-transaction only while the process lived:
a crash mid-swap left a sha mismatch a validator refused
but nothing recovered. This module journals the swap so
the next run recovers deterministically:

- stage every new file + copy-backup every original,
  fsync both, then write the journal (schema, txid,
  per-file old/new sha256, staged/backup names, modes)
  and fsync journal + directory. That is the prepare
  point: before it, targets are untouched; after it,
  recovery can always finish the job one way or other.
- swap staged -> target in caller order (commit marker
  last), fsync directory, delete backups + journal.
- recovery (recover_publish): if the commit file (last
  in journal order) already carries its new sha, roll
  FORWARD (swap remaining staged files, verified by
  sha); otherwise roll BACK to the backups. Either way
  the directory ends byte-identical to the pre- or
  post-publish state, never a mix. A target carrying
  neither old nor new sha is foreign modification:
  recovery refuses by name and keeps the journal.
  Staged/backup bytes that do not match the journal sha
  likewise refuse; nothing is guessed.
- a journal already present blocks a new publish until
  recovered (publish refuses naming recovery owed), and
  readers use journal_blocks() to refuse half-published
  state instead of validating a mix.

Legacy directories without a journal are untouched by
recovery except orphan stage/backup cleanup (a crash
before the prepare point leaves only orphans; targets
were never swapped). Charge/populations unchanged:
this moves bytes, it stamps nothing.

Journal authentication (schema /3): when a key is
available (GS_PUBLISH_JOURNAL_KEY, else the terminal
identity key GS_TERMINAL_IDENTITY_KEY, domain-separated
either way; >=32 bytes or publish refuses by name --
a weak key is never silently dropped to unauthenticated)
the journal carries an HMAC-SHA256 over its canonical
body plus a key fingerprint. Recovery of an
authenticated journal requires the same key: missing,
wrong, or MAC-mismatched refuses as foreign, journal
kept. With no key available the journal is written
auth=unauthenticated_no_key, named as such in the
journal and in every recovery result -- never dressed
as authenticated. An unauthenticated (or legacy /1)
journal found while a key IS available is a downgrade:
recovery refuses unless the operator passes
allow_unauthenticated=True explicitly, named in the
result. HMAC proves key-holder authorship of the
journal, not that the publish was wise.

Directory binding (schema /3): the journal carries a
dir_binding hash of the canonical publish directory
(realpath + inode, hashed -- the path itself is
never stored), inside the MAC when authenticated. A
journal transplanted to another directory, or left in
a moved/recreated directory, mismatches and recovery
refuses by name (journal kept) unless the operator
passes allow_unbound=True explicitly (or env
GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1), named in the
result auth_mode. Migration: an authenticated /2
journal has no binding, so it is an unbound downgrade
under the same gate; an unauthenticated /2 or /1
journal was never authenticated, so it recovers named
*-unbound-legacy without the gate (binding an
unauthenticated journal is forgeable anyway; the /3
unauthenticated binding only catches accidental
transplant, never dressed as authentication).

Mixed-version exclusion: publish/recovery hold BOTH
flock on the directory fd AND flock on the legacy
.publish-journal.lock file, which is created if absent
and never unlinked (unlinking would let a newcomer
lock a fresh inode beside a live holder). An
old-version publisher holding only the legacy lock is
therefore excluded, and vice versa. The empty lock
file persisting in the publish directory is the price
of that exclusion, by design. Kernel releases both
locks on process death.

Freshness + replay (schema /4): the journal carries
issued_at/expires_at (30-day TTL) and a random nonce
inside the MAC. Recovery refuses a future-dated
(>300s skew) or expired journal by name unless the
operator passes allow_stale=True (or env
GS_PUBLISH_JOURNAL_ALLOW_STALE=1), named in the
result; journal_age_s is always reported for /4.
Legacy /1-/3 journals have no freshness fields and
recover named unfresh-legacy (migration, never
dressed as fresh). On completion (publish or
recovery) the txid hash is recorded in a bounded
seen-ledger in .publish-journal.state (last 128)
BEFORE the journal is unlinked, so a journal copied
back into the same directory afterwards is refused
as replay -- except the crash window where every
target already carries its new sha, which rolls
forward as a no-op. The state file also holds a
random dir_id folded into the /4 dir_binding, so a
recreated directory reusing path+inode still
mismatches; copying journal+state together remains
a transplant the binding cannot see, named as such.
State MAC: authenticated when a key is available;
unauthenticated state under a present key is a
downgrade gated behind allow_unauthenticated like
the journal. Threat model, honestly: replay
protection holds against journal-alone copy-back
with intact current state. It does NOT hold against
restoring an older authenticated state snapshot (no
monotonic anchor), deleting state under an operator
allow_unbound override, or copying journal+state
together. Seen entries are retained at least the
journal TTL (cap prunes only expired entries, hard
cap 4096 named when pruned). The nonce binds the
journal instance inside the MAC; the txid ledger is
the replay mechanism.

Monotonic anchor (schema /5): state schema /3
carries a monotonic seq and a hash-chain head
(head = H(prev_head, txid_hash, seq)); each /5
journal carries its seq inside the MAC. Completion
advances seq/head in state, then writes the same
{dir_id, seq, head} to .publish-journal.anchor
(MAC when a key is available, downgrade-gated like
state) BEFORE journal unlink. On load, anchor seq
ahead of state seq (state snapshot restored or
rolled back), equal seq with a different head
(forked state), or anchor present with state
missing (state deleted) refuses by name unless the
operator passes allow_rollback=True (env
GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK=1, tri-state),
named anchor_mode=*_override -- allow_unbound alone
no longer launders state deletion. Anchor behind
state (crash between state and anchor write) heals
forward, named. The in-directory anchor catches
state-only restore/deletion; restoring the whole
directory (state+anchor+journal together) is only
caught by the optional external anchor: set
GS_PUBLISH_JOURNAL_ANCHOR_PATH (or anchor_path=)
to a file outside the publish directory and the
same monotonic record is written there too, so a
whole-directory snapshot restore mismatches it.
External anchor default wiring: with no configured
path, a default sibling anchor is derived in the
publish directory's parent
(.<name>.publish-journal.<path-hash>.anchor), so
every caller (gate verdict, context maps, vertical
bundle) is externally anchored without wiring a
path, and deleting state+in-dir anchor -- or the
whole directory, recreated at the same path -- is
caught by the surviving sibling. The sibling is
named external_default_sibling, never dressed as an
operator-configured external anchor: restoring the
parent too, or deleting the sibling, remains
outside protection. A world-writable or unwritable
parent makes the default unavailable by name
(external_default_unavailable_*_in_dir_only);
explicit opt-out is anchor_path=False or
GS_PUBLISH_JOURNAL_ANCHOR_PATH=none|off, named
external_optout_in_dir_only. Legacy directories
published before default wiring (state+in-dir anchor
present and agreeing, no default sibling yet)
migrate named external_default_sibling_migration_
unverified and heal the sibling. State schema /4
and anchor schema /2 record external_anchor_seen
once an external anchor has been written, so a
post-wiring snapshot restore plus sibling deletion
refuses external_missing instead of re-migrating;
only pre-marker legacy snapshots migrate, named.
Opt-out with a surviving sibling still checks it
(ahead/fork refuses). Anchor-behind heal with
unverifiable ancestry refuses unless allow_rollback
(heal_forward_fork_unverified is a gate, not just
a name). Newly-configured external anchor migrates
named when in-dir/default anchors agree; configured
deletion after marker refuses. External anchor
writability is preflighted before staging/swap. Genesis honesty: no
state and no anchor anywhere is named
anchor_genesis_unverified -- indistinguishable from
state+anchors all deleted, never dressed as proven
first use. A persistently-set ALLOW_ROLLBACK env is
named allow_rollback_env_armed on every mode (and
*_override_env_persistent when it fires; explicit
False vetoes it, named env_vetoed). Anchor-behind
heal-forward verifies ancestry when the seen ledger
chains anchor head -> state head
(heal_forward_ancestry_verified), else remains
heal_forward_fork_unverified. Legacy /1-/4 journals
and /1-/2 state migrate named unsequenced-legacy /
seq 0.

Stale-seq policy: anchor_record_seq_check alarms
anchor_record_stale_seq by default (a legit historical
artifact in a busy directory is also stale, so alarm
fatigue is the honest default, never dressed current).
Consumers that earn freshness pass require_current=True
(or max_seq_lag=N; env GS_PUBLISH_JOURNAL_REQUIRE_
CURRENT=1 / GS_PUBLISH_JOURNAL_MAX_SEQ_LAG=<digits>,
tri-state: explicit wins, explicit False vetoes env
named, junk env/param refuses fail-closed) and stale,
legacy, pre-only, unknown-current, and ancestry-
unverified records then refuse by name with seq_lag.
Fit fresh_gate requires current explicitly. Reader
reads are dir_fd-pinned (reader_read) under the reader
lock, so rename+replace cannot swap bytes mid-read;
recheck refuses a replaced name, and rename-back to
the same inode is the same directory, named residual.

Path-race narrowing: locked file operations
(stage/backup/journal/target read, write, replace,
unlink) are dir_fd-relative (openat-style), so they
act in the locked directory inode even if the path
is renamed mid-operation; per-swap identity checks
still refuse a renamed/replaced path by name. The
remaining race is the check-to-op window on the
path name itself, not on file placement.

Restore witness + prune checkpoints: an opt-in
witness anchor (GS_PUBLISH_JOURNAL_WITNESS_DIR=<abs
dir outside the publish parent>, or
GS_PUBLISH_JOURNAL_WITNESS=1 for the XDG state dir)
mirrors the monotonic anchor per dir_id outside the
restored tree, so whole dir+parent restore mismatches
it (restore_scope=witness_external, clean only;
shared/weak/missing-after-marker/unconfigured-after-
marker named unprotected, never dressed). Default
sibling alone still reads current under dir+parent
restore, named; fit/require_external earn only under
operator-configured external or clean witness scope.
Seen-ledger pruning folds dropped entries into
checkpoint segments {upto_seq, head, count,
name_hashes union-or-null}: stream lag stays
decidable across a prune (segment overlap counts
stale, disjoint union + kept entries can read
current), and ancestry verifies at a checkpoint
boundary head chaining to current; other pruned
ancestry remains unverified and armed policy still
refuses fail-closed. Armed stale policy never earns
current/within-lag on unauthenticated stream
identity. Sandwich re-read pins file identity
(dev/ino/size/mtime/ctime): byte-identical restore
via rewrite/rename drifts identity and refuses;
same-inode restore preserving every timestamp is
the remaining indistinguishable case, named.
Ancestor bound: even clean external/witness scope
protects dir+parent only -- a configured anchor or
witness under a restored ancestor (grandparent/home
tree) is restored with it. restore_scope_bound names
that bound on every status/info, never whole-tree.
Bloom replay proof is probable-only once exact
entries merge-drop: bloom-only hits refuse by name
(txid_bloom_probable_replay), never dressed exact
already-seen; status carries the FP estimate. A
probable journal brick repairs only via
GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR=<HMAC
repair token bound to dir/txid/seq/head> with a
journal key, MAC-valid journal/state, no allow_*
override, and
all-new/all-old targets (mixed refuses); repair
records the txid exact, named, never unauthenticated.
Ancestor placement: restore_ancestor_placement is
earned only when the agreeing HMAC configured/
witness anchor sits root-separated AND on a
different device AND different mount source
(mountinfo; tmpfs/ramfs/nfs/fuse candidate stays
disclosure-only -- different-device is not a
restore-domain proof, coordinated snapshots named);
same-tree/same-device stays disclosure-only.
Placement-at-seq stamp (state/6 + anchor/4 required
fields; old writer refuses): first earned geometry
stamps ancestor_placement_at_seq + loc hash, and
only records with publish_seq greater than the stamp
earn under require_ancestor_bound/fit -- copying an
anchor to a different device earns nothing
retroactively. Weakening restamps on re-earn.
Bloom repair receipts persist in state/6 (hashes in
anchor/4): a consumed repair token re-presented is
named already-receipted, never a fresh repair.
require_ancestor_bound (param or
GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_BOUND=1)
refuses disclosure-only/unauthenticated placement.
Witness6: earned geometry additionally requires
disjoint parent block devices (sysfs partition/
slave identity; same-disk partitions with distinct
attested labels stay disclosure), statfs f_type
magic matching the mountinfo fstype on both sides
(fake/bind /proc mismatch stays disclosure), and
structured distinct attestation labels; attestation
remains operator attestation, never restore-domain
proof (coordinated snapshots named). Repair
tombstones are searchable (state/7 + anchor/5
bloom_repair_tombstone_keys, HMAC-anchor union
only) so a pruned receipt still retires
already-receipted idempotently, and the 320-repair
capacity refuses by name instead of silently
dropping the oldest tombstone/hash. Witness7: repair epoch rotation (state/8 +
anchor/6 required repair_epoch/epoch_anchor/
chain_base/chain_hashes; old writer refuses).
Capacity is per-epoch: rotation only via HMAC
token bound dir/epoch/head/count/keys-hash under
the publish lock, archiving keys/hashes/tombstones
into the epoch anchor hash; pre-epoch state vs
HMAC post-epoch anchor refuses rollback (explicit
allow_rollback adopts the anchor epoch, named).
No-key rotation refuses -- unauthenticated epoch
rollover would launder tombstone erasure. Repair
chain recomputes at load from chain_base over
ordered receipt hashes (head v2 binds receipt
hash/epoch/count); legacy base named unverified.
Geometry: btrfs anonymous st_dev resolves parents
via mount source device + sysfs member devices
(multi-device union; unverifiable stays disclosure),
zfs dataset source stays disclosure (vdevs
unverified), attestation labels must embed the
disk serial/WWN hash prefix when sysfs exposes it
(fake sysfs still named, attestation not proof).
Reader identity is one fd statx (AT_EMPTY_PATH)
instead of stat+statx splice. Pre-/7 pruned keys
remain underivable, surfaced in status. Witness8:
both-sides serial unavailable no longer earns by
default (disclosure named); explicit
GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_UNAVAILABLE_
ATTESTED=1 earns attested-only placement whose
strength is surfaced in status/generation and
consumed by require_ancestor_bound (fit still
refuses attested-only); junk env disclosure.
Pre-epoch HMAC anchor after rotation refuses
publish/status (offline fork/restored anchor;
allow_rollback override named migration-
unverified), and same-epoch chain counts below
the chain base are incomparable-refused instead
of silently unioned. Legacy-base/pre-/7 markers
alarm in mode and block require_external/
require_ancestor earning until rotation archives
them. Coordinated state+anchor snapshot token
replay and identical-copy/same-tick/post-final
windows remain named in status, not closed --
external append-only witness owed. Splice-
fallback reader identity strength is named
stat_splice_fallback, never dressed btime.
Witness9: opt-in external append-only witness log
(GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH=<abs file
outside the publish parent>; state/9 + anchor/7
required append_witness_seen/migration stamp, old
writer refuses). Every anchor write appends a
hash-chained, MAC-when-keyed entry {dir_id hash,
seq, head, repair epoch/count/head} under a log
flock + fsync before journal unlink; status/publish/
reader guard verify the whole chain and refuse when
the log tail for this dir is ahead of or forked from
state (coordinated state+anchor snapshot restore /
token replay), which allow_rollback does not
override. Unconfigured stays named owed;
unconfigured-after-seen and first-wiring-after-
completions (migration stamp, never retroactive)
are named; unauthenticated log is forgeable named,
never proof. GS_PUBLISH_JOURNAL_REQUIRE_APPEND_
WITNESS=1 makes seq-check earning require a
configured-current-keyed log past the migration
stamp. Log truncation to a valid prefix plus
snapshot restore, deleting state+anchors (new
dir_id orphans log entries; log deletion not
needed), and a lying pinned server remain named,
not closed. Shared log: MACs verified for own-dir
entries, chain hash binds other dirs (different
keys may share).
Witness11: state/11 + anchor/9 sticky receipt/
legacy markers; witness10: state/10 + anchor/8 required append
checkpoint (lag-one whole-log entries+tail hash)
and domain; append entry/2 binds dir loc hash +
domain (old writer refuses /2). Truncating the log
below the checkpoint or rewriting its prefix
blocks instead of behind-healing (removing only
the final entry remains behind-heal named;
coordinated restore+truncate to checkpoint named).
Identity reset at the same publish path (different
dir_id in log at this loc) blocks; legacy /1
entries carry no loc (named). Append domain earned
only via placement geometry, else disclosure
naming; REQUIRE_APPEND_DOMAIN=1 seq-check gate
consumes it (attestation not proof). Pre-/7
underivable keys refuse require_append earning
until rotation. Identical-copy/post-final windows
named in status/generation/seq-check info.
Witness11: opt-in append receipt mirror
(GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH, second
location outside publish parent, MAC'd whole-log
entries+tail+seq/head): coordinated restore+
truncate must also restore the receipt or blocks;
REQUIRE_APPEND_RECEIPT=1 gate consumes current-
keyed receipt post its seq stamp (geometry-earned
domain naming only, attestation not proof).
Whole-log checkpoint -- after a
successful append, state+anchors are rewritten
with checkpoint = whole log incl. the new entry,
so removing the final entry blocks instead of
behind-healing (crash between append and rewrite
leaves the lag checkpoint, healed next write,
named). Append entry/3 binds the legacy /1 prefix
(count+hash of /1 lines before it); rewriting or
truncating that prefix blocks thereafter (reset
against a /1-only log before any /3 remains
migration-stamped, named). Coordinated restore of
state+anchors+log to a checkpoint, attestation
without an independent failure domain, pre-/7
until rotation, and identical/same-tick/post-final
windows remain named, not closed.
Witness28: scope/domain diagnostics (restore
scope/bound, ancestor placement/attestation,
append witness/domain, append receipt/domain)
carry adjacent trust naming on every return;
missing/junk named, never dressed by
keyed/opt-in trust; subclass values unknown.
Witness27: bool/enum diagnostics (checkpoint
exact, rotation due, markers present, legacy
loc, migration window, tombstone keys, repair
chain, coordinated replay) carry adjacent trust
naming on every return; missing/junk named,
never dressed by keyed/opt-in trust.
Witness26: at_seq stamps, receipt writes/chain
and bloom estimate carry adjacent trust naming
on every return; missing/junk named, junk bloom
reads unknown on early returns too.
Witness25: witness/receipt numeric diagnostics
(anchored lag/head hash/writes anchored,
checkpoint/log entries, legacy bound entries)
carry adjacent trust naming on every return;
missing/junk values named, never dressed by
keyed/opt-in trust; junk/blocked void all.
Witness23: numeric lag/current-seq diagnostics
(seq_lag, stream_seq_lag, current_seq/head) are
status-asserted; seq_lag_trust/current_seq_trust
name their trust on every return, never clean
numbers without earning generation.
Witness20: assuring status-asserted info
(checkpoint_exact, pre7_rotation_due=False,
legacy_loc clean, migration-window clean,
markers_present, pre7 tombstone clean,
checkpoint-segment ancestry) downgrades to
unknown/named when generation does not earn;
current_alarms carries explicit trust naming.
Witness21: at_seq stamps and receipt rollback
window read unknown when generation does not
earn; gates read raw stamps, specificity kept.
Witness19: clean current/stale naming earns only
authenticated + HMAC-keyed generation; caller
authenticated=True over unkeyed/forged status
names current_unauthenticated (generation_
unverified when it does not verify), info
status_info_trust names the trust, and earning-
looking bound/placement/attestation/append
values downgrade when generation does not earn
(keyed, or unkeyed under named opt-in).
Witness18: armed/require gates (require_current/
max_seq_lag, require_external/ancestor, require
append/domain/receipt) earn only on HMAC-keyed
status_generation: unkeyed consistency (genuine or
sha-recompute fabricated) refuses under every
require gate unless the operator explicitly opts
in GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES=1
(named in info, junk fail-closed). Alarm-only
unkeyed stays current_unauthenticated, never
dressed clean. Witness17: status_generation is HMAC-keyed
when a journal key is present
(status_generation_auth=hmac-sha256; sha
recompute forgery / unkeyed downgrade never
verify, refuse under armed/require gates, and
name *_generation_unverified alarm-only);
unkeyed status stays consistency-only, named;
junk-key blocked docs never verify.
Witness16: armed stale policy (require_current/
max_seq_lag, param or env) gates status_generation
like require_external/ancestor/append: fabricated/
edited status with stale/absent generation never
earns freshness (recompute forgery named,
consistency not authenticity); alarm-only
policy stays named not gated (verified exposed).
Witness15: status_generation covers alarms +
status_generation_window and the exact status
key set (extra/missing/edited-alarms status
fails generation); seq-check verifies generation
under require_external/ancestor too, not only
require_append (fabricated
status never earns ext/ancestor/append gates;
recompute
forgery named, consistency not authenticity).
Witness14: receipt writes jump >anchored+1
blocks every branch (crash lag is at most +1);
pre-anchor migration window named in status;
status_generation covers anchored lag +
migration window and seq-check verifies it
under require gates (field binding/consistency,
not authenticity -- a forger can recompute).
Witness13: state/12 + anchor/10 anchor receipt
writes/head (receipt-only rollback/fork//1
downgrade after anchoring blocks; skip-current
receipt rewrite; coordinated restore incl.
receipt + attestation without independent domain
+ legacy /1 loc + pre-/7 + identical windows
remain named). Witness12: receipt env may name
a directory
(trailing slash or existing dir): the receipt file
is derived per publish location
(append-receipt-<dir-loc-hash>.json), so one
receipt directory serves many publish dirs without
alternating foreign-binding blocks; identity reset
at the same location reuses the same derived file
and still blocks. Receipt schema /2 chains
prev_receipt_hash + monotonic writes (writer
increments only over a valid own receipt; /1 is
migration input, upgraded on next write, and
REQUIRE_APPEND_RECEIPT refuses /1 -- chain earning
never retroactive). Coordinated restore including
the receipt, attestation without independent
failure domain, legacy /1 loc, pre-/7 until
rotation, identical/same-tick/post-final remain
named, not closed.
Reader final
recheck pins directory identity (create/unlink/
rename inside the pinned dir during validation
refuses) and re-reads content after the status
pass; post-final swap and same-inode same-tick
identical-content remain named, not closed.
Witness migration honesty: a pre-marker snapshot
restore plus witness-file deletion is indistinguishable
from first witness wiring, so first wiring after
completions records witness_migration_at_seq sticky in
state/anchor (schema state/5 + anchor/3, required
fields; an old-version writer refuses the new schema
instead of dropping marker/segments). Records at or
before that seq never earn require_external/fit;
post-migration records earn witness_external_post_
migration only with clean HMAC witness. A witness dir
sharing the home restore domain with the publish dir
(XDG/home) is named witness_home_shared and downgrades
scope -- home restore takes both. Clean
witness_external requires HMAC witness auth.
"""
from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from itertools import permutations
import stat as _stat
from pathlib import Path

JOURNAL_NAME = ".publish-journal.json"
LOCK_NAME = ".publish-journal.lock"
STATE_NAME = ".publish-journal.state"
ANCHOR_NAME = ".publish-journal.anchor"
_SCHEMA = "publish-journal/5"
_V4_SCHEMA = "publish-journal/4"
_V3_SCHEMA = "publish-journal/3"
_V2_SCHEMA = "publish-journal/2"
_STATE_SCHEMA = "publish-journal-state/12"
_STATE_V11_SCHEMA = "publish-journal-state/11"
_STATE_V10_SCHEMA = "publish-journal-state/10"
_STATE_V9_SCHEMA = "publish-journal-state/9"
_STATE_V8_SCHEMA = "publish-journal-state/8"
_STATE_V7_SCHEMA = "publish-journal-state/7"
_STATE_V6_SCHEMA = "publish-journal-state/6"
_STATE_V5_SCHEMA = "publish-journal-state/5"
_STATE_V4_SCHEMA = "publish-journal-state/4"
_STATE_V3_SCHEMA = "publish-journal-state/3"
_STATE_V2_SCHEMA = "publish-journal-state/2"
_ANCHOR_SCHEMA = "publish-journal-anchor/10"
_ANCHOR_V9_SCHEMA = "publish-journal-anchor/9"
_ANCHOR_V8_SCHEMA = "publish-journal-anchor/8"
_ANCHOR_V7_SCHEMA = "publish-journal-anchor/7"
_ANCHOR_V6_SCHEMA = "publish-journal-anchor/6"
_ANCHOR_V5_SCHEMA = "publish-journal-anchor/5"
_ANCHOR_V4_SCHEMA = "publish-journal-anchor/4"
_ANCHOR_V3_SCHEMA = "publish-journal-anchor/3"
_ANCHOR_V2_SCHEMA = "publish-journal-anchor/2"
_ANCHOR_V1_SCHEMA = "publish-journal-anchor/1"
_STATE_V1_SCHEMA = "publish-journal-state/1"
_FRESH_TTL_S = 30 * 24 * 3600
_FUTURE_SKEW_S = 300
_SEEN_CAP = 128
_SEEN_HARD_CAP = 4096
_REPAIR_CAP = 320
_BLOOM_BITS = 16384
_LEGACY_SCHEMA = "publish-journal/1"
JOURNAL_KEY_ENV = "GS_PUBLISH_JOURNAL_KEY"
_IDENTITY_KEY_ENV = "GS_TERMINAL_IDENTITY_KEY"
_AUTH_DOMAIN = b"gs-publish-journal/2\x00"
_DIR_DOMAIN = b"gs-publish-journal-dir/1\x00"
_STATE_DOMAIN = b"gs-publish-journal-state/1\x00"
_ANCHOR_DOMAIN = b"gs-publish-journal-anchor/1\x00"
_SIDECAR_DOMAIN = b"gs-publish-anchor-record/1\x00"
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*")
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_TXID_RE = re.compile(r"[0-9a-f]{16}")
_STAGE_PREFIX = ".journal-stage-"
_BACKUP_PREFIX = ".journal-backup-"


class PublishRefused(ValueError):
    """Named refusal; journal (if any) is kept."""


class SimulatedCrash(BaseException):
    """Test fault: process death. Publish must not run
    rollback/cleanup for this; the journal recovers."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _journal_key(explicit=None):
    """(key_bytes|None, source). Explicit key wins, then
    dedicated env, then identity env. A present-but-weak
    or junk key refuses by name: silently falling back
    to unauthenticated would dress a downgrade as normal.
    Key material is never echoed."""
    raw, source = None, None
    if explicit is not None:
        raw, source = explicit, "explicit"
    elif JOURNAL_KEY_ENV in os.environ:
        # Present-but-empty dedicated secret (unset CI
        # secret interpolating to "") refuses by name:
        # silently unauthenticated now bricks recovery
        # when the secret is configured later.
        raw, source = os.environ[JOURNAL_KEY_ENV], JOURNAL_KEY_ENV
    elif os.environ.get(_IDENTITY_KEY_ENV):
        raw, source = os.environ[_IDENTITY_KEY_ENV], _IDENTITY_KEY_ENV
    if raw is None:
        return None, None
    if type(raw) is str:
        try:
            raw = raw.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise PublishRefused(
                f"publish journal key from {source} not "
                "utf-8 encodable; refusing") from exc
    if type(raw) is bytearray:
        raw = bytes(raw)
    if type(raw) is not bytes or len(raw) < 32:
        if source == _IDENTITY_KEY_ENV:
            # Identity key is a fallback the caller never
            # opted into for journal auth; provenance
            # treats <32 as absent, so do the same --
            # never brick existing consumers.
            return None, None
        raise PublishRefused(
            f"publish journal key from {source} junk/"
            "<32 bytes; refusing (never silently "
            "unauthenticated)")
    # Domain-separate from every other use of the key.
    # Derivation is source-independent: the same secret
    # via explicit/dedicated/identity is the same key.
    return hmac.new(raw, _AUTH_DOMAIN,
                    hashlib.sha256).digest(), source


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def _journal_mac(key: bytes, body: dict) -> str:
    canon = json.dumps(body, sort_keys=True,
                       separators=(",", ":"),
                       allow_nan=False).encode("utf-8")
    return hmac.new(key, _AUTH_DOMAIN + canon,
                    hashlib.sha256).hexdigest()


def _dir_binding(directory: Path, fd=None, dir_id=None) -> str:
    """Hash of canonical directory identity: realpath
    plus inode (not device: a remount changing st_dev
    must not brick recovery). Same dir via relative/absolute/
    trailing-slash paths binds identically; a copied,
    moved, or recreated directory does not. The path
    itself is never stored in the journal."""
    real = os.path.realpath(str(directory))
    try:
        info = os.stat(real)
    except OSError as exc:
        raise PublishRefused(
            f"publish dir unstatable: {directory}") from exc
    if fd is not None:
        held = os.fstat(fd)
        if held.st_ino != info.st_ino:
            raise PublishRefused(
                "publish dir moved/aliased under lock; "
                "refusing")
        info = held
    try:
        raw = real.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PublishRefused(
            "publish dir path not utf-8 encodable; "
            "refusing") from exc
    material = _DIR_DOMAIN + raw + b"\x00" \
        + str(info.st_ino).encode()
    if dir_id is not None:
        # /4: fold the random dir_id from the state
        # file, so a recreated directory reusing the
        # same path+inode still mismatches.
        material += b"\x00" + dir_id.encode()
    return hashlib.sha256(material).hexdigest()


def _assert_dir_identity(directory, lock_fds,
                         expected_binding=None,
                         dir_id=None) -> None:
    """Per-swap identity re-verification: path-based
    ops must still name the locked directory (rename+
    replace split-brain refuses) and the legacy lock
    path must still name the locked legacy inode."""
    if not lock_fds:
        return
    dir_fd, legacy_fd = lock_fds
    binding = _dir_binding(directory, dir_fd, dir_id)
    if expected_binding is not None \
            and binding != expected_binding:
        raise PublishRefused(
            "publish dir_binding mismatch mid-operation "
            "(directory replaced); refusing")
    if legacy_fd == dir_fd:
        return  # caller-held locks; no legacy fd given
    try:
        held = os.fstat(legacy_fd)
        named = os.stat(directory / LOCK_NAME)
    except OSError as exc:
        raise PublishRefused(
            "publish legacy lock vanished mid-operation "
            "(mixed-version overlap); refusing") from exc
    if held.st_ino != named.st_ino or held.st_nlink != 1:
        raise PublishRefused(
            "publish legacy lock replaced mid-operation "
            "(mixed-version overlap); refusing")


# --- dir_fd-relative file ops (openat-style) ---
# Locked operations act in the locked directory inode
# even if its path is renamed mid-operation.

def _exists_at(dir_fd, name) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        return True
    except OSError:
        return False


def _regular_at(dir_fd, name) -> bool:
    try:
        info = os.stat(name, dir_fd=dir_fd,
                       follow_symlinks=False)
    except OSError:
        return False
    return (_stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1)


def _read_at(dir_fd, name) -> bytes:
    fd = os.open(name, os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0),
                 dir_fd=dir_fd)
    try:
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _write_fsync_at(dir_fd, name, raw, mode) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT
                 | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0),
                 mode, dir_fd=dir_fd)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        try:
            os.unlink(name, dir_fd=dir_fd)
        except OSError:
            pass
        raise


def _chmod_at(dir_fd, name, mode) -> None:
    if not _regular_at(dir_fd, name):
        raise PublishRefused(
            f"publish chmod target aliased: {name}")
    os.chmod(name, mode, dir_fd=dir_fd)


def _replace_at(dir_fd, src, dst) -> None:
    os.replace(src, dst, src_dir_fd=dir_fd,
               dst_dir_fd=dir_fd)


def _unlink_at(dir_fd, name) -> None:
    os.unlink(name, dir_fd=dir_fd)


# --- state file: dir_id + seen-txid replay ledger ---

def _txid_hash(txid: str) -> str:
    return hashlib.sha256(
        _STATE_DOMAIN + txid.encode()).hexdigest()


def name_hashes(names):
    """Sorted sha256 of plain publish names (stream
    identity for scoped freshness; names themselves
    are not stored in the seen ledger). Junk refuses."""
    if type(names) is not list or not names or \
            len(names) > 512 or any(
            type(n) is not str or not n or "/" in n
            or "\\" in n or "\x00" in n
            for n in names):
        raise PublishRefused("publish names junk")
    return sorted({_sha(n.encode("utf-8"))
                   for n in names})


def _valid_name_hashes(val):
    return type(val) is list and 0 < len(val) <= 512 \
        and val == sorted(set(val)) and all(
        type(x) is str and _SHA_RE.fullmatch(x)
        for x in val)


def _state_mac(key, body) -> str:
    canon = json.dumps(body, sort_keys=True,
                       separators=(",", ":"),
                       allow_nan=False).encode("utf-8")
    return hmac.new(key, _STATE_DOMAIN + canon,
                    hashlib.sha256).hexdigest()


def _genesis_head(dir_id: str) -> str:
    return hashlib.sha256(
        _ANCHOR_DOMAIN + b"genesis\x00"
        + dir_id.encode()).hexdigest()


def head_chain_next(prev_head, txid_sha256, seq) -> str:
    """One head-chain step from a seen-ledger digest."""
    return hashlib.sha256(
        _ANCHOR_DOMAIN + prev_head.encode() + b"\x00"
        + txid_sha256.encode() + b"\x00"
        + str(seq).encode()).hexdigest()


def _next_head(prev_head, txid, seq) -> str:
    return head_chain_next(
        prev_head, _txid_hash(txid), seq)


def _anchor_mac(key, body) -> str:
    canon = json.dumps(body, sort_keys=True,
                       separators=(",", ":"),
                       allow_nan=False).encode("utf-8")
    return hmac.new(key, _ANCHOR_DOMAIN + canon,
                    hashlib.sha256).hexdigest()


_ANCHOR_PATH_ENV = "GS_PUBLISH_JOURNAL_ANCHOR_PATH"


def default_external_anchor_path(directory):
    """Derived sibling anchor path, or None at root.
    Hash of the canonical publish path (path itself
    never stored in the anchor) distinguishes
    same-basename directories and survives whole-
    directory deletion/recreation at the same path."""
    if directory is None:
        return None
    directory = Path(os.path.abspath(str(directory)))
    parent, name = directory.parent, directory.name
    if not name or parent == directory:
        return None
    digest = hashlib.sha256(
        _ANCHOR_DOMAIN + b"default\x00"
        + os.path.realpath(str(directory)).encode(
            "utf-8", "surrogateescape")).hexdigest()[:16]
    short = name.encode(
        "utf-8", "surrogateescape")[:80].decode(
            "utf-8", "ignore")
    return parent / (
        f".{short}.publish-journal.{digest}.anchor")


def _validate_external_path(path, directory):
    if path.is_symlink() or path.is_dir() \
            or not path.parent.is_dir() \
            or path.parent.is_symlink() \
            or any(q.is_symlink() for q in path.parents):
        raise PublishRefused(
            f"publish journal external anchor path "
            f"aliased/missing parent: {path}; refusing")
    if os.path.lexists(path) and not _regular(path):
        raise PublishRefused(
            f"publish journal external anchor aliased: "
            f"{path}; refusing")
    if directory is not None:
        real_dir = os.path.realpath(str(directory))
        real_path = os.path.realpath(str(path))
        if real_path == real_dir or real_path.startswith(
                real_dir + os.sep):
            raise PublishRefused(
                "publish journal external anchor inside "
                "publish directory (whole-directory "
                "restore would restore it too; never "
                "dressed as external); refusing -- point "
                "GS_PUBLISH_JOURNAL_ANCHOR_PATH outside "
                "the publish directory")
    return path


def _shared_suffix(path):
    """Naming for group/world-writable anchor parent,
    ancestors, or anchor file. Naming only for
    configured/existing anchors; a non-sticky
    world-writable parent still makes a new default
    unavailable (sticky deletion-protected is named
    and allowed)."""
    tags = []
    try:
        parent_mode = os.stat(path.parent).st_mode
    except OSError:
        parent_mode = 0
    if parent_mode & 0o002 and parent_mode & 0o1000:
        tags.append("sticky_shared_parent")
    elif parent_mode & 0o002:
        tags.append("shared_parent")
    elif parent_mode & 0o020:
        tags.append("group_writable_parent")
    for anc in path.parent.parents:
        try:
            mode = os.stat(anc).st_mode
        except OSError:
            continue
        if mode & 0o002 and not mode & 0o1000:
            tags.append("shared_ancestor")
            break
    if os.path.lexists(path):
        try:
            if os.stat(path).st_mode & 0o022:
                tags.append("anchor_writable_by_others")
        except OSError:
            pass
    return "".join("_" + t for t in tags)


def _resolve_external_anchor(anchor_path=None,
                             directory=None):
    """(path|None, source). Explicit arg wins, then
    env, then the derived default sibling. False /
    env none|off is explicit opt-out, named -- never
    silently unanchored. A default whose parent is
    world-writable/unwritable/aliased is unavailable
    by name; an existing default anchor is always
    loaded (chmod cannot launder its deletion)."""
    if anchor_path is False:
        return None, "external_optout_explicit"
    if type(anchor_path) is bool:
        raise PublishRefused("anchor_path junk")
    raw = anchor_path if anchor_path is not None else \
        os.environ.get(_ANCHOR_PATH_ENV)
    if raw is not None:
        if type(raw) is not str and \
                not isinstance(raw, Path):
            raise PublishRefused("anchor_path junk")
        raw = str(raw)
        if raw.strip().lower() in ("none", "off"):
            return None, (
                "external_optout_explicit"
                if anchor_path is not None
                else "external_optout_env")
        if raw.strip() and not os.path.isabs(raw):
            raise PublishRefused(
                "publish journal external anchor path must "
                "be absolute (relative is cwd-dependent); "
                "refusing")
        if not raw.strip():
            raise PublishRefused(
                "GS_PUBLISH_JOURNAL_ANCHOR_PATH empty; "
                "refusing (never silently unanchored)")
        path = Path(os.path.abspath(raw))
        return _validate_external_path(path, directory), (
            "external_configured_explicit"
            if anchor_path is not None
            else "external_configured_env") \
            + _shared_suffix(path)
    default = default_external_anchor_path(directory)
    if default is None:
        return None, "external_default_unavailable_root"
    if os.path.lexists(default):
        return _validate_external_path(
            default, directory), \
            "external_default_sibling" \
            + _shared_suffix(default)
    parent = default.parent
    try:
        info = os.stat(parent)
    except OSError:
        return None, \
            "external_default_unavailable_missing_parent"
    if parent.is_symlink() or any(
            q.is_symlink() for q in parent.parents):
        return None, \
            "external_default_unavailable_aliased_parent"
    if info.st_mode & 0o002 and not info.st_mode & 0o1000:
        return None, \
            "external_default_unavailable_shared_parent"
    if not os.access(parent, os.W_OK | os.X_OK):
        return None, \
            "external_default_unavailable_unwritable_parent"
    return default, "external_default_sibling" \
        + _shared_suffix(default)


def _external_anchor_path(anchor_path=None,
                          directory=None):
    return _resolve_external_anchor(
        anchor_path, directory)[0]


def _anchor_source_suffix(source):
    if source.startswith("external_configured"):
        return source
    if source.startswith("external_default_sibling"):
        return source
    if source.startswith("external_optout"):
        return "external_optout_in_dir_only"
    return source + "_in_dir_only"


_WITNESS_DIR_ENV = "GS_PUBLISH_JOURNAL_WITNESS_DIR"
_WITNESS_ENV = "GS_PUBLISH_JOURNAL_WITNESS"


def _resolve_witness_dir(directory):
    """(Path|None, source). Opt-in witness anchor dir
    outside the publish parent: dir+parent restore
    cannot restore it too. Junk env refuses
    fail-closed; inside-parent witness is weak by
    construction and refused as configured (never
    dressed external)."""
    raw_dir = os.environ.get(_WITNESS_DIR_ENV)
    raw_flag = os.environ.get(_WITNESS_ENV)
    if raw_flag is not None and raw_flag not in ("0", "1"):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_WITNESS junk (0/1 "
            "only); refusing fail-closed")
    if raw_dir is not None and raw_flag == "0":
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_WITNESS=0 conflicts "
            "with WITNESS_DIR; refusing fail-closed")
    if raw_dir is not None:
        if not raw_dir.strip() or \
                raw_dir.strip().lower() in ("none", "off") \
                or not os.path.isabs(raw_dir):
            raise PublishRefused(
                "GS_PUBLISH_JOURNAL_WITNESS_DIR must "
                "be a non-empty absolute path; refusing")
        wdir = Path(os.path.abspath(raw_dir))
        source = "witness_configured_env"
    elif raw_flag == "1":
        base = os.environ.get("XDG_STATE_HOME")
        if base:
            if not os.path.isabs(base):
                raise PublishRefused(
                    "XDG_STATE_HOME relative under "
                    "GS_PUBLISH_JOURNAL_WITNESS=1; "
                    "refusing fail-closed")
            wdir = Path(base) / \
                "goldenswing-publish-witness"
        else:
            try:
                _home = Path.home()
            except RuntimeError as exc:
                raise PublishRefused(
                    "HOME unset under "
                    "GS_PUBLISH_JOURNAL_WITNESS=1; "
                    "refusing") from exc
            wdir = _home / ".local" / "state" / \
                "goldenswing-publish-witness"
        source = "witness_configured_xdg"
    else:
        return None, "witness_unconfigured"
    if directory is not None:
        parent = os.path.realpath(
            str(Path(directory).parent))
        real_w = os.path.realpath(str(wdir))
        if real_w == parent or real_w.startswith(
                parent + os.sep):
            raise PublishRefused(
                "publish journal witness dir inside "
                "publish parent (dir+parent restore "
                "would restore it too; never dressed "
                "external); refusing -- point "
                "GS_PUBLISH_JOURNAL_WITNESS_DIR "
                "outside the publish parent")
    if wdir.is_symlink() or any(
            q.is_symlink() for q in wdir.parents):
        raise PublishRefused(
            "publish journal witness dir aliased; "
            "refusing")
    return wdir, source


def _witness_path(directory, dir_id):
    wdir, source = _resolve_witness_dir(directory)
    if wdir is None or type(dir_id) is not str or \
            not re.fullmatch(r"[0-9a-f]{32}", dir_id):
        return None, source
    return wdir / ("witness-" + hashlib.sha256(
        dir_id.encode()).hexdigest()[:32]
        + ".anchor"), source


def _witness_home_shared(directory, wdir):
    """True iff witness and publish dir share the home
    restore domain: restoring home takes both, so the
    witness earns no whole-restore scope there."""
    if directory is None or wdir is None:
        return False
    homes = set()
    try:
        homes.add(os.path.realpath(str(Path.home())))
    except (RuntimeError, OSError):
        pass
    try:
        import pwd as _pwd
        homes.add(os.path.realpath(
            _pwd.getpwuid(os.getuid()).pw_dir))
    except Exception:
        pass
    homes.discard(os.sep)
    def _under(path, home):
        real = os.path.realpath(str(path))
        return real == home or real.startswith(
            home + os.sep)
    return any(_under(directory, h)
               and _under(wdir, h) for h in homes)


_APPEND_RECEIPT_ENV = (
    "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH")
_REQUIRE_APPEND_RECEIPT_ENV = (
    "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_RECEIPT")
_RECEIPT_SCHEMA = "publish-journal-append-receipt/2"
_RECEIPT_V1_SCHEMA = "publish-journal-append-receipt/1"
_RECEIPT_VALUES = (
    "unconfigured_named_owed",
    "configured_current_keyed",
    "configured_current_unauthenticated_named",
    "configured_behind_heal_owed",
    "configured_migration_unverified",
    "configured_current_keyed_shared_"
    "writable_named",
    "configured_blocked")
_APPEND_WITNESS_ENV = (
    "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH")
_REQUIRE_APPEND_ENV = (
    "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_WITNESS")
_APPEND_DOMAIN = b"gs-publish-append-witness/1\x00"
_APPEND_SCHEMA = "publish-journal-append-witness/2"
_APPEND_V3_SCHEMA = "publish-journal-append-witness/3"
_APPEND_V1_SCHEMA = "publish-journal-append-witness/1"
_REQUIRE_APPEND_DOMAIN_ENV = (
    "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_DOMAIN")
_APPEND_MAX_BYTES = 64 * 1024 * 1024
_APPEND_VALUES = (
    "unconfigured_named_owed",
    "unconfigured_after_seen_named",
    "configured_genesis_unverified",
    "configured_migration_unverified",
    "configured_behind_heal_owed",
    "configured_current_keyed",
    "configured_current_keyed_shared_writable_named",
    "configured_current_unauthenticated_named",
    "configured_blocked")


def _resolve_append_witness(directory):
    """Path|None. Opt-in append-only witness log
    outside the publish parent; junk/inside-parent/
    aliased refuses fail-closed, never dressed
    external."""
    raw = os.environ.get(_APPEND_WITNESS_ENV)
    if raw is None:
        return None
    if raw != raw.strip() or not raw.strip() \
            or raw.strip().lower() in (
            "none", "off") or not os.path.isabs(raw):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH "
            "must be a non-empty absolute path; "
            "refusing fail-closed")
    path = Path(os.path.abspath(raw))
    if directory is not None:
        parent = os.path.realpath(
            str(Path(directory).parent))
        real = os.path.realpath(str(path))
        if real == parent or real.startswith(
                parent + os.sep):
            raise PublishRefused(
                "publish journal append witness inside "
                "publish parent (dir+parent restore "
                "would restore it too; never dressed "
                "external); refusing -- point "
                "GS_PUBLISH_JOURNAL_APPEND_WITNESS_PATH "
                "outside the publish parent")
    if directory is not None:
        _lp = os.path.realpath(str(path.parent))
        _rd = os.path.realpath(str(directory))
        if _rd == _lp or _rd.startswith(_lp + os.sep):
            raise PublishRefused(
                "publish journal append witness in "
                "ancestor of publish directory "
                "(ancestor restore would restore it "
                "too; never dressed external); "
                "refusing")
    if path.is_symlink() or any(
            q.is_symlink() for q in path.parents):
        raise PublishRefused(
            "publish journal append witness aliased; "
            "refusing")
    if os.path.lexists(path) and not _regular(path):
        raise PublishRefused(
            "publish journal append witness aliased; "
            "refusing")
    return path


def _append_entry_mac(key, body):
    return hmac.new(
        key, _APPEND_DOMAIN + json.dumps(
            body, sort_keys=True,
            separators=(",", ":"),
            allow_nan=False).encode(),
        hashlib.sha256).hexdigest()


def _append_dir_hash(dir_id):
    return hashlib.sha256(
        str(dir_id).encode()).hexdigest()


def _parse_append_entries(raw, derived_key,
                          own_dir_hash=None):
    """Verify whole log chain; entries list or raise.
    Strict keys/types, prev-hash chain, MAC when
    keyed; unauthenticated entries under a key are a
    downgrade, keyed entries without the key refuse
    -- never dressed either way."""
    if len(raw) > _APPEND_MAX_BYTES:
        raise PublishRefused(
            "publish journal append witness log over "
            "64MiB cap; refusing -- operator log "
            "rotation owed, never silently truncated")
    if not raw:
        return []
    if not raw.endswith(b"\n"):
        raise PublishRefused(
            "publish journal append witness log torn "
            "tail (no final newline); refusing")
    entries = []
    _last_by_dir = {}
    prev = "0" * 64
    for line in raw[:-1].split(b"\n"):
        def _no_dupes(pairs):
            doc = {}
            for k, v in pairs:
                if k in doc:
                    raise ValueError(
                        f"duplicate key {k!r}")
                doc[k] = v
            return doc
        try:
            doc = json.loads(
                line.decode("utf-8"),
                object_pairs_hook=_no_dupes)
        except (ValueError, UnicodeDecodeError,
                RecursionError) as exc:
            raise PublishRefused(
                "publish journal append witness log "
                f"unreadable: {exc}; refusing") from exc
        _keys = {"schema", "dir_id_hash", "seq",
                 "head", "repair_epoch",
                 "repair_count", "repair_head",
                 "prev", "at", "auth"}
        _keys2 = _keys | {"dir_loc_hash", "domain"}
        _keys3 = _keys2 | {"legacy_prefix_entries",
                           "legacy_prefix_hash"}
        if type(doc) is not dict or set(doc) not in (
                _keys, _keys | {"mac", "key_id"},
                _keys2, _keys2 | {"mac", "key_id"},
                _keys3, _keys3 | {"mac", "key_id"}) \
                or doc.get("schema") not in (
                    _APPEND_SCHEMA, _APPEND_V3_SCHEMA,
                    _APPEND_V1_SCHEMA) \
                or (doc.get("schema") in (
                    _APPEND_SCHEMA,
                    _APPEND_V3_SCHEMA)) != (
                    "dir_loc_hash" in doc) \
                or (doc.get("schema") ==
                    _APPEND_V3_SCHEMA) != (
                    "legacy_prefix_entries" in doc) \
                or ("legacy_prefix_entries" in doc
                    and (type(doc.get(
                        "legacy_prefix_entries"))
                        is not int
                        or isinstance(doc[
                            "legacy_prefix_entries"],
                            bool)
                        or doc["legacy_prefix_entries"]
                        < 1
                        or type(doc.get(
                            "legacy_prefix_hash"))
                        is not str
                        or not _SHA_RE.fullmatch(doc[
                            "legacy_prefix_hash"]))) \
                or ("dir_loc_hash" in doc and (
                    type(doc.get("dir_loc_hash"))
                    is not str
                    or not _SHA_RE.fullmatch(
                        doc["dir_loc_hash"])
                    or type(doc.get("domain"))
                    is not str
                    or not re.fullmatch(
                        r"[a-z0-9][a-z0-9_.-]{0,127}",
                        doc["domain"]))) \
                or type(doc.get("dir_id_hash")) is not str \
                or not _SHA_RE.fullmatch(
                    doc["dir_id_hash"]) \
                or type(doc.get("seq")) is not int \
                or isinstance(doc["seq"], bool) \
                or doc["seq"] < 0 \
                or type(doc.get("head")) is not str \
                or not _SHA_RE.fullmatch(doc["head"]) \
                or type(doc.get("repair_epoch")) is not int \
                or isinstance(doc["repair_epoch"], bool) \
                or doc["repair_epoch"] < 0 \
                or type(doc.get("repair_count")) is not int \
                or isinstance(doc["repair_count"], bool) \
                or doc["repair_count"] < 0 \
                or type(doc.get("repair_head")) is not str \
                or not _SHA_RE.fullmatch(
                    doc["repair_head"]) \
                or doc.get("prev") != prev \
                or type(doc.get("at")) is not int \
                or isinstance(doc["at"], bool) \
                or doc["at"] < 0:
            raise PublishRefused(
                "publish journal append witness entry "
                "junk/chain mismatch; refusing")
        _own = own_dir_hash is None or \
            doc["dir_id_hash"] == own_dir_hash
        if "mac" in doc:
            body = {k: doc[k] for k in doc
                    if k not in ("mac", "key_id")}
            if doc.get("auth") != "hmac-sha256" \
                    or type(doc.get("mac")) is not str \
                    or not _SHA_RE.fullmatch(doc["mac"]) \
                    or type(doc.get("key_id")) is not str \
                    or not re.fullmatch(
                        r"[0-9a-f]{16}", doc["key_id"]):
                raise PublishRefused(
                    "publish journal append witness "
                    "auth junk; refusing -- operator "
                    "repair: restore log/state or "
                    "rotate log path (migration stamp)")
            if _own and (
                    derived_key is None
                    or doc.get("key_id") != _key_id(
                        derived_key)
                    or not hmac.compare_digest(
                        doc["mac"], _append_entry_mac(
                            derived_key, body))):
                raise PublishRefused(
                    "publish journal append witness "
                    "authenticated but unverifiable; "
                    "refusing -- operator repair: "
                    "restore log/state or rotate log "
                    "path (migration stamp)")
        else:
            if doc.get("auth") != \
                    "unauthenticated_no_key":
                raise PublishRefused(
                    "publish journal append witness "
                    "auth junk; refusing")
            if _own and derived_key is not None:
                raise PublishRefused(
                    "publish journal append witness "
                    "unauthenticated while a key is "
                    "available (downgrade); refusing "
                    "-- operator repair: restore "
                    "log/state or rotate log path "
                    "(migration stamp)")
        # Per-dir monotonicity inside the log itself:
        # a later entry for the same dir may not go
        # backwards in seq/epoch/count.
        _old = _last_by_dir.get(doc["dir_id_hash"])
        if _old is not None and (
                doc["seq"] < _old["seq"] or
                doc["repair_epoch"] <
                _old["repair_epoch"] or (
                doc["repair_epoch"] ==
                _old["repair_epoch"] and
                doc["repair_count"] <
                _old["repair_count"])):
            raise PublishRefused(
                "publish journal append witness "
                "per-dir regression; refusing")
        _last_by_dir[doc["dir_id_hash"]] = doc
        entries.append(doc)
        prev = _sha(line)
    # Entry/3 legacy-prefix binding: /1 lines before
    # a /3 entry must hash to its bound prefix;
    # truncating/rewriting the legacy prefix (or
    # inserting /1 lines before it) blocks.
    _lines = raw[:-1].split(b"\n") if raw else []
    _leg = []
    _leg_hash = None
    for _i, _e in enumerate(entries):
        if _e.get("schema") == _APPEND_V1_SCHEMA:
            _leg.append(_lines[_i])
            _leg_hash = None
            continue
        if _e.get("schema") != _APPEND_V3_SCHEMA:
            continue
        if _leg_hash is None:
            _leg_hash = _sha(b"\n".join(_leg))
        if len(_leg) != _e["legacy_prefix_entries"] \
                or _leg_hash != \
                _e["legacy_prefix_hash"]:
            raise PublishRefused(
                "publish journal append witness "
                "legacy prefix truncated/rewritten "
                "vs entry/3 binding; refusing -- "
                "restore the log or rotate the log "
                "path by operator decision")
    return entries


def _append_tuple(doc):
    return (int(doc.get("seq") or 0), doc.get("head"),
            int(doc.get("repair_epoch") or 0),
            int(doc.get("repair_count") or 0),
            doc.get("repair_head"))


def _append_loc_hash(path):
    return hashlib.sha256(os.path.realpath(
        str(path)).encode()).hexdigest()


def _append_dir_loc_hash(directory):
    return hashlib.sha256(os.path.realpath(
        str(directory)).encode()).hexdigest()


def _append_domain(directory, path):
    """Independent-domain naming for the append log:
    earned only via placement geometry (root-
    separated, different device/mount/serial-bound
    attested labels); otherwise disclosure naming.
    Attestation is never restore-domain proof."""
    if directory is None or path is None:
        return "unconfigured_named_owed"
    try:
        earned, _loc, domain = _placement_geometry(
            directory, path)
    except Exception:
        return "disclosure_geometry_unreadable_named"
    if earned:
        return ("earned_separate_mount_domain_"
                "attested_not_restore_domain_proof")
    return f"disclosure_{domain}_named_not_proof"


def _read_append_log(path):
    if not os.path.lexists(path):
        return b""
    fd = os.open(str(path), os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0))
    try:
        _st = os.fstat(fd)
        if not _stat.S_ISREG(_st.st_mode) or \
                _st.st_nlink != 1:
            raise PublishRefused(
                "publish journal append witness "
                "aliased; refusing")
        if _st.st_size > _APPEND_MAX_BYTES:
            raise PublishRefused(
                "publish journal append witness log "
                "over 64MiB cap; refusing -- "
                "operator log rotation owed")
        raw = b""
        while len(raw) <= _APPEND_MAX_BYTES:
            _chunk = os.read(fd, 1 << 20)
            if not _chunk:
                break
            raw += _chunk
        return raw
    finally:
        os.close(fd)


def _resolve_append_receipt(directory, log_path):
    raw = os.environ.get(_APPEND_RECEIPT_ENV)
    if raw is None:
        return None
    if not raw.strip() or raw.strip().lower() in (
            "none", "off") or not os.path.isabs(raw):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_APPEND_RECEIPT_PATH "
            "must be a non-empty absolute path; "
            "refusing fail-closed")
    path = Path(os.path.abspath(raw))
    # Directory form: derive per publish location so
    # one receipt dir serves many publish dirs.
    if raw.endswith(("/", os.sep)) or (
            os.path.lexists(path) and path.is_dir()
            and not path.is_symlink()):
        if directory is None:
            raise PublishRefused(
                "publish journal append receipt "
                "directory form needs a publish "
                "directory; refusing fail-closed")
        path = path / (
            "append-receipt-"
            + _append_dir_loc_hash(directory)[:32]
            + ".json")
    if log_path is not None and os.path.realpath(
            str(path)) == os.path.realpath(
            str(log_path)):
        raise PublishRefused(
            "publish journal append receipt equals "
            "log path; refusing")
    # Same placement rules as the log itself,
    # parameterized (no env mutation: thread-safe).
    if directory is not None:
        parent = os.path.realpath(
            str(Path(directory).parent))
        real = os.path.realpath(str(path))
        if real == parent or real.startswith(
                parent + os.sep):
            raise PublishRefused(
                "publish journal append receipt "
                "inside publish parent; refusing")
        _lp = os.path.realpath(str(path.parent))
        _rd = os.path.realpath(str(directory))
        if _rd == _lp or _rd.startswith(_lp + os.sep):
            raise PublishRefused(
                "publish journal append receipt in "
                "ancestor of publish directory; "
                "refusing")
    if path.is_symlink() or any(
            q.is_symlink() for q in path.parents):
        raise PublishRefused(
            "publish journal append receipt "
            "aliased; refusing")
    if os.path.lexists(path) and not _regular(path):
        raise PublishRefused(
            "publish journal append receipt "
            "aliased; refusing")
    return path


def _receipt_mac(key, body):
    return hmac.new(
        key, b"gs-append-receipt-v1\x00" + json.dumps(
            body, sort_keys=True,
            separators=(",", ":"),
            allow_nan=False).encode(),
        hashlib.sha256).hexdigest()


def _append_receipt_check(directory, state,
                          derived_key, raw, entries,
                          log_path, _for_write=False):
    """(value, refusal|None, at_seq|None, domain).
    Second-location whole-log receipt: coordinated
    restore+truncate of state+anchors+log blocks
    unless the receipt is restored too."""
    try:
        path = _resolve_append_receipt(
            directory, log_path)
    except PublishRefused as exc:
        return ("configured_blocked", str(exc),
                None, "disclosure_junk_path_named")
    if path is None:
        if state.get("append_receipt_seen"):
            return ("configured_blocked",
                    "publish journal append receipt "
                    "unconfigured after seen (sticky "
                    "marker; unconfigure evaporates "
                    "coordinated-restore resistance); "
                    "refusing -- restore receipt env "
                    "or rotate by operator decision",
                    state.get("append_receipt_at_seq"),
                    "unconfigured_after_seen_named")
        return ("unconfigured_named_owed", None,
                None, "unconfigured_named_owed")
    domain = _append_domain(directory, path)
    if log_path is not None and (
            os.path.realpath(str(path))
            == os.path.realpath(str(Path(
                log_path).parent))
            or os.path.realpath(str(path)).startswith(
                os.path.realpath(str(Path(
                    log_path).parent)) + os.sep)):
        domain = ("disclosure_same_domain_as_log_"
                  "named_not_proof")
    if not os.path.lexists(path):
        if state.get("append_receipt_seen") and not (
                _for_write and (
                    (state.get(
                        "append_receipt_at_seq")
                     is None and int(state.get(
                         "seq") or 0) == 0)
                    or (type(state.get(
                        "append_receipt_at_seq"))
                        is int
                        and state[
                            "append_receipt_at_seq"]
                        >= int(state.get("seq")
                               or 0)))):
            return ("configured_blocked",
                    "publish journal append receipt "
                    "missing after seen (sticky "
                    "marker; deletion bypass); "
                    "refusing -- restore receipt or "
                    "rotate by operator decision",
                    state.get("append_receipt_at_seq"),
                    domain)
        return ("configured_migration_unverified",
                None, None, domain)
    try:
        _raw = _read_append_log(path)
        if len(_raw) > 65536:
            raise PublishRefused("receipt oversize")
        def _no_dupes(pairs):
            _d = {}
            for _k, _v in pairs:
                if _k in _d:
                    raise ValueError("duplicate key")
                _d[_k] = _v
            return _d
        doc = json.loads(_raw.decode("utf-8"),
                         object_pairs_hook=_no_dupes)
    except (PublishRefused, OSError, ValueError,
            UnicodeDecodeError) as exc:
        return ("configured_blocked",
                "publish journal append receipt "
                f"unreadable: {exc}; refusing",
                None, domain)
    _keys = {"schema", "dir_id_hash",
             "dir_loc_hash", "log_loc_hash",
             "entries", "tail", "seq", "head",
             "domain", "at", "auth"}
    _keys2 = _keys | {"prev_receipt_hash", "writes"}
    if type(doc) is not dict or set(doc) not in (
            _keys, _keys | {"mac", "key_id"},
            _keys2, _keys2 | {"mac", "key_id"}) \
            or doc.get("schema") not in (
                _RECEIPT_SCHEMA,
                _RECEIPT_V1_SCHEMA) \
            or (doc.get("schema") == _RECEIPT_SCHEMA
                and set(doc) not in (
                    _keys2,
                    _keys2 | {"mac", "key_id"})) \
            or (doc.get("schema")
                == _RECEIPT_V1_SCHEMA
                and set(doc) not in (
                    _keys, _keys | {"mac", "key_id"})) \
            or (doc.get("schema") == _RECEIPT_SCHEMA
                and (type(doc.get("writes")) is not int
                     or isinstance(doc["writes"], bool)
                     or doc["writes"] < 1
                     or doc["writes"] > 1000000000
                     or not _SHA_RE.fullmatch(str(
                         doc.get(
                             "prev_receipt_hash"))))) \
            or type(doc.get("entries")) is not int \
            or isinstance(doc["entries"], bool) \
            or doc["entries"] < 0 \
            or type(doc.get("seq")) is not int \
            or isinstance(doc["seq"], bool) \
            or doc["seq"] < 0 \
            or not _SHA_RE.fullmatch(
                str(doc.get("tail"))) \
            or not _SHA_RE.fullmatch(
                str(doc.get("head"))) \
            or type(doc.get("at")) is not int \
            or isinstance(doc.get("at"), bool) \
            or not (946684800 <= doc["at"]
                    <= int(time.time()) + 604800) \
            or type(doc.get("domain")) is not str \
            or not doc["domain"].startswith(
                ("earned_", "disclosure_",
                 "unconfigured_")):
        return ("configured_blocked",
                "publish journal append receipt "
                "junk; refusing", None, domain)
    if "mac" in doc:
        body = {k: doc[k] for k in doc
                if k not in ("mac", "key_id")}
        if derived_key is None or doc.get(
                "auth") != "hmac-sha256" or doc.get(
                "key_id") != _key_id(derived_key) \
                or not hmac.compare_digest(
                    str(doc.get("mac")),
                    _receipt_mac(derived_key, body)):
            return ("configured_blocked",
                    "publish journal append receipt "
                    "authenticated but unverifiable; "
                    "refusing", None, domain)
    elif doc.get("auth") != "unauthenticated_no_key" \
            or derived_key is not None:
        return ("configured_blocked",
                "publish journal append receipt "
                "unauthenticated downgrade; "
                "refusing", None, domain)
    if doc.get("dir_id_hash") != _append_dir_hash(
            state["dir_id"]) or doc.get(
            "dir_loc_hash") != \
            _append_dir_loc_hash(directory) or \
            doc.get("log_loc_hash") != \
            _append_loc_hash(log_path):
        return ("configured_blocked",
                "publish journal append receipt "
                "foreign dir/loc/log binding; "
                "refusing -- receipt path is "
                "per publish dir", None, domain)
    _anchored_w = int(state.get(
        "append_receipt_writes_anchored") or 0)
    if _anchored_w > 0 and (
            doc.get("schema") != _RECEIPT_SCHEMA
            or doc["writes"] < _anchored_w
            or (doc["writes"] == _anchored_w
                and _sha(_raw) != state.get(
                    "append_receipt_head_hash"))):
        return ("configured_blocked",
                "publish journal append receipt "
                "rolled back/forked vs anchored "
                f"writes {_anchored_w} (receipt "
                "writes "
                f"{doc.get('writes')}); refusing -- "
                "restore receipt or rotate by "
                "operator decision", None, domain)
    if doc.get("schema") == _RECEIPT_SCHEMA:
        # Diff-1 ancestry decidable via prev hash:
        # receipt ahead of anchored (or of a lagging
        # anchor) must chain from that head.
        _anc = [(_anchored_w, state.get(
            "append_receipt_head_hash"))]
        _anc += list(state.get(
            "_anchored_lag_heads") or [])
        for _lw, _lh in _anc:
            if _lw > 0 and doc["writes"] == _lw + 1 \
                    and doc.get(
                        "prev_receipt_hash") != _lh:
                return ("configured_blocked",
                        "publish journal append "
                        "receipt fork vs anchored "
                        f"head at writes {_lw} "
                        "(prev_receipt_hash "
                        "mismatch); refusing -- "
                        "restore receipt or rotate "
                        "by operator decision",
                        None, domain)
        if doc["writes"] > _anchored_w + 1 and (
                _anchored_w > 0 or str(state.get(
                    "schema") or "").endswith("/12")):
            # One publish = one receipt write and
            # every publish anchors it: a jump of
            # >1 over anchored cannot be crash lag
            # (crash leaves at most +1), it is a
            # fork/laundered chain. Anchored=0 on a
            # /12 state blocks too (post-anchoring
            # state with no anchor + writes>1 is
            # restore/forgery, not migration;
            # genuine <=/11 migration adopts with
            # window named). Block in every
            # branch (current/behind/stale-domain),
            # not only behind-seq.
            return ("configured_blocked",
                    "publish journal append "
                    "receipt writes jump ahead of "
                    f"anchored {_anchored_w} by >1 "
                    f"(writes {doc['writes']}, fork); "
                    "refusing -- restore receipt "
                    "or rotate by operator "
                    "decision", None, domain)
        state["_anchored_persisted_writes"] = \
            _anchored_w
    state["_append_receipt_writes"] = (
        doc["writes"]
        if doc.get("schema") == _RECEIPT_SCHEMA
        else None)
    state["_append_receipt_chain"] = (
        _sha(_raw)
        if doc.get("schema") == _RECEIPT_SCHEMA
        else "legacy_v1_migration_named")
    if doc["entries"] == 0 and doc["tail"] != "0" * 64:
        return ("configured_blocked",
                "publish journal append receipt "
                "junk tail at zero entries; "
                "refusing", None, domain)
    if doc["seq"] > int(state.get("seq") or 0):
        return ("configured_blocked",
                "publish journal append receipt "
                "seq ahead of state; refusing",
                None, domain)
    _lines = raw[:-1].split(b"\n") if raw else []
    if doc["entries"] > len(entries) or (
            doc["entries"] > 0 and _sha(
                _lines[doc["entries"] - 1])
            != doc["tail"]):
        return ("configured_blocked",
                "publish journal append receipt "
                "ahead of log (coordinated restore+"
                "truncate without receipt); "
                f"receipt entries {doc['entries']} "
                f"log entries {len(entries)}; "
                "refusing -- restore log/receipt "
                "or rotate both by operator "
                "decision",
                state.get("append_receipt_at_seq")
                if type(state.get(
                    "append_receipt_at_seq")) is int
                else doc["seq"], domain)
    if doc["seq"] < int(state.get("seq") or 0) or \
            doc["head"] != state.get(
                "head",
                _genesis_head(state["dir_id"])):
        # Foreign-dir growth after own receipt is
        # not behind: prefix binding intact above.
        if doc.get("schema") == _RECEIPT_SCHEMA \
                and doc["writes"] > _anchored_w:
            # Behind + ahead-writes only adopts when
            # diff-1 ancestry proved above; wider
            # gaps are fork/laundering, refuse.
            if doc["writes"] != _anchored_w + 1:
                return ("configured_blocked",
                        "publish journal append "
                        "receipt behind seq but "
                        "writes ahead of anchored "
                        "by >1 (fork); refusing",
                        None, domain)
            state["append_receipt_writes_"
                  "anchored"] = doc["writes"]
            state["append_receipt_head_hash"] = \
                _sha(_raw)
        return ("configured_behind_heal_owed",
                None,
                state.get("append_receipt_at_seq")
                if type(state.get(
                    "append_receipt_at_seq")) is int
                else doc["seq"], domain)
    if doc.get("domain") != domain:
        # Stale domain naming: heal-rewrite owed,
        # never current/earned on stale geometry.
        return ("configured_behind_heal_owed",
                None,
                state.get("append_receipt_at_seq")
                if type(state.get(
                    "append_receipt_at_seq")) is int
                else doc["seq"], domain)
    if doc.get("schema") == _RECEIPT_SCHEMA \
            and doc["writes"] > _anchored_w:
        state["append_receipt_writes_anchored"] = \
            doc["writes"]
        state["append_receipt_head_hash"] = \
            _sha(_raw)
    _stamp = state.get("append_receipt_at_seq") \
        if type(state.get(
            "append_receipt_at_seq")) is int \
        else doc["seq"]
    if derived_key is not None:
        try:
            _shared = bool(
                os.stat(path).st_mode & 0o022
                or os.stat(path.parent).st_mode
                & 0o022)
        except OSError:
            _shared = True
        if _shared:
            return ("configured_current_keyed_"
                    "shared_writable_named",
                    None, _stamp, domain)
    return (("configured_current_keyed"
             if derived_key is not None else
             "configured_current_"
             "unauthenticated_named"),
            None, _stamp, domain)


def _write_append_receipt(directory, state,
                          derived_key, log_path):
    path = _resolve_append_receipt(
        directory, log_path)
    if path is None:
        return ""
    raw = _read_append_log(log_path)
    lines = raw[:-1].split(b"\n") if raw else []
    _prev_hash, _writes = "0" * 64, 1
    if os.path.lexists(path):
        try:
            _praw = _read_append_log(path)
            _pdoc = json.loads(
                _praw.decode("utf-8"))
            if type(_pdoc) is dict and _pdoc.get(
                    "dir_id_hash") == \
                    _append_dir_hash(
                        state["dir_id"]) and \
                    _pdoc.get("dir_loc_hash") == \
                    _append_dir_loc_hash(directory):
                # Only chain over a receipt whose MAC
                # verifies (or unauthenticated when no
                # key): a forged predecessor must not
                # launder writes/prev.
                _pbody = {k: _pdoc[k] for k in _pdoc
                          if k not in ("mac", "key_id")}
                _pok = (
                    derived_key is not None
                    and _pdoc.get("auth")
                    == "hmac-sha256"
                    and _pdoc.get("key_id")
                    == _key_id(derived_key)
                    and hmac.compare_digest(
                        str(_pdoc.get("mac")),
                        _receipt_mac(
                            derived_key, _pbody))
                ) or (
                    derived_key is None
                    and _pdoc.get("auth")
                    == "unauthenticated_no_key"
                    and "mac" not in _pdoc)
                if _pok:
                    _prev_hash = _sha(_praw)
                    if type(_pdoc.get(
                            "writes")) is int and \
                            not isinstance(
                                _pdoc["writes"], bool) \
                            and _pdoc["writes"] >= 1:
                        _writes = _pdoc["writes"] + 1
                    else:
                        _writes = 2
        except (PublishRefused, OSError, ValueError,
                UnicodeDecodeError) as _exc:
            raise PublishRefused(
                "publish journal append receipt "
                f"predecessor unreadable: {_exc}; "
                "refusing -- restore receipt or "
                "rotate by operator decision")
        if _prev_hash == "0" * 64 and _writes == 1:
            raise PublishRefused(
                "publish journal append receipt "
                "predecessor invalid/foreign; "
                "refusing -- restore receipt or "
                "rotate by operator decision")
    _lines_now = lines
    if _prev_hash != "0" * 64 and os.path.lexists(
            path):
        try:
            _cdoc = json.loads(
                _read_append_log(path).decode(
                    "utf-8"))
        except (PublishRefused, OSError, ValueError,
                UnicodeDecodeError):
            _cdoc = None
        if type(_cdoc) is dict and _cdoc.get(
                "schema") == _RECEIPT_SCHEMA \
                and _cdoc.get("entries") == \
                len(_lines_now) and _cdoc.get(
                    "tail") == (_sha(_lines_now[-1])
                                if _lines_now
                                else "0" * 64) \
                and _cdoc.get("seq") == int(
                    state.get("seq") or 0) \
                and _cdoc.get("head") == state.get(
                    "head",
                    _genesis_head(state["dir_id"])) \
                and _cdoc.get("domain") == \
                _append_domain(directory, path):
            state["append_receipt_writes_"
                  "anchored"] = _cdoc["writes"]
            state["append_receipt_head_hash"] = \
                _sha(_read_append_log(path))
            return "+append_receipt_current"
    body = {"schema": _RECEIPT_SCHEMA,
            "prev_receipt_hash": _prev_hash,
            "writes": _writes,
            "dir_id_hash": _append_dir_hash(
                state["dir_id"]),
            "dir_loc_hash":
            _append_dir_loc_hash(directory),
            "log_loc_hash":
            _append_loc_hash(log_path),
            "entries": len(lines),
            "tail": _sha(lines[-1]) if lines
            else "0" * 64,
            "seq": int(state.get("seq") or 0),
            "head": state.get(
                "head",
                _genesis_head(state["dir_id"])),
            "domain": _append_domain(
                directory, path),
            "at": int(time.time()),
            "auth": "hmac-sha256"
            if derived_key is not None
            else "unauthenticated_no_key"}
    doc = dict(body)
    if derived_key is not None:
        doc["key_id"] = _key_id(derived_key)
        doc["mac"] = _receipt_mac(derived_key, body)
    path.parent.mkdir(parents=True, exist_ok=True,
                      mode=0o700)
    if path.is_symlink() or any(
            q.is_symlink() for q in path.parents):
        raise PublishRefused(
            "publish journal append receipt "
            "aliased; refusing")
    tmp = path.parent / (
        ".journal-receipt-tmp-"
        + secrets.token_hex(8))
    _raw_out = (json.dumps(
        doc, sort_keys=True,
        separators=(",", ":")) + "\n").encode()
    _write_fsync(tmp, _raw_out, 0o600)
    os.replace(tmp, path)
    state["append_receipt_writes_anchored"] = \
        _writes
    state["append_receipt_head_hash"] = \
        _sha(_raw_out)
    _fsync_dir(path.parent)
    return "+append_receipt_mirrored"


def _append_witness_value(directory, state,
                          derived_key,
                          _for_write=False):
    """(value, refusal|None, tail|None). Read-only."""
    try:
        path = _resolve_append_witness(directory)
    except PublishRefused as exc:
        return "configured_blocked", str(exc), None
    if path is None:
        if state is not None and state.get(
                "append_witness_seen"):
            return ("unconfigured_after_seen_named",
                    None, None)
        return "unconfigured_named_owed", None, None
    if state is None:
        try:
            _rpath = _resolve_append_receipt(
                directory,
                _resolve_append_witness(directory))
        except PublishRefused as exc:
            return "configured_blocked", str(exc), None
        if _rpath is not None and os.path.lexists(
                _rpath):
            return ("configured_blocked",
                    "publish journal append receipt "
                    "present but state absent "
                    "(identity reset vs receipt); "
                    "refusing -- restore state or "
                    "rotate log+receipt by operator "
                    "decision", None)
        # Genesis readers still see identity reset:
        # log loc memory for a different dir_id at
        # this path blocks status/guard/recover, not
        # only publish. Legacy /1 entries (no loc)
        # with any history are migration-unverified.
        try:
            _raw = _read_append_log(path)
            _entries = _parse_append_entries(
                _raw, derived_key)
        except PublishRefused as exc:
            return "configured_blocked", str(exc), None
        except OSError as exc:
            return ("configured_blocked",
                    "publish journal append witness "
                    f"unreadable: {exc}; refusing",
                    None)
        _lh = _append_dir_loc_hash(directory) \
            if directory is not None else None
        if any(_e.get("dir_loc_hash") == _lh
               for _e in _entries):
            return ("configured_blocked",
                    "publish journal append witness "
                    "identity reset at publish path "
                    "(log remembers a dir_id at this "
                    "location, state absent); "
                    "refusing -- restore original "
                    "state or rotate the log path "
                    "by operator decision", None)
        if _entries and not any(
                "dir_loc_hash" in _e
                for _e in _entries):
            return ("configured_migration_"
                    "unverified", None, None)
        return ("configured_genesis_unverified",
                None, None)
    _dh = _append_dir_hash(state["dir_id"])
    try:
        raw = _read_append_log(path)
        entries = _parse_append_entries(
            raw, derived_key, own_dir_hash=_dh)
    except PublishRefused as exc:
        return "configured_blocked", str(exc), None
    except OSError as exc:
        return ("configured_blocked",
                "publish journal append witness "
                f"unreadable: {exc}; refusing", None)
    tail = None
    for _e in entries:
        if _e["dir_id_hash"] == _dh:
            tail = _e
    # Identity reset at the same publish path: log
    # remembers a different dir_id at this loc after
    # (or instead of) ours -- deleting state+anchors
    # and republishing fresh no longer orphans
    # silently. Legacy /1 entries carry no loc and
    # cannot prove this (named residual).
    _loc_hash = _append_dir_loc_hash(directory) \
        if directory is not None else None
    _loc_entries = [
        _e for _e in entries
        if _e.get("dir_loc_hash") == _loc_hash]
    if _loc_entries and \
            _loc_entries[-1]["dir_id_hash"] != _dh:
        return ("configured_blocked",
                "publish journal append witness "
                "identity reset at publish path "
                "(log remembers a different dir_id "
                "at this location; state+anchors "
                "deleted/replaced); refusing -- "
                "restore original state or rotate "
                "the log path by operator decision",
                tail)
    # Checkpoint binding (state/10+anchor/8, whole-log
    # checkpoint rewritten after each append):
    # truncating the log below the checkpoint
    # (incl. removing the final entry), or rewriting
    # its prefix, blocks instead of behind-healing.
    # Coordinated restore+truncate to the checkpoint
    # remains named (independent domain owed).
    _loc_mismatch = (
        state.get("append_witness_loc_hash")
        is not None and state.get(
            "append_witness_loc_hash")
        != _append_loc_hash(path))
    _ckpt_n = None if _loc_mismatch else state.get(
        "append_witness_checkpoint_entries")
    _ckpt_tail = state.get(
        "append_witness_checkpoint_tail")
    if type(_ckpt_n) is int and _ckpt_n > 0:
        _lines = raw[:-1].split(b"\n") if raw else []
        if len(entries) < _ckpt_n or \
                _ckpt_n > len(_lines) or \
                _sha(_lines[_ckpt_n - 1]) != _ckpt_tail:
            return ("configured_blocked",
                    "publish journal append witness "
                    "log truncated/rewritten below "
                    f"checkpoint (checkpoint entries "
                    f"{_ckpt_n}, log entries "
                    f"{len(entries)}); refusing -- "
                    "restore the log or rotate the "
                    "log path by operator decision",
                    tail)
    state["_append_log_entries"] = len(entries)
    state["_append_checkpoint_exact"] = bool(
        type(_ckpt_n) is int and _ckpt_n > 0
        and _ckpt_n == len(entries))
    _lbe = int(state.get(
        "legacy_prefix_bound_entries") or 0)
    if _lbe > 0:
        _leg_now = [
            _l for _l, _e in zip(
                raw[:-1].split(b"\n") if raw else [],
                entries)
            if _e.get("schema") ==
            _APPEND_V1_SCHEMA]
        if len(_leg_now) != _lbe or _sha(
                b"\n".join(_leg_now)) != state.get(
                "legacy_prefix_bound_hash"):
            return ("configured_blocked",
                    "publish journal legacy prefix "
                    "bound marker mismatch (sticky "
                    "bound prefix truncated/rewritten "
                    "or /3 binding removed); "
                    "refusing", tail)
    _rval, _rref, _rseq, _rdom = \
        _append_receipt_check(
            directory, state, derived_key, raw,
            entries, path, _for_write=_for_write)
    state["_append_receipt"] = _rval
    state["_append_receipt_at_seq"] = _rseq
    state["_append_receipt_domain"] = _rdom
    if _rref is not None:
        return "configured_blocked", _rref, tail
    _cur = _append_tuple({
        "seq": state.get("seq", 0),
        "head": state.get(
            "head", _genesis_head(state["dir_id"])),
        "repair_epoch": state.get("repair_epoch", 0),
        "repair_count": state.get("repair_count", 0),
        "repair_head": state.get("repair_head") or
        _genesis_head(state["dir_id"])})
    if tail is None:
        if _cur[0] > 0 or (entries and not any(
                "dir_loc_hash" in _e
                for _e in entries)):
            # Legacy /1 log, no own tail: reset or
            # first wiring indistinguishable --
            # migration stamp, never clean genesis.
            return ("configured_migration_unverified",
                    None, None)
        return ("configured_genesis_unverified",
                None, None)
    _tail = _append_tuple(tail)
    _loc = state.get("append_witness_loc_hash")
    if _loc is not None and \
            _loc != _append_loc_hash(path):
        # Log path switched (prefix copy/truncation
        # laundering): migration, stamp on write.
        if _tail[0] > _cur[0]:
            pass  # ahead check below still blocks
        else:
            return ("configured_migration_"
                    "unverified", None, tail)
    if _tail == _cur:
        if state.get("_append_receipt") == \
                "configured_behind_heal_owed":
            return ("configured_behind_heal_owed",
                    None, tail)
        if state.get("_append_receipt") == \
                "configured_migration_unverified":
            return ("configured_migration_"
                    "unverified", None, tail)
        if derived_key is None:
            return ("configured_current_"
                    "unauthenticated_named", None, tail)
        try:
            _shared = bool(
                os.stat(path).st_mode & 0o022
                or os.stat(path.parent).st_mode
                & 0o022)
        except OSError:
            _shared = True
        return (("configured_current_keyed_"
                 "shared_writable_named"
                 if _shared else
                 "configured_current_keyed"),
                None, tail)
    # Ahead/fork: log remembers a state this
    # directory no longer has (snapshot restore /
    # token replay). allow_rollback never overrides
    # the append witness.
    if _tail[0] > _cur[0] or (
            _tail[0] == _cur[0]
            and _tail[1] != _cur[1]) or \
            _tail[2] > _cur[2] or (
            _tail[2] == _cur[2]
            and _tail[3] > _cur[3]) or (
            _tail[2] == _cur[2]
            and _tail[3] == _cur[3]
            and _tail[4] != _cur[4]):
        return ("configured_blocked",
                "publish journal append witness ahead/"
                "forked vs state (log seq "
                f"{_tail[0]} epoch {_tail[2]} count "
                f"{_tail[3]}, state seq {_cur[0]} "
                f"epoch {_cur[2]} count {_cur[3]}; "
                "coordinated snapshot restore/token "
                "replay); refusing -- allow_rollback "
                "does not override the append witness, "
                "restore current state or rotate the "
                "log path by operator decision", tail)
    if not state.get("append_witness_seen"):
        # First wiring with a behind/forked tail:
        # migration, never plain heal (retroactive
        # earning otherwise).
        return ("configured_migration_unverified",
                None, tail)
    return "configured_behind_heal_owed", None, tail


def _union_append_markers(state, anchors):
    """Union append markers from same-dir anchors
    into state (checkpoint/migration/loc/seen).
    Returns fork refusal string or None: equal-count
    checkpoint tail mismatch is a fork, never
    silently adopted/erased."""
    if state is None:
        return None
    for _w, a in anchors or []:
        if a is None or a.get("dir_id") != \
                state.get("dir_id"):
            continue
        if a.get("append_witness_seen"):
            state["append_witness_seen"] = True
        if a.get("append_receipt_seen"):
            state["append_receipt_seen"] = True
            _ars = a.get("append_receipt_at_seq")
            if type(_ars) is int:
                _cur_ars = state.get(
                    "append_receipt_at_seq")
                state["append_receipt_at_seq"] = (
                    _ars if type(_cur_ars) is not int
                    else min(_cur_ars, _ars))
        _aw = a.get(
            "append_receipt_writes_anchored")
        if type(_aw) is int and _aw > 0:
            state.setdefault(
                "_anchored_lag_heads", []).append(
                (_aw, a.get(
                    "append_receipt_head_hash")))
        if type(_aw) is int and _aw > int(
                state.get(
                    "append_receipt_writes_"
                    "anchored") or 0):
            state["append_receipt_writes_"
                  "anchored"] = _aw
            state["append_receipt_head_hash"] = \
                a.get("append_receipt_head_hash")
        elif type(_aw) is int and _aw > 0 and \
                _aw == int(state.get(
                    "append_receipt_writes_"
                    "anchored") or 0) and a.get(
                    "append_receipt_head_hash") != \
                state.get(
                    "append_receipt_head_hash"):
            return ("publish journal append receipt "
                    "anchored head fork vs anchor; "
                    "refusing")
        _lbe = a.get("legacy_prefix_bound_entries")
        if type(_lbe) is int and _lbe > int(
                state.get(
                    "legacy_prefix_bound_entries")
                or 0):
            state["legacy_prefix_bound_entries"] = \
                _lbe
            state["legacy_prefix_bound_hash"] = \
                a.get("legacy_prefix_bound_hash")
        elif type(_lbe) is int and _lbe > 0 and \
                _lbe == int(state.get(
                    "legacy_prefix_bound_entries")
                    or 0) and a.get(
                    "legacy_prefix_bound_hash") != \
                state.get("legacy_prefix_bound_hash"):
            return ("publish journal legacy prefix "
                    "bound fork vs anchor; refusing")
        _am = a.get("append_witness_migration_at_seq")
        if type(_am) is int:
            state["append_witness_migration_at_seq"] \
                = max(state.get(
                    "append_witness_migration_at_seq")
                    or 0, _am)
        if not state.get("append_witness_loc_hash") \
                and a.get("append_witness_loc_hash"):
            state["append_witness_loc_hash"] = \
                a["append_witness_loc_hash"]
        _acn = a.get(
            "append_witness_checkpoint_entries")
        _scn = int(state.get(
            "append_witness_checkpoint_entries") or 0)
        if type(_acn) is int and _acn > _scn:
            state["append_witness_checkpoint_"
                  "entries"] = _acn
            state["append_witness_checkpoint_tail"] \
                = a.get(
                    "append_witness_checkpoint_tail")
        elif type(_acn) is int and _acn == _scn \
                and _acn > 0 and a.get(
                    "append_witness_checkpoint_tail") \
                != state.get(
                    "append_witness_checkpoint_tail"):
            return ("publish journal append witness "
                    "checkpoint fork (equal entries, "
                    "different tail vs anchor); "
                    "refusing")
    return None


def _check_append_witness(directory, state,
                          derived_key):
    _val, refusal, _tail = _append_witness_value(
        directory, state, derived_key)
    if refusal is not None:
        raise PublishRefused(refusal)
    return _val


def _append_witness_append(directory, state,
                           derived_key):
    """Append current tuple if changed; returns
    suffix. Caller (_write_anchors) already set
    seen/migration markers. Log flock serializes
    publishers sharing one log; chain re-verified
    under the lock before appending."""
    path = _resolve_append_witness(directory)
    if path is None:
        return ""
    _val, refusal, _tail = _append_witness_value(
        directory, state, derived_key,
        _for_write=True)
    if refusal is not None:
        raise PublishRefused(refusal)
    try:
        path.parent.mkdir(parents=True,
                          exist_ok=True, mode=0o700)
        if path.is_symlink() or any(
                q.is_symlink() for q in path.parents):
            raise PublishRefused(
                "publish journal append witness "
                "aliased; refusing")
        fd = os.open(str(path),
                     os.O_RDWR | os.O_CREAT
                     | os.O_APPEND
                     | getattr(os, "O_NOFOLLOW", 0),
                     0o600)
        _fst = os.fstat(fd)
        if not _stat.S_ISREG(_fst.st_mode) or \
                _fst.st_nlink != 1:
            os.close(fd)
            raise PublishRefused(
                "publish journal append witness "
                "aliased; refusing")
    except PublishRefused:
        raise
    except OSError as exc:
        raise PublishRefused(
            "publish journal append witness write "
            f"failed ({exc}); journal kept where "
            "present, recovery owed") from exc
    try:
        _deadline = time.time() + 5
        while True:
            try:
                fcntl.flock(
                    fd, fcntl.LOCK_EX
                    | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= _deadline:
                    raise PublishRefused(
                        "publish journal append "
                        "witness log lock timeout; "
                        "refusing -- stuck holder, "
                        "journal kept where present")
                time.sleep(0.05)
        os.lseek(fd, 0, os.SEEK_SET)
        raw = b""
        while True:
            _chunk = os.read(fd, 1 << 20)
            if not _chunk:
                break
            raw += _chunk
            if len(raw) > _APPEND_MAX_BYTES:
                raise PublishRefused(
                    "publish journal append witness "
                    "log over 64MiB cap; refusing")
        _dh = _append_dir_hash(state["dir_id"])
        entries = _parse_append_entries(
            raw, derived_key, own_dir_hash=_dh)
        _lh = _append_dir_loc_hash(directory)
        _loc_e = [_e for _e in entries
                  if _e.get("dir_loc_hash") == _lh]
        if _loc_e and \
                _loc_e[-1]["dir_id_hash"] != _dh:
            raise PublishRefused(
                "publish journal append witness "
                "identity reset at publish path "
                "under log lock; refusing")
        _ckn = state.get(
            "append_witness_checkpoint_entries")
        if type(_ckn) is int and _ckn > 0 and \
                state.get(
                    "append_witness_loc_hash") == \
                _append_loc_hash(path):
            _lines = raw[:-1].split(b"\n") \
                if raw else []
            if len(entries) < _ckn or \
                    _sha(_lines[_ckn - 1]) != \
                    state.get(
                        "append_witness_"
                        "checkpoint_tail"):
                raise PublishRefused(
                    "publish journal append witness "
                    "log truncated/rewritten below "
                    "checkpoint under log lock; "
                    "refusing")
        tail = None
        for _e in entries:
            if _e["dir_id_hash"] == _dh:
                tail = _e
        _cur = _append_tuple({
            "seq": state.get("seq", 0),
            "head": state.get(
                "head",
                _genesis_head(state["dir_id"])),
            "repair_epoch": state.get(
                "repair_epoch", 0),
            "repair_count": state.get(
                "repair_count", 0),
            "repair_head": state.get("repair_head")
            or _genesis_head(state["dir_id"])})
        _leg_now = [
            _l for _l, _e in zip(
                raw[:-1].split(b"\n") if raw else [],
                entries)
            if _e.get("schema") ==
            _APPEND_V1_SCHEMA]
        _bound = tail is not None and \
            tail.get("schema") == \
            _APPEND_V3_SCHEMA and \
            tail.get("legacy_prefix_entries") == \
            len(_leg_now)
        if tail is not None and \
                _append_tuple(tail) == _cur and \
                (not _leg_now or _bound):
            _lines_now = raw[:-1].split(b"\n") \
                if raw else []
            state["_append_exact_checkpoint"] = (
                len(_lines_now),
                _sha(_lines_now[-1])
                if _lines_now else None)
            return ("+append_witness_current"
                    + _write_append_receipt(
                        directory, state,
                        derived_key, path))
        if tail is not None:
            _t = _append_tuple(tail)
            if _t[0] > _cur[0] or (
                    _t[0] == _cur[0]
                    and _t[1] != _cur[1]) or \
                    _t[2] > _cur[2] or (
                    _t[2] == _cur[2]
                    and _t[3] > _cur[3]) or (
                    _t[2] == _cur[2]
                    and _t[3] == _cur[3]
                    and _t[4] != _cur[4]):
                raise PublishRefused(
                    "publish journal append witness "
                    "ahead/forked vs state under log "
                    "lock; refusing")
        _leg_lines = [
            _l for _l, _e in zip(
                raw[:-1].split(b"\n") if raw else [],
                entries)
            if _e.get("schema") == _APPEND_V1_SCHEMA]
        body = {"schema": (_APPEND_V3_SCHEMA
                           if _leg_lines
                           else _APPEND_SCHEMA),
                "dir_id_hash": _dh,
                "seq": _cur[0], "head": _cur[1],
                "repair_epoch": _cur[2],
                "repair_count": _cur[3],
                "repair_head": _cur[4],
                "dir_loc_hash":
                _append_dir_loc_hash(directory),
                "domain": _append_domain(
                    directory, path),
                "prev": _sha(raw[:-1].split(b"\n")[-1])
                if raw else "0" * 64,
                "at": int(time.time()),
                "auth": "hmac-sha256"
                if derived_key is not None
                else "unauthenticated_no_key"}
        if _leg_lines:
            body["legacy_prefix_entries"] = \
                len(_leg_lines)
            body["legacy_prefix_hash"] = _sha(
                b"\n".join(_leg_lines))
        doc = dict(body)
        if derived_key is not None:
            doc["key_id"] = _key_id(derived_key)
            doc["mac"] = _append_entry_mac(
                derived_key, body)
        line = (json.dumps(doc, sort_keys=True,
                           separators=(",", ":"),
                           allow_nan=False)
                + "\n").encode()
        _off = 0
        while _off < len(line):
            _n = os.write(fd, line[_off:])
            if _n <= 0:
                raise PublishRefused(
                    "publish journal append witness "
                    "short write; refusing")
            _off += _n
        os.fsync(fd)
        _fsync_dir(path.parent)
        state["_append_exact_checkpoint"] = (
            len(entries) + 1, _sha(line[:-1]))
        return ("+append_witness_anchored"
                + _write_append_receipt(
                    directory, state, derived_key,
                    path))
    except PublishRefused:
        raise
    except OSError as exc:
        raise PublishRefused(
            "publish journal append witness write "
            f"failed ({exc}); journal kept where "
            "present, recovery owed") from exc
    finally:
        os.close(fd)


def _heal_ancestry_verified(state, anchor):
    """True iff the last (seq delta) seen-ledger hashes
    chain anchor head -> state head in some order
    (stored order tried first; permutations bounded).
    Proves ancestry of the heal, not authorship --
    anchor_auth naming still applies."""
    delta = state.get("seq", 0) - anchor["seq"]
    seen = state.get("seen") or []
    if delta <= 0:
        return False
    if len(seen) < delta and \
            not state.get("_legacy_schema"):
        # Prune checkpoint boundary: anchor head is a
        # segment head chaining via kept digests.
        _prev_upto = 0
        for seg in state.get("pruned_segments") or []:
            _heads = seg.get("heads")
            if type(_heads) is list and \
                    _prev_upto < anchor["seq"] <= \
                    seg.get("upto_seq", 0) and \
                    len(_heads) == seg.get("count") and \
                    _heads[anchor["seq"]
                           - _prev_upto - 1] == \
                    anchor["head"]:
                # Non-boundary pruned ancestry: per-entry
                # heads chain anchor -> segment head ->
                # kept digests -> current head.
                head = anchor["head"]
                for _h in _heads[anchor["seq"]
                                 - _prev_upto:]:
                    head = _h
                if head != seg.get("head"):
                    return False
                kept = seen[-(state.get("seq", 0)
                               - seg["upto_seq"]):] \
                    if state.get("seq", 0) > \
                    seg["upto_seq"] else []
                for i, e in enumerate(kept):
                    head = head_chain_next(
                        head, e["txid_sha256"],
                        seg["upto_seq"] + i + 1)
                if head == state.get("head"):
                    return True
            _prev_upto = seg.get("upto_seq", _prev_upto)
            if seg.get("upto_seq") == anchor["seq"] \
                    and seg.get("head") == anchor["head"]:
                kept = seen[-(state.get("seq", 0)
                               - anchor["seq"]):] \
                    if state.get("seq", 0) > anchor["seq"] \
                    else []
                head = anchor["head"]
                for i, e in enumerate(kept):
                    head = head_chain_next(
                        head, e["txid_sha256"],
                        anchor["seq"] + i + 1)
                if head == state.get("head"):
                    return True
        return False
    hashes = [e["txid_sha256"] for e in seen[-delta:]]
    orders = [tuple(hashes)]
    if 1 < delta <= 6:
        orders += [o for o in permutations(hashes)
                   if o != orders[0]]
    for order in orders:
        head = anchor["head"]
        for i, digest in enumerate(order):
            head = hashlib.sha256(
                _ANCHOR_DOMAIN + head.encode() + b"\x00"
                + digest.encode() + b"\x00"
                + str(anchor["seq"] + i + 1).encode()
            ).hexdigest()
        if head == state.get("head"):
            return True
    return False


def _preflight_external(directory, anchor_path=None):
    """Refuse before staging/swap when the external
    anchor cannot be written (parent/file permission),
    instead of failing at completion after the swap.
    ENOSPC-class failures cannot be probed and remain
    journal-kept recovery-owed at completion."""
    _append = _resolve_append_witness(directory)
    if _append is not None:
        _anc = _append.parent
        while not os.path.lexists(_anc) and \
                _anc.parent != _anc:
            _anc = _anc.parent
        if not _anc.is_dir() or not os.access(
                _anc, os.W_OK | os.X_OK) or (
                os.path.lexists(_append)
                and not os.access(
                    _append, os.W_OK)):
            raise PublishRefused(
                "publish journal append witness not "
                "writable preflight; refusing before "
                "any swap -- repair the log path")
    _receipt = _resolve_append_receipt(
        directory, _append)
    if _receipt is not None:
        _anc = _receipt.parent
        while not os.path.lexists(_anc) and \
                _anc.parent != _anc:
            _anc = _anc.parent
        if not _anc.is_dir() or not os.access(
                _anc, os.W_OK | os.X_OK):
            raise PublishRefused(
                "publish journal append receipt "
                "not writable preflight; refusing "
                "before any swap")
    ext, source = _resolve_external_anchor(
        anchor_path, directory)
    if ext is None:
        return
    if not os.access(ext.parent, os.W_OK | os.X_OK) \
            or (os.path.lexists(ext)
                and not os.access(ext, os.W_OK)):
        raise PublishRefused(
            f"publish journal external anchor not "
            f"writable preflight ({source}: {ext}); "
            "refusing before any swap -- repair the "
            "anchor path or explicitly opt out with "
            "GS_PUBLISH_JOURNAL_ANCHOR_PATH=none")


def _parse_anchor(raw, derived_key, allow_unauthenticated):
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc
    try:
        doc = json.loads(raw.decode("utf-8"),
                         object_pairs_hook=_no_dupes)
    except (ValueError, UnicodeDecodeError,
            RecursionError) as exc:
        raise PublishRefused(
            f"publish journal anchor unreadable: {exc}; "
            "refusing -- operator repair: verify state, "
            "then remove the anchor and recover with "
            "allow_rollback=True") from exc
    if type(doc) is not dict \
            or doc.get("schema") not in (
                _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA, _ANCHOR_V7_SCHEMA,
                _ANCHOR_V6_SCHEMA, _ANCHOR_V5_SCHEMA,
                _ANCHOR_V4_SCHEMA,
                _ANCHOR_V3_SCHEMA,
                _ANCHOR_V2_SCHEMA,
                _ANCHOR_V1_SCHEMA) \
            or type(doc.get("dir_id")) is not str \
            or not re.fullmatch(r"[0-9a-f]{32}",
                                doc["dir_id"]) \
            or type(doc.get("dir_binding")) is not str \
            or not _SHA_RE.fullmatch(doc["dir_binding"]) \
            or type(doc.get("seq")) is not int \
            or isinstance(doc["seq"], bool) \
            or doc["seq"] < 0 \
            or type(doc.get("head")) is not str \
            or not _SHA_RE.fullmatch(doc["head"]) \
            or type(doc.get("updated_at")) is not int \
            or isinstance(doc["updated_at"], bool) \
            or doc["updated_at"] < 0 \
            or set(doc) not in (
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at", "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "repair_head", "repair_count"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "repair_head", "repair_count",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq",
                 "append_receipt_seen",
                 "append_receipt_at_seq",
                 "legacy_prefix_bound_entries",
                 "legacy_prefix_bound_hash"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq",
                 "append_receipt_seen",
                 "append_receipt_at_seq",
                 "legacy_prefix_bound_entries",
                 "legacy_prefix_bound_hash",
                 "mac", "key_id"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq",
                 "append_receipt_seen",
                 "append_receipt_at_seq",
                 "legacy_prefix_bound_entries",
                 "legacy_prefix_bound_hash",
                 "append_receipt_writes_anchored",
                 "append_receipt_head_hash"},
                {"schema", "dir_id", "dir_binding", "seq",
                 "head", "updated_at",
                 "external_anchor_seen", "witness_seen",
                 "witness_migration_at_seq",
                 "witness_home_shared_seen",
                 "witness_loc_hash",
                 "ancestor_placement_at_seq",
                 "ancestor_placement_loc_hash",
                 "ancestor_placement_weakened_at_seq",
                 "bloom_repair_receipt_hashes",
                 "bloom_repair_tombstone_keys",
                 "repair_head", "repair_count",
                 "repair_epoch", "repair_epoch_anchor",
                 "repair_chain_base",
                 "repair_chain_base_count",
                 "repair_chain_hashes",
                 "repair_legacy_base_seen",
                 "pre7_pruned_keys_seen",
                 "append_witness_seen",
                 "append_witness_migration_at_seq",
                 "append_witness_loc_hash",
                 "append_witness_checkpoint_entries",
                 "append_witness_checkpoint_tail",
                 "append_witness_domain",
                 "append_witness_domain_at_seq",
                 "append_receipt_seen",
                 "append_receipt_at_seq",
                 "legacy_prefix_bound_entries",
                 "legacy_prefix_bound_hash",
                 "append_receipt_writes_anchored",
                 "append_receipt_head_hash",
                 "mac", "key_id"}):
        raise PublishRefused(
            "publish journal anchor schema junk; "
            "refusing -- operator repair: verify state, "
            "then remove the anchor and recover with "
            "allow_rollback=True")
    if doc["schema"] in (_ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                          _ANCHOR_V7_SCHEMA, _ANCHOR_V6_SCHEMA,
                          _ANCHOR_V5_SCHEMA,
                          _ANCHOR_V4_SCHEMA,
                          _ANCHOR_V3_SCHEMA):
        # /5: + searchable tombstone keys; /4:
        # placement stamp + repair receipt hashes
        # REQUIRED; /3 markers REQUIRED -- an old
        # writer refuses instead of dropping them.
        _mig = doc.get("witness_migration_at_seq")
        _loc = doc.get("witness_loc_hash")
        if "witness_migration_at_seq" not in doc \
                or type(doc.get("external_anchor_seen")) \
                is not bool or type(
                    doc.get("witness_seen")) is not bool \
                or type(doc.get(
                    "witness_home_shared_seen")) \
                is not bool \
                or not (_loc is None or (
                    type(_loc) is str
                    and _SHA_RE.fullmatch(_loc))) \
                or not (_mig is None or (
                    type(_mig) is int
                    and not isinstance(_mig, bool)
                    and 0 <= _mig <= doc["seq"])):
            raise PublishRefused(
                "publish journal anchor marker junk; "
                "refusing")
        _new = ("ancestor_placement_at_seq",
                "ancestor_placement_loc_hash",
                "ancestor_placement_weakened_at_seq",
                "bloom_repair_receipt_hashes",
                "repair_head", "repair_count")
        if doc["schema"] in (_ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                              _ANCHOR_V7_SCHEMA, _ANCHOR_V6_SCHEMA,
                              _ANCHOR_V5_SCHEMA,
                              _ANCHOR_V4_SCHEMA):
            _ps = doc.get("ancestor_placement_at_seq")
            _pl = doc.get(
                "ancestor_placement_loc_hash")
            _pw = doc.get(
                "ancestor_placement_weakened_at_seq")
            _amig = doc.get(
                "append_witness_migration_at_seq")
            _aloc = doc.get("append_witness_loc_hash")
            _ckpt_n = doc.get(
                "append_witness_checkpoint_entries")
            _ckpt_t = doc.get(
                "append_witness_checkpoint_tail")
            _append_junk = (
                doc["schema"] in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA, _ANCHOR_V7_SCHEMA)
                and (type(doc.get(
                         "append_witness_seen"))
                     is not bool
                     or not (_amig is None or (
                         type(_amig) is int
                         and not isinstance(_amig, bool)
                         and 0 <= _amig <= doc["seq"]))
                     or not (_aloc is None or (
                         type(_aloc) is str
                         and _SHA_RE.fullmatch(_aloc))))) or (
                doc["schema"] in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA)
                and (type(_ckpt_n) is not int
                     or isinstance(_ckpt_n, bool)
                     or _ckpt_n < 0
                     or not (_ckpt_t is None or (
                         type(_ckpt_t) is str
                         and _SHA_RE.fullmatch(_ckpt_t)))
                     or ((_ckpt_n == 0) !=
                         (_ckpt_t is None))
                     or not (
                         doc.get(
                             "append_witness_domain")
                         is None or (
                             type(doc.get(
                                 "append_witness_"
                                 "domain")) is str
                             and re.fullmatch(
                                 r"[a-z0-9][a-z0-9_.-]"
                                 r"{0,159}",
                                 doc["append_witness_"
                                     "domain"]))))) or (
                doc["schema"] not in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA)
                and "append_witness_checkpoint_entries"
                in doc) or (
                doc["schema"] in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA)
                and not (
                    doc.get(
                        "append_witness_domain_at_seq")
                    is None or (
                        type(doc.get(
                            "append_witness_domain_"
                            "at_seq")) is int
                        and not isinstance(doc.get(
                            "append_witness_domain_"
                            "at_seq"), bool)
                        and 0 <= doc[
                            "append_witness_domain_"
                            "at_seq"] <= doc["seq"]))) or (
                doc["schema"] in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA)
                and (type(doc.get(
                         "append_receipt_seen"))
                     is not bool
                     or not (doc.get(
                         "append_receipt_at_seq")
                         is None or (
                         type(doc.get(
                             "append_receipt_at_seq"))
                         is int and not isinstance(
                             doc["append_receipt_"
                                 "at_seq"], bool)
                         and 0 <= doc[
                             "append_receipt_at_seq"]
                         <= doc["seq"]))
                     or type(doc.get(
                         "legacy_prefix_bound_entries"))
                     is not int
                     or isinstance(doc[
                         "legacy_prefix_bound_entries"],
                         bool)
                     or doc["legacy_prefix_bound_"
                            "entries"] < 0
                     or not (doc.get(
                         "legacy_prefix_bound_hash")
                         is None or (
                         type(doc.get(
                             "legacy_prefix_bound_hash"))
                         is str and _SHA_RE.fullmatch(
                             doc["legacy_prefix_"
                                 "bound_hash"])))
                     or ((doc["legacy_prefix_bound_"
                               "entries"] == 0) !=
                         (doc.get(
                             "legacy_prefix_bound_hash")
                          is None)))) or (
                doc["schema"] not in (
                    _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA)
                and "append_receipt_seen" in doc) or (
                doc["schema"] == _ANCHOR_SCHEMA
                and (type(doc.get(
                         "append_receipt_writes_"
                         "anchored")) is not int
                     or isinstance(doc[
                         "append_receipt_writes_"
                         "anchored"], bool)
                     or doc["append_receipt_writes_"
                            "anchored"] < 0
                     or doc["append_receipt_writes_"
                            "anchored"] > 1000000000
                     or not (doc.get(
                         "append_receipt_head_hash")
                         is None or (type(doc.get(
                             "append_receipt_head_"
                             "hash")) is str
                             and _SHA_RE.fullmatch(
                                 doc["append_receipt_"
                                     "head_hash"])))
                     or ((doc["append_receipt_writes_"
                               "anchored"] == 0) !=
                         (doc.get(
                             "append_receipt_head_"
                             "hash") is None)))) or (
                doc["schema"] != _ANCHOR_SCHEMA
                and "append_receipt_writes_anchored"
                in doc)
            if not all(k in doc for k in _new) or \
                    not (_ps is None or (
                        type(_ps) is int
                        and not isinstance(_ps, bool)
                        and 0 <= _ps <= doc["seq"])) or \
                    not (_pl is None or (
                        type(_pl) is str
                        and _SHA_RE.fullmatch(_pl))) or \
                    ((_ps is None) != (_pl is None)) or \
                    not (_pw is None or (
                        type(_pw) is int
                        and not isinstance(_pw, bool)
                        and 0 <= _pw <= doc["seq"])) or \
                    not _valid_hash_list(
                        doc.get(
                            "bloom_repair_receipt_hashes"),
                        _REPAIR_CAP) or \
                    (doc["schema"] in (
                         _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                         _ANCHOR_V7_SCHEMA,
                         _ANCHOR_V6_SCHEMA,
                         _ANCHOR_V5_SCHEMA)
                     and not _valid_hash_list(
                         doc.get(
                             "bloom_repair_"
                             "tombstone_keys"),
                         _REPAIR_CAP)) or \
                    (doc["schema"] == _ANCHOR_V4_SCHEMA
                     and "bloom_repair_tombstone_keys"
                     in doc) or \
                    (doc["schema"] in (
                         _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                         _ANCHOR_V7_SCHEMA,
                         _ANCHOR_V6_SCHEMA)
                     and not _valid_repair_epoch(doc)) or \
                    (doc["schema"] not in (
                         _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                         _ANCHOR_V7_SCHEMA,
                         _ANCHOR_V6_SCHEMA)
                     and "repair_epoch" in doc) or \
                    _append_junk or \
                    (doc["schema"] not in (
                         _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                         _ANCHOR_V7_SCHEMA)
                     and "append_witness_seen" in doc) or \
                    type(doc.get("repair_head")) is not str \
                    or not _SHA_RE.fullmatch(
                        doc["repair_head"]) or \
                    type(doc.get("repair_count")) is not int \
                    or isinstance(
                        doc["repair_count"], bool) \
                    or doc["repair_count"] < 0:
                raise PublishRefused(
                    "publish journal anchor placement/"
                    "receipt junk; refusing")
        elif any(k in doc for k in _new) or \
                "bloom_repair_tombstone_keys" in doc or \
                "append_witness_seen" in doc or \
                "repair_epoch" in doc:
            raise PublishRefused(
                "publish journal anchor legacy "
                "placement junk; refusing")
    elif doc["schema"] == _ANCHOR_V2_SCHEMA:
        if type(doc.get("external_anchor_seen")) \
                is not bool or (
                "witness_seen" in doc and type(
                    doc["witness_seen"]) is not bool) or \
                "witness_migration_at_seq" in doc or \
                "witness_home_shared_seen" in doc or \
                "witness_loc_hash" in doc or \
                "ancestor_placement_at_seq" in doc or \
                "bloom_repair_receipt_hashes" in doc:
            raise PublishRefused(
                "publish journal anchor marker junk; "
                "refusing")
    elif "external_anchor_seen" in doc or \
            "witness_seen" in doc or \
            "witness_migration_at_seq" in doc or \
            "witness_home_shared_seen" in doc or \
            "witness_loc_hash" in doc or \
            "ancestor_placement_at_seq" in doc or \
            "bloom_repair_receipt_hashes" in doc:
        raise PublishRefused(
            "publish journal anchor legacy marker junk; "
            "refusing")
    if "mac" in doc:
        body = {k: doc[k] for k in doc
                if k not in ("mac", "key_id",
                             "anchor_auth")}
        verified = derived_key is not None and \
            doc["key_id"] == _key_id(derived_key) and \
            type(doc["mac"]) is str and \
            hmac.compare_digest(
                doc["mac"],
                _anchor_mac(derived_key, body))
        if not verified:
            if not allow_unauthenticated:
                raise PublishRefused(
                    "publish journal anchor authenticated "
                    "but unverifiable; refusing")
            doc["anchor_auth"] = \
                "authenticated_unverified_override"
        else:
            doc["anchor_auth"] = "hmac-sha256"
    elif derived_key is not None:
        if not allow_unauthenticated:
            raise PublishRefused(
                "publish journal anchor unauthenticated "
                "while a key is available (downgrade); "
                "refusing -- operator may pass "
                "allow_unauthenticated=True")
        doc["anchor_auth"] = \
            "unauthenticated_downgrade_override"
    else:
        doc["anchor_auth"] = "unauthenticated_no_key"
    doc.setdefault("external_anchor_seen", False)
    doc.setdefault("witness_seen", False)
    doc.setdefault("witness_migration_at_seq", None)
    doc.setdefault("ancestor_placement_at_seq", None)
    doc.setdefault("ancestor_placement_loc_hash", None)
    doc.setdefault(
        "ancestor_placement_weakened_at_seq", None)
    doc.setdefault("bloom_repair_receipt_hashes", [])
    doc.setdefault("bloom_repair_tombstone_keys", [])
    doc.setdefault("repair_head", None)
    doc.setdefault("repair_count", 0)
    doc.setdefault("repair_epoch", 0)
    doc.setdefault("repair_epoch_anchor", None)
    doc.setdefault("repair_legacy_base_seen", False)
    doc.setdefault("pre7_pruned_keys_seen", False)
    doc.setdefault("append_witness_seen", False)
    doc.setdefault(
        "append_witness_migration_at_seq", None)
    doc.setdefault("append_witness_loc_hash", None)
    doc.setdefault(
        "append_witness_checkpoint_entries", 0)
    doc.setdefault(
        "append_witness_checkpoint_tail", None)
    doc.setdefault("append_witness_domain", None)
    doc.setdefault(
        "append_witness_domain_at_seq", None)
    doc.setdefault("append_receipt_seen", False)
    doc.setdefault("append_receipt_at_seq", None)
    doc.setdefault("legacy_prefix_bound_entries", 0)
    doc.setdefault("legacy_prefix_bound_hash", None)
    doc.setdefault(
        "append_receipt_writes_anchored", 0)
    doc.setdefault("append_receipt_head_hash", None)
    if doc["schema"] in (_ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA,
                         _ANCHOR_V7_SCHEMA, _ANCHOR_V6_SCHEMA) and \
            not _repair_chain_recomputes(doc):
        raise PublishRefused(
            "publish journal anchor repair chain "
            "recomputation mismatch; refusing")
    if "repair_chain_base" not in doc:
        doc["repair_chain_base"] = \
            doc.get("repair_head")
        doc["repair_chain_base_count"] = int(
            doc.get("repair_count") or 0)
        doc["repair_chain_hashes"] = []
        doc["_repair_chain_legacy_base"] = \
            doc["repair_chain_base_count"] > 0
    return doc


def _load_anchors(directory, derived_key, dir_fd,
                  allow_unauthenticated=None,
                  anchor_path=None, state=None):
    """[(where, anchor_doc)] for in-dir + external."""
    if allow_unauthenticated is None:
        allow_unauthenticated = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED") \
            == "1"
    out = []
    if dir_fd is not None:
        if _exists_at(dir_fd, ANCHOR_NAME):
            if not _regular_at(dir_fd, ANCHOR_NAME):
                raise PublishRefused(
                    "publish journal anchor aliased; "
                    "refusing")
            out.append(("in_dir", _parse_anchor(
                _read_at(dir_fd, ANCHOR_NAME),
                derived_key, allow_unauthenticated)))
    elif os.path.lexists(directory / ANCHOR_NAME):
        if not _regular(directory / ANCHOR_NAME):
            raise PublishRefused(
                "publish journal anchor aliased; refusing")
        out.append(("in_dir", _parse_anchor(
            (directory / ANCHOR_NAME).read_bytes(),
            derived_key, allow_unauthenticated)))
    if not any(w == "in_dir" for w, _ in out):
        out.append(("in_dir_missing", None))
    ext, source = _resolve_external_anchor(
        anchor_path, directory)
    if ext is not None:
        if os.path.lexists(ext):
            out.append(("external", _parse_anchor(
                ext.read_bytes(), derived_key,
                allow_unauthenticated)))
        else:
            out.append(("external_missing", None))
    elif source.startswith(
            "external_default_unavailable"):
        # Unavailable default after completions must not
        # launder a deleted default anchor: missing
        # entry refuses at seq>0 like any deletion.
        out.append(("external_missing", None))
    if source.startswith("external_optout") or (
            ext is not None
            and source.startswith("external_configured")
            and not os.path.lexists(ext)):
        # Surviving default sibling is still checked
        # under opt-out (ahead/fork refuses) and proves
        # configured-anchor migration vs deletion.
        default = default_external_anchor_path(directory)
        if default is not None and os.path.lexists(
                default) and default != ext:
            _validate_external_path(default, directory)
            out.append((
                "external_default_sibling_present",
                _parse_anchor(
                    default.read_bytes(), derived_key,
                    allow_unauthenticated)))
    wpath, _wsrc = _witness_path(
        directory, (state or {}).get("dir_id"))
    if wpath is not None:
        if os.path.lexists(wpath):
            if not _regular(wpath):
                raise PublishRefused(
                    "publish journal witness anchor "
                    "aliased; refusing")
            out.append(("witness", _parse_anchor(
                wpath.read_bytes(), derived_key,
                allow_unauthenticated)))
        else:
            out.append(("witness_missing", None))
    elif _wsrc != "witness_unconfigured":
        out.append(("witness_genesis_unknown", None))
    elif state is not None and \
            state.get("witness_seen"):
        out.append((
            "witness_unconfigured_after_seen", None))
    return out


def witness_home_repair_token(
        derived_key, dir_id, old_loc_hash,
        new_loc_hash, seq, head, repair_head=None,
        repair_count=0, repair_epoch=0,
        repair_epoch_anchor=None,
        markers=(False, False)):
    if derived_key is None:
        return None
    msg = b"\x00".join((
        b"witness-home-repair-v2",
        str(dir_id).encode(),
        str(old_loc_hash or "").encode(),
        str(new_loc_hash or "").encode(),
        str(seq or 0).encode(),
        str(head or "").encode(),
        str(repair_head or "").encode(),
        str(repair_count or 0).encode(),
        str(repair_epoch or 0).encode(),
        str(repair_epoch_anchor or "").encode(),
        str(bool(markers and markers[0])).encode(),
        str(bool(markers and len(markers) > 1
                 and markers[1])).encode()))
    return hmac.new(derived_key, msg,
                    hashlib.sha256).hexdigest()


def _check_anchor(directory, state, anchors,
                  allow_rollback=None,
                  allow_unbound=None, dir_fd=None,
                  anchor_path=None, _repair_ok=False,
                  _derived_key=None):
    """Monotonic check. Returns anchor_mode string.
    Anchor ahead of state = snapshot restore/rollback;
    equal seq different head = fork; anchor with no
    state = state deleted. All refuse unless explicit
    allow_rollback (tri-state env), named override."""
    if allow_rollback is not None and \
            type(allow_rollback) is not bool:
        raise PublishRefused(
            "allow_rollback junk (exact bool only)")
    rollback_env = os.environ.get(
        "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK") == "1"
    rollback_source = "explicit"
    if allow_rollback is None:
        allow_rollback = rollback_env
        rollback_source = "env_persistent"
    if allow_unbound is None:
        allow_unbound = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND") == "1"
    _ext, source = _resolve_external_anchor(
        anchor_path, directory)
    suffix = _anchor_source_suffix(source)
    armed = ""
    if rollback_env and allow_rollback:
        armed = "+allow_rollback_env_armed"
    elif rollback_env and not allow_rollback:
        armed = "+allow_rollback_env_vetoed"
    def _ovr(name):
        return f"{name}_override_{rollback_source}"
    real = [(w, a) for w, a in anchors if a is not None]
    marker_seen = bool(state and state.get(
        "external_anchor_seen")) or any(
            a.get("external_anchor_seen")
            for _w, a in real)
    witness_marker = bool(state and state.get(
        "witness_seen")) or any(
            a.get("witness_seen") for _w, a in real)
    _mig_vals = [v for v in (
        [(state or {}).get(
            "witness_migration_at_seq")]
        + [a.get("witness_migration_at_seq")
           for _w, a in real]) if type(v) is int]
    witness_migration_at = max(_mig_vals) \
        if _mig_vals else None
    def _agreeing(where):
        return state is not None and any(
            w == where and a is not None
            and a["dir_id"] == state["dir_id"]
            and a["seq"] <= state.get("seq", 0)
            and (a["head"] == state.get("head")
                 if a["seq"] == state.get("seq", 0)
                 else _heal_ancestry_verified(state, a))
            for w, a in anchors)
    if not real and state is None:
        # Genesis honesty: no state, no anchor anywhere
        # is indistinguishable from all deleted.
        return ("anchor_genesis_unverified+" + suffix
                + armed)
    modes = []
    for where, anchor in anchors:
        if anchor is None:
            # Configured/in-dir anchor absent. Genesis
            # (seq 0, nothing completed) creates it;
            # after completions absence is deletion
            # evidence and refuses unless override.
            if where == \
                    "witness_unconfigured_after_seen":
                modes.append(
                    "witness_unconfigured_after_seen")
            elif where == "witness_genesis_unknown":
                modes.append(
                    "witness_genesis_unverified")
            elif state is not None and \
                    state.get("seq", 0) > 0 and \
                    where == "witness_missing" and \
                    not witness_marker and \
                    _agreeing("in_dir"):
                modes.append(
                    "witness_migration_unverified")
                if state is not None:
                    # Sticky: first wiring after
                    # completions is indistinguishable
                    # from pre-marker restore + witness
                    # deletion. Records <= this seq
                    # never earn external scope.
                    _cur = state.get(
                        "witness_migration_at_seq")
                    state["witness_migration_at_seq"] = \
                        max(_cur or 0,
                            state.get("seq", 0))
            elif state is not None and \
                    state.get("seq", 0) > 0 and \
                    where == "external_missing" and \
                    source.startswith(
                        "external_default_sibling") and \
                    not marker_seen and \
                    "state-transplant-override" not in \
                    state.get("state_auth", "") and \
                    _agreeing("in_dir"):
                # Pre-marker legacy migration (see
                # docstring): named unverified, sibling
                # healed on completion/recovery. Once
                # the marker exists, missing sibling is
                # deletion and refuses below.
                modes.append(
                    "external_default_sibling_"
                    "migration_unverified")
            elif state is not None and \
                    state.get("seq", 0) > 0 and \
                    where == "external_missing" and \
                    source.startswith(
                        "external_configured") and \
                    _agreeing("in_dir") and (
                        not marker_seen or _agreeing(
                            "external_default_sibling_"
                            "present")):
                # Newly-configured anchor wiring upgrade,
                # not deletion: in-dir (and surviving
                # default sibling when marker exists)
                # agree with state. Named unverified.
                modes.append(
                    "external_configured_"
                    "migration_unverified")
            elif state is not None and \
                    state.get("seq", 0) > 0 and \
                    where == "external_missing" and \
                    allow_unbound and \
                    "state-transplant-override" in \
                    state.get("state_auth", ""):
                # Moved directory under explicit
                # allow_unbound: default sibling anchor
                # legitimately absent at the new path;
                # completion writes it there. Named,
                # never silent.
                modes.append(
                    "external_missing_moved_dir_override")
            elif state is not None and \
                    state.get("seq", 0) > 0:
                if not allow_rollback:
                    raise PublishRefused(
                        f"publish journal {where}: anchor "
                        f"missing after seq "
                        f"{state.get('seq', 0)} completions "
                        "(anchor deleted); refusing -- "
                        "operator may pass "
                        "allow_rollback=True")
                modes.append(_ovr(where))
            else:
                modes.append(
                    f"{where}_genesis_unverified")
            continue
        if state is None:
            if not allow_rollback:
                raise PublishRefused(
                    f"publish journal state missing but "
                    f"{where} anchor present at seq "
                    f"{anchor['seq']} (state deleted or "
                    "shared external anchor across "
                    "directories; "
                    "allow_unbound alone does not launder "
                    "this); refusing -- operator may pass "
                    "allow_rollback=True or set "
                    "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK=1")
            modes.append(_ovr(f"{where}_state_missing"))
            continue
        if anchor["dir_id"] != state["dir_id"]:
            if not allow_rollback:
                raise PublishRefused(
                    f"publish journal {where} anchor "
                    "dir_id mismatch (transplanted state, "
                    "anchor, or shared external anchor "
                    "across directories); refusing -- "
                    "operator may pass "
                    "allow_rollback=True")
            modes.append(_ovr(f"{where}_dir_mismatch"))
            continue
        binding_mismatch = False
        if anchor["dir_binding"] != _dir_binding(
                directory, dir_fd):
            binding_mismatch = True
            if not (allow_rollback or allow_unbound):
                raise PublishRefused(
                    f"publish journal {where} anchor "
                    "dir_binding mismatch (directory "
                    "moved/recreated); refusing -- "
                    "operator may pass allow_unbound=True")
            modes.append(
                f"{where}_binding_mismatch_override")
            # Fall through: a moved directory does not
            # launder rollback/fork seq checks.
        if anchor["seq"] > state.get("seq", 0):
            if not allow_rollback:
                raise PublishRefused(
                    f"publish journal state rollback: "
                    f"{where} anchor seq {anchor['seq']} "
                    f"ahead of state seq "
                    f"{state.get('seq', 0)} (state "
                    "snapshot restored); refusing -- "
                    "operator may pass "
                    "allow_rollback=True or set "
                    "GS_PUBLISH_JOURNAL_ALLOW_ROLLBACK=1")
            modes.append(_ovr(f"{where}_rollback"))
        elif anchor["seq"] == state.get("seq", 0) and \
                anchor["head"] != state.get("head"):
            if not allow_rollback:
                raise PublishRefused(
                    f"publish journal state fork: {where} "
                    f"anchor head mismatch at seq "
                    f"{anchor['seq']}; refusing -- "
                    "operator may pass "
                    "allow_rollback=True")
            modes.append(_ovr(f"{where}_fork"))
        elif anchor["seq"] < state.get("seq", 0):
            if _heal_ancestry_verified(state, anchor):
                if not binding_mismatch:
                    modes.append(
                        f"{where}_heal_forward_"
                        "ancestry_verified"
                        f"[{anchor.get('anchor_auth')}]")
            elif not allow_rollback:
                raise PublishRefused(
                    f"publish journal {where} anchor "
                    f"behind state (seq {anchor['seq']} "
                    f"< {state.get('seq', 0)}) with "
                    "unverifiable ancestry (fork, "
                    "restore+opt-out surpass, or pruned "
                    "seen ledger); refusing -- operator "
                    "may pass allow_rollback=True")
            else:
                modes.append(
                    _ovr(f"{where}_heal_forward_"
                         "fork_unverified")
                    + f"[{anchor.get('anchor_auth')}]")
        elif not binding_mismatch:
            modes.append(
                f"{where}_anchored"
                f"[{anchor.get('anchor_auth')}]")
    modes.append(suffix)
    _wdir, _wsrc = _resolve_witness_dir(directory)
    if _wdir is not None:
        _wp, _ = _witness_path(
            directory, (state or {}).get("dir_id"))
        _home_now = _witness_home_shared(
            directory, _wdir)
        _home_seen = bool((state or {}).get(
            "witness_home_shared_seen"))
        _repair_env = os.environ.get(
            "GS_PUBLISH_JOURNAL_WITNESS_HOME_REPAIR")
        if _repair_env is not None and \
                _repair_env not in ("0", "1") and \
                not _SHA_RE.fullmatch(_repair_env):
            raise PublishRefused(
                "GS_PUBLISH_JOURNAL_WITNESS_HOME_"
                "REPAIR junk (repair token hex only; "
                "bare 1 names available, never "
                "clears); refusing fail-closed")
        _loc_pre = (state or {}).get(
            "witness_loc_hash")
        _wp_pre, _ = _witness_path(
            directory, (state or {}).get("dir_id"))
        _loc_now_pre = hashlib.sha256(
            str(_wp_pre).encode()).hexdigest() \
            if _wp_pre is not None else None
        _relocated = _loc_pre is not None and \
            _loc_now_pre is not None and \
            _loc_now_pre != _loc_pre
        _home_token_ok = False
        if _repair_env and _SHA_RE.fullmatch(
                _repair_env) and state is not None \
                and _derived_key is not None:
            _want = witness_home_repair_token(
                _derived_key, state.get("dir_id"),
                _loc_pre, _loc_now_pre,
                state.get("seq", 0),
                state.get("head"),
                state.get("repair_head"),
                state.get("repair_count") or 0,
                int(state.get("repair_epoch") or 0),
                state.get("repair_epoch_anchor"),
                markers=(
                    bool(state.get(
                        "repair_legacy_base_seen")),
                    bool(state.get(
                        "pre7_pruned_keys_seen"))))
            _home_token_ok = _want is not None and \
                hmac.compare_digest(
                    _repair_env, _want)
        if _home_seen and not _home_now and \
                _relocated and _repair_ok and \
                state is not None and \
                _home_token_ok:
            # Operator repair after relocating the
            # witness out of the home restore domain:
            # sticky clears ONLY with explicit env,
            # current witness proven not home-shared,
            # and migration stamp at current seq --
            # pre-repair records never earn scope.
            state["witness_home_shared_seen"] = False
            _home_seen = False
            state["witness_migration_at_seq"] = max(
                state.get(
                    "witness_migration_at_seq") or 0,
                state.get("seq", 0))
            witness_migration_at = state[
                "witness_migration_at_seq"]
            modes.append(
                "witness_home_repair_"
                "migration_unverified")
            _append_repair_receipt(state, {
                "action": "witness_home_relocation",
                "txid_sha256": _sha(
                    (_loc_pre or "").encode()),
                "journal_seq": state.get("seq", 0),
                "state_seq": state.get("seq", 0),
                "state_head": state.get("head") or
                _genesis_head(state["dir_id"]),
                "at": int(time.time()),
                "token_hash": _sha(
                    _repair_env.encode())})
        if _home_seen and not _home_now and \
                _relocated and (
                    not _repair_ok
                    or not _home_token_ok) and \
                _repair_env not in (None, "0"):
            modes.append(
                "witness_home_repair_available_"
                "publish_owed")
        _home_shared = _home_now or _home_seen
        if _home_shared and state is not None:
            # Sticky: HOME env change at validation
            # must not upgrade a home-shared witness.
            state["witness_home_shared_seen"] = True
        _loc_now = hashlib.sha256(
            str(_wp).encode()).hexdigest() \
            if _wp is not None else None
        _loc_seen = (state or {}).get(
            "witness_loc_hash")
        if _loc_now is not None and \
                _loc_seen is not None and \
                _loc_now != _loc_seen:
            modes.append(
                "witness_relocated_"
                "migration_unverified")
            if state is not None and _repair_ok and \
                    _home_token_ok:
                # Explicit repair accepts the new
                # location once (migration stamp set
                # above/at seq); without it relocation
                # stays migration-unverified forever.
                state["witness_loc_hash"] = _loc_now
                state["witness_migration_at_seq"] = \
                    max(state.get(
                        "witness_migration_at_seq")
                        or 0, state.get("seq", 0))
        elif _loc_now is not None and state is not None:
            state["witness_loc_hash"] = _loc_now
        modes.append(_wsrc + (
            _shared_suffix(_wp) if _wp is not None
            else "") + (
            "_witness_home_shared"
            if _home_shared else ""))
    if state is not None and \
            state.get("_legacy_schema") and \
            state.get("seq", 0) > 0:
        modes.append(
            "legacy_schema_migration_unverified")
    if state is not None and any(
            "override" in m
            or "migration_unverified" in m
            for m in modes):
        # An override heal (rollback/fork/missing
        # anchor) does not read clean next time:
        # history to here is migration-unverified,
        # only post-heal records can earn.
        state["witness_migration_at_seq"] = max(
            state.get("witness_migration_at_seq")
            or 0, state.get("seq", 0))
        witness_migration_at = state[
            "witness_migration_at_seq"]
    if witness_migration_at is not None and \
            "witness_migration_unverified" not in modes:
        modes.append(
            f"witness_migrated_at_seq_"
            f"{witness_migration_at}")
    if source.startswith(
            "external_default_sibling") and \
            _resolve_witness_dir(directory)[0] is None:
        # Default sibling alone: dir+parent restore
        # restores anchor too. Named alarm on every
        # mode, never clean; require_external/fit
        # already refuse this scope.
        modes.append(
            "default_sibling_parent_restore_"
            "unprotected")
    elif source.startswith("external_configured") \
            and _ext is not None and (
                Path(_ext).parent ==
                Path(directory).parent or str(
                    Path(_ext)).startswith(
                    str(Path(directory).parent)
                    + os.sep)) \
            and _resolve_witness_dir(
                directory)[0] is None:
        modes.append(
            "configured_sibling_parent_restore_"
            "unprotected")
    _marker_docs = [state or {}] + [
        a for _w, a in anchors if a is not None]
    if any(d.get("repair_legacy_base_seen")
           for d in _marker_docs):
        modes.append(
            "repair_legacy_base_unverified_named")
    if any(d.get("pre7_pruned_keys_seen")
           for d in _marker_docs):
        modes.append(
            "pre7_pruned_keys_underivable_named")
    if state is not None and any(
            type(seg) is dict
            and type(seg.get("entries")) is not list
            and type(seg.get("txid_bloom")) is not str
            for seg in state.get(
                "pruned_segments") or []):
        modes.append("segment_replay_proof_missing")
    return "+".join(modes) + armed


def _write_anchors(directory, state, derived_key,
                   dir_fd, anchor_path=None,
                   _append_final=False):
    ext, source = _resolve_external_anchor(
        anchor_path, directory)
    seen = bool(state.get("external_anchor_seen")
                or ext is not None)
    state["external_anchor_seen"] = seen
    wpath, _wsrc = _witness_path(
        directory, state["dir_id"])
    wseen = bool(state.get("witness_seen")
                 or wpath is not None)
    state["witness_seen"] = wseen
    _mig = state.get("witness_migration_at_seq")
    if type(_mig) is not int:
        _mig = None
    state["witness_migration_at_seq"] = _mig
    # Append witness marker/stamp: first wiring
    # after completions is migration-unverified
    # (indistinguishable from pre-marker restore +
    # log deletion); stamp never retroactive.
    _append_before = (
        bool(state.get("append_witness_seen")),
        state.get("append_witness_migration_at_seq"),
        state.get("append_witness_loc_hash"),
        state.get(
            "append_witness_checkpoint_entries"),
        state.get("append_witness_checkpoint_tail"),
        state.get("append_witness_domain"),
        state.get("append_witness_domain_at_seq"),
        bool(state.get("append_receipt_seen")),
        state.get("append_receipt_at_seq"),
        int(state.get(
            "append_receipt_writes_anchored")
            or 0),
        state.get("append_receipt_head_hash"),
        state.get("legacy_prefix_bound_entries"),
        state.get("legacy_prefix_bound_hash"))
    _append_path = _resolve_append_witness(directory)
    if _append_path is not None:
        _aval, _arefusal, _atail = \
            _append_witness_value(
                directory, state, derived_key)
        if _arefusal is not None:
            raise PublishRefused(_arefusal)
        if _aval == \
                "configured_migration_unverified" \
                and int(state.get("seq") or 0) > 0:
            state["append_witness_migration_at_seq"] = \
                max(int(state.get("seq") or 0),
                    state.get(
                        "append_witness_"
                        "migration_at_seq") or 0)
        state["append_witness_seen"] = True
        state["append_witness_loc_hash"] = \
            _append_loc_hash(_append_path)
        _receipt_path = _resolve_append_receipt(
            directory, _append_path)
        if _receipt_path is not None:
            if not state.get("append_receipt_seen"):
                state["append_receipt_seen"] = True
                if int(state.get("seq") or 0) > 0:
                    state["append_receipt_at_seq"] = \
                        int(state.get("seq") or 0)
            elif state.get(
                    "append_receipt_at_seq") is None \
                    and int(state.get("seq")
                            or 0) > 0:
                state["append_receipt_at_seq"] = \
                    int(state.get("seq") or 0)
        _leg_lines = [
            _l for _l in (
                _read_append_log(_append_path)
                [:-1].split(b"\n")
                if os.path.lexists(_append_path)
                else [])
            if b"append-witness/1" in _l]
        if _leg_lines:
            state["legacy_prefix_bound_entries"] = \
                len(_leg_lines)
            state["legacy_prefix_bound_hash"] = _sha(
                b"\n".join(_leg_lines))
        # Pre-append checkpoint bind; whole-log
        # rewrite after append (below) closes the
        # final-entry truncation window. Crash
        # between append and rewrite leaves this lag
        # checkpoint, healed next write (named).
        _raw_log = _read_append_log(_append_path)
        _lines = _raw_log[:-1].split(b"\n") \
            if _raw_log else []
        _old_ckn = int(state.get(
            "append_witness_checkpoint_entries")
            or 0)
        _same_loc = _append_before[2] == \
            _append_loc_hash(_append_path)
        if _same_loc and _old_ckn > 0 and (
                len(_lines) < _old_ckn or _sha(
                    _lines[_old_ckn - 1]) != state.get(
                        "append_witness_"
                        "checkpoint_tail")):
            raise PublishRefused(
                "publish journal append witness log "
                "truncated/rewritten below checkpoint "
                "at write; refusing -- checkpoint "
                "never decreases")
        state["append_witness_checkpoint_entries"] \
            = len(_lines)
        state["append_witness_checkpoint_tail"] = \
            _sha(_lines[-1]) if _lines else None
        _new_domain = _append_domain(
            directory, _append_path)
        _earned = _new_domain.startswith(
            "earned_separate_mount_domain")
        if _earned and not (
                state.get("append_witness_domain")
                or "").startswith(
                    "earned_separate_mount_domain"):
            # Domain earning stamps at current seq;
            # pre-stamp records never earn domain.
            state["append_witness_domain_at_seq"] = \
                int(state.get("seq") or 0)
        elif not _earned:
            state["append_witness_domain_at_seq"] = \
                None
        state["append_witness_domain"] = _new_domain
    else:
        # Unconfigured: earned domain never survives.
        state["append_witness_domain"] = None
        state["append_witness_domain_at_seq"] = None
    _amig = state.get(
        "append_witness_migration_at_seq")
    if type(_amig) is not int:
        _amig = None
    state["append_witness_migration_at_seq"] = _amig
    # Placement-at-seq stamp from geometry of the
    # anchor/witness actually being written. Earned
    # geometry stamps at current seq (records <=
    # stamp never earn); weakening stamps weakened.
    _stamp_before = (
        state.get("ancestor_placement_at_seq"),
        state.get("ancestor_placement_loc_hash"),
        state.get(
            "ancestor_placement_weakened_at_seq"))
    _earned_loc = None
    for _cand, _ok in (
            (ext, source.startswith(
                "external_configured")),
            (wpath, wpath is not None)):
        if _cand is None or not _ok:
            continue
        _e, _loc, _dom = _placement_geometry(
            directory, _cand)
        if _e:
            _earned_loc = _loc
            break
    if _earned_loc is not None:
        if state.get(
                "ancestor_placement_loc_hash") != \
                _earned_loc or state.get(
                    "ancestor_placement_at_seq") \
                is None or (
                    type(state.get(
                        "ancestor_placement_"
                        "weakened_at_seq")) is int):
            state["ancestor_placement_at_seq"] = \
                state.get("seq", 0)
            state["ancestor_placement_loc_hash"] = \
                _earned_loc
            state["ancestor_placement_weakened_at_seq"] \
                = None
    elif state.get(
            "ancestor_placement_at_seq") is not None \
            and state.get(
                "ancestor_placement_"
                "weakened_at_seq") is None:
        state["ancestor_placement_weakened_at_seq"] = \
            state.get("seq", 0)
    if dir_fd is not None and (
            _stamp_before != (
            state.get("ancestor_placement_at_seq"),
            state.get("ancestor_placement_loc_hash"),
            state.get(
                "ancestor_placement_"
                "weakened_at_seq"))
            or _append_before != (
                bool(state.get(
                    "append_witness_seen")),
                state.get(
                    "append_witness_migration_at_seq"),
                state.get(
                    "append_witness_loc_hash"),
                state.get(
                    "append_witness_checkpoint_"
                    "entries"),
                state.get(
                    "append_witness_checkpoint_tail"),
                state.get(
                    "append_witness_domain"),
                state.get(
                    "append_witness_domain_at_seq"),
                bool(state.get(
                    "append_receipt_seen")),
                state.get("append_receipt_at_seq"),
                int(state.get(
                    "append_receipt_writes_"
                    "anchored") or 0),
                state.get(
                    "append_receipt_head_hash"),
                state.get(
                    "legacy_prefix_bound_entries"),
                state.get(
                    "legacy_prefix_bound_hash"))):
        _write_state(directory, state, derived_key,
                     dir_fd)
    _receipt_hashes = sorted({
        _repair_receipt_key(
            r["txid_sha256"], r["journal_seq"],
            r["state_seq"], r["state_head"],
            r["action"], r["token_hash"])
        for r in state.get("bloom_repair_receipts")
        or []} | set(
            state.get("bloom_repair_tombstones")
            or []))
    _tomb_keys = sorted(set(
        state.get("bloom_repair_tombstone_keys")
        or []))
    if len(_receipt_hashes) > _REPAIR_CAP or \
            len(_tomb_keys) > _REPAIR_CAP:
        raise PublishRefused(
            "publish journal repair receipt capacity "
            "exhausted (320); refusing rather than "
            "silently dropping tombstones -- operator "
            "rotation of the publish directory owed")
    body = {"schema": _ANCHOR_SCHEMA,
            "dir_id": state["dir_id"],
            "dir_binding": _dir_binding(
                directory, dir_fd),
            "seq": state.get("seq", 0),
            "head": state.get(
                "head", _genesis_head(state["dir_id"])),
            "external_anchor_seen": seen,
            "witness_seen": wseen,
            "witness_migration_at_seq": _mig,
            "witness_home_shared_seen": bool(
                state.get("witness_home_shared_seen")),
            "witness_loc_hash":
                state.get("witness_loc_hash"),
            "ancestor_placement_at_seq":
                state.get("ancestor_placement_at_seq"),
            "ancestor_placement_loc_hash":
                state.get(
                    "ancestor_placement_loc_hash"),
            "ancestor_placement_weakened_at_seq":
                state.get(
                    "ancestor_placement_"
                    "weakened_at_seq"),
            "bloom_repair_receipt_hashes":
                _receipt_hashes,
            "bloom_repair_tombstone_keys":
                _tomb_keys,
            "repair_head": state.get("repair_head")
            or _genesis_head(state["dir_id"]),
            "repair_count": int(
                state.get("repair_count") or 0),
            "repair_epoch": int(
                state.get("repair_epoch") or 0),
            "repair_epoch_anchor":
                state.get("repair_epoch_anchor"),
            "repair_chain_base":
                state.get("repair_chain_base")
                or state.get("repair_head")
                or _genesis_head(state["dir_id"]),
            "repair_chain_base_count": int(
                state.get(
                    "repair_chain_base_count") or 0),
            "repair_chain_hashes": list(
                state.get("repair_chain_hashes")
                or []),
            "repair_legacy_base_seen": bool(
                state.get("repair_legacy_base_seen")),
            "pre7_pruned_keys_seen": bool(
                state.get("pre7_pruned_keys_seen")),
            "append_witness_seen": bool(
                state.get("append_witness_seen")),
            "append_witness_migration_at_seq": _amig,
            "append_witness_loc_hash":
                state.get("append_witness_loc_hash"),
            "append_witness_checkpoint_entries": int(
                state.get(
                    "append_witness_checkpoint_"
                    "entries") or 0),
            "append_witness_checkpoint_tail":
                state.get(
                    "append_witness_checkpoint_tail"),
            "append_witness_domain":
                state.get("append_witness_domain"),
            "append_witness_domain_at_seq": (
                state.get(
                    "append_witness_domain_at_seq")
                if type(state.get(
                    "append_witness_domain_at_seq"))
                is int else None),
            "append_receipt_seen": bool(
                state.get("append_receipt_seen")),
            "append_receipt_at_seq": (
                state.get("append_receipt_at_seq")
                if type(state.get(
                    "append_receipt_at_seq")) is int
                else None),
            "legacy_prefix_bound_entries": int(
                state.get(
                    "legacy_prefix_bound_entries")
                or 0),
            "legacy_prefix_bound_hash":
                state.get("legacy_prefix_bound_hash"),
            "append_receipt_writes_anchored": int(
                state.get(
                    "append_receipt_writes_"
                    "anchored") or 0),
            "append_receipt_head_hash":
                state.get(
                    "append_receipt_head_hash"),
            "updated_at": int(time.time())}
    if not _valid_repair_epoch(body) or \
            not _repair_chain_recomputes(body):
        raise PublishRefused(
            "publish journal anchor repair chain "
            "invalid on write; refusing to persist "
            "a bricked epoch/chain")
    doc = dict(body)
    if derived_key is not None:
        doc["key_id"] = _key_id(derived_key)
        doc["mac"] = _anchor_mac(derived_key, body)
    raw = (json.dumps(doc, indent=2, sort_keys=True,
                      allow_nan=False) + "\n").encode()
    tmp = f".journal-anchor-tmp-{secrets.token_hex(8)}"
    _write_fsync_at(dir_fd, tmp, raw, 0o600)
    _replace_at(dir_fd, tmp, ANCHOR_NAME)
    os.fsync(dir_fd)
    if ext is not None:
        etmp = ext.parent / (
            f".journal-anchor-tmp-{secrets.token_hex(8)}")
        try:
            _write_fsync(etmp, raw, 0o600)
            os.replace(etmp, ext)
            _fsync_dir(ext.parent)
        except OSError as exc:
            raise PublishRefused(
                f"publish journal external anchor write "
                f"failed ({source}: {exc}); journal kept "
                "where present, recovery owed -- repair "
                "the anchor path or explicitly opt out "
                "with GS_PUBLISH_JOURNAL_ANCHOR_PATH=none"
            ) from exc
        written = ("external_anchored"
                if source.startswith(
                    "external_configured")
                else "external_default_sibling_anchored")
    else:
        written = _anchor_source_suffix(source)
    if wpath is not None:
        try:
            wpath.parent.mkdir(parents=True,
                               exist_ok=True, mode=0o700)
            if wpath.parent.is_symlink() or any(
                    q.is_symlink()
                    for q in wpath.parents):
                raise PublishRefused(
                    "publish journal witness dir "
                    "aliased; refusing")
            wtmp = wpath.parent / (
                ".journal-witness-tmp-"
                + secrets.token_hex(8))
            _write_fsync(wtmp, raw, 0o600)
            os.replace(wtmp, wpath)
            _fsync_dir(wpath.parent)
        except OSError as exc:
            raise PublishRefused(
                "publish journal witness anchor write "
                f"failed ({_wsrc}: {exc}); journal "
                "kept where present, recovery owed "
                "-- repair the witness dir or unset "
                "GS_PUBLISH_JOURNAL_WITNESS_DIR"
            ) from exc
        written += "+witness_anchored"
    _anch_before = (
        int(state.get(
            "append_receipt_writes_anchored")
            or 0),
        state.get("append_receipt_head_hash"))
    _suffix = _append_witness_append(
        directory, state, derived_key)
    written += _suffix
    _anch_after = (
        int(state.get(
            "append_receipt_writes_anchored")
            or 0),
        state.get("append_receipt_head_hash"))
    _exact = state.pop(
        "_append_exact_checkpoint", None)
    if not _append_final and (
            (_exact is not None
             and (int(state.get(
                 "append_witness_checkpoint_"
                 "entries") or 0) != _exact[0]
                  or state.get(
                      "append_witness_checkpoint_"
                      "tail") != _exact[1]))
            or _anch_before != _anch_after):
        # Whole-log checkpoint from under the log
        # flock (no unlocked re-read): rewrite
        # state+anchors binding log incl. final
        # entry; heals lag on current writes too.
        # Crash before rewrite leaves lag checkpoint
        # (status checkpoint_exact=false, require
        # gate refuses; named window).
        if _exact is not None:
            state["append_witness_checkpoint_"
                  "entries"] = _exact[0]
            state["append_witness_checkpoint_"
                  "tail"] = _exact[1]
        written += "+checkpoint_whole" + \
            _write_anchors(
                directory, state, derived_key,
                dir_fd, anchor_path,
                _append_final=True)
        if dir_fd is not None:
            # Anchored receipt writes/head changed
            # during append: persist in state too
            # (final anchor rewrite alone leaves
            # state lagging the receipt).
            _write_state(directory, state,
                         derived_key, dir_fd)
    return written


def _state_key_set_ok(doc):
    keys = set(doc)
    schema = doc.get("schema")
    if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                  _STATE_V7_SCHEMA,
                  _STATE_V6_SCHEMA):
        # /7: + searchable tombstone keys; /6:
        # placement stamp + repair receipts REQUIRED
        # -- old writer refuses instead of dropping
        # stamp/receipts/keys.
        required = {"schema", "dir_id", "seen", "seq",
                    "head", "external_anchor_seen",
                    "witness_seen", "pruned_segments",
                    "witness_migration_at_seq",
                    "witness_home_shared_seen",
                    "witness_loc_hash",
                    "ancestor_placement_at_seq",
                    "ancestor_placement_loc_hash",
                    "ancestor_placement_weakened_at_seq",
                    "bloom_repair_receipts",
                    "bloom_repair_tombstones",
                    "repair_head", "repair_count"}
        if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                      _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                      _STATE_V7_SCHEMA):
            required = required | {
                "bloom_repair_tombstone_keys"}
        if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                      _STATE_V9_SCHEMA, _STATE_V8_SCHEMA):
            required = required | {
                "repair_epoch",
                "repair_epoch_anchor",
                "repair_chain_base",
                "repair_chain_base_count",
                "repair_chain_hashes",
                "repair_legacy_base_seen",
                "pre7_pruned_keys_seen"}
        if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                      _STATE_V9_SCHEMA):
            required = required | {
                "append_witness_seen",
                "append_witness_migration_at_seq",
                "append_witness_loc_hash"}
        if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA,
                      _STATE_V10_SCHEMA):
            required = required | {
                "append_witness_checkpoint_entries",
                "append_witness_checkpoint_tail",
                "append_witness_domain",
                "append_witness_domain_at_seq"}
        if schema in (_STATE_SCHEMA, _STATE_V11_SCHEMA):
            required = required | {
                "append_receipt_seen",
                "append_receipt_at_seq",
                "legacy_prefix_bound_entries",
                "legacy_prefix_bound_hash"}
        if schema == _STATE_SCHEMA:
            required = required | {
                "append_receipt_writes_anchored",
                "append_receipt_head_hash"}
        optional = {"dir_binding", "mac", "key_id"}
    elif schema == _STATE_V5_SCHEMA:
        required = {"schema", "dir_id", "seen", "seq",
                    "head", "external_anchor_seen",
                    "witness_seen", "pruned_segments",
                    "witness_migration_at_seq",
                    "witness_home_shared_seen",
                    "witness_loc_hash"}
        optional = {"dir_binding", "mac", "key_id"}
    elif schema == _STATE_V4_SCHEMA:
        required = {"schema", "dir_id", "seen", "seq",
                    "head", "external_anchor_seen"}
        optional = {"dir_binding", "mac", "key_id",
                    "witness_seen", "pruned_segments"}
    elif schema == _STATE_V3_SCHEMA:
        required = {"schema", "dir_id", "seen", "seq",
                    "head"}
        optional = {"dir_binding", "mac", "key_id"}
    elif schema in (_STATE_V2_SCHEMA, _STATE_V1_SCHEMA):
        required = {"schema", "dir_id", "seen"}
        optional = {"dir_binding", "mac", "key_id"}
    else:
        return False
    return required <= keys <= required | optional \
        and ("mac" in keys) == ("key_id" in keys)


def _valid_pruned_segments(val, seq):
    if type(val) is not list or len(val) > 64:
        return False
    prev = 0
    for seg in val:
        if type(seg) is not dict or set(seg) not in (
                {"upto_seq", "head", "count",
                 "name_hashes", "commit"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "entries"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "entries", "txid_bloom"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "txid_bloom"}) \
                or type(seg["commit"]) is not str \
                or not _SHA_RE.fullmatch(seg["commit"]) \
                or type(seg["upto_seq"]) is not int \
                or isinstance(seg["upto_seq"], bool) \
                or not prev < seg["upto_seq"] <= seq \
                or type(seg["count"]) is not int \
                or isinstance(seg["count"], bool) \
                or seg["count"] != seg["upto_seq"] - prev \
                or not (seg["head"] is None or (
                    type(seg["head"]) is str
                    and _SHA_RE.fullmatch(seg["head"]))) \
                or not (seg["name_hashes"] is None or
                        _valid_name_hashes(
                            seg["name_hashes"])) or \
                not (seg.get("heads") is None or (
                    type(seg["heads"]) is list
                    and len(seg["heads"])
                    == seg["count"]
                    and all(type(h) is str
                            and _SHA_RE.fullmatch(h)
                            for h in seg["heads"])
                    and (seg["head"] is None
                         or seg["heads"][-1]
                         == seg["head"]))) or \
                not (seg.get("entries") is None or (
                    type(seg["entries"]) is list
                    and len(seg["entries"])
                    == seg["count"]
                    and all(
                        type(e) is dict
                        and set(e) == {"txid_sha256",
                                       "name_hashes"}
                        and type(e["txid_sha256"]) is str
                        and _SHA_RE.fullmatch(
                            e["txid_sha256"])
                        and (e["name_hashes"] is None
                             or _valid_name_hashes(
                                 e["name_hashes"]))
                        for e in seg["entries"]))) or \
                not (seg.get("txid_bloom") is None or (
                    type(seg["txid_bloom"]) is str
                    and len(seg["txid_bloom"])
                    == _BLOOM_BITS // 4
                    and all(c in "0123456789abcdef"
                            for c in
                            seg["txid_bloom"]))):
            return False
        prev = seg["upto_seq"]
    return True


def _segment_commit(prev_commit, seg):
    union = seg.get("name_hashes")
    return hashlib.sha256(
        _ANCHOR_DOMAIN + b"segment\x00"
        + (prev_commit or "genesis").encode() + b"\x00"
        + str(seg["upto_seq"]).encode() + b"\x00"
        + (seg.get("head") or "null").encode() + b"\x00"
        + str(seg["count"]).encode() + b"\x00"
        + (",".join(union) if union else "null")
        .encode()
        + (b"\x00heads\x00" + ",".join(
            seg["heads"]).encode()
           if type(seg.get("heads")) is list
           else b"")
        + (b"\x00entries\x00" + json.dumps(
            seg["entries"], sort_keys=True,
            separators=(",", ":")).encode()
           if type(seg.get("entries")) is list
           else b"")
        + (b"\x00bloom\x00"
           + seg["txid_bloom"].encode()
           if type(seg.get("txid_bloom")) is str
           else b"")).hexdigest()


def _recommit_segments(segs):
    prev = None
    for seg in segs:
        seg["commit"] = _segment_commit(prev, seg)
        prev = seg["commit"]
    return segs
def _segment_chain_ok(seg, prev_seq):
    """Entries+heads internally chain: each head is
    head_chain_next(prev head, entry txid, seq).
    First head is the anchor point (genesis/prev
    segment head checked by caller when known);
    forged txids cannot keep the same heads."""
    entries, heads = seg.get("entries"), \
        seg.get("heads")
    if type(entries) is not list:
        return True  # legacy segment, named elsewhere
    if type(heads) is not list or \
            len(heads) != len(entries) or \
            not entries:
        return False
    if not all(type(e) is dict and type(
            e.get("txid_sha256")) is str
            for e in entries) or not all(
            type(h) is str for h in heads):
        return False
    for i in range(1, len(entries)):
        if head_chain_next(
                heads[i - 1],
                entries[i]["txid_sha256"],
                prev_seq + i + 1) != heads[i]:
            return False
    return heads[-1] == seg.get("head")

_BLOOM_K = 7


def _bloom_add(bloom: bytearray, digest: str):
    raw = bytes.fromhex(digest)
    h1 = int.from_bytes(raw[:8], "big")
    h2 = int.from_bytes(raw[8:16], "big") or 1
    for i in range(_BLOOM_K):
        bit = (h1 + i * h2) % _BLOOM_BITS
        bloom[bit // 8] |= 1 << (bit % 8)


def _bloom_has(bloom_hex, digest) -> bool:
    if type(bloom_hex) is not str or \
            len(bloom_hex) != _BLOOM_BITS // 4:
        return False
    try:
        bloom = bytes.fromhex(bloom_hex)
    except ValueError:
        return False
    raw = bytes.fromhex(digest)
    h1 = int.from_bytes(raw[:8], "big")
    h2 = int.from_bytes(raw[8:16], "big") or 1
    return all(
        bloom[((h1 + i * h2) % _BLOOM_BITS) // 8]
        >> (((h1 + i * h2) % _BLOOM_BITS) % 8) & 1
        for i in range(_BLOOM_K))


def _bloom_of(entries):
    bloom = bytearray(_BLOOM_BITS // 8)
    for e in entries:
        _bloom_add(bloom, e["txid_sha256"])
    return bloom.hex()


def _txid_seen(state, digest) -> bool:
    """Kept + segment entries + segment Bloom.
    Bloom false positive possible (named, bounded);
    false negative impossible for recorded txids."""
    if digest in _seen_txids(state):
        return True
    return any(
        _bloom_has(seg.get("txid_bloom"), digest)
        for seg in (state or {}).get(
            "pruned_segments") or []
        if type(seg) is dict)


def _txid_seen_detail(state, digest, seq=None) -> str:
    """exact | bloom_probable | none. Exact kept/
    segment entries are proof; a Bloom-only hit after
    entries merge-dropped is probable (false positive
    bounded, named) and must never be dressed as
    exact already-seen by callers that would skip
    seq advance or replay-refuse silently."""
    if digest in _seen_txids(state):
        return "exact"
    _unknown = False
    for seg in (state or {}).get(
            "pruned_segments") or []:
        if type(seg) is not dict:
            continue
        if type(seg.get("entries")) is not list and \
                type(seg.get("txid_bloom")) is not str:
            _unknown = True
            continue
        # Entries-complete segment: bloom hit is a
        # proven false positive, exact list decides.
        if type(seg.get("entries")) is list and \
                type(seg.get("count")) is int and \
                len(seg["entries"]) >= seg["count"]:
            continue
        # Seq proves FP: a txid recorded at seq cannot
        # sit in a segment pruned upto an earlier seq.
        if seq is not None and type(
                seg.get("upto_seq")) is int and \
                seg["upto_seq"] < seq:
            continue
        if _bloom_has(seg.get("txid_bloom"), digest):
            return "bloom_probable"
    return "unknown_proof_missing" if _unknown \
        else "none"


def _bloom_fp_estimate(state):
    """Approx Bloom FP probability for a fresh txid,
    from per-segment popcount (forged all-ones bloom
    estimates ~1, not count-laundered ~0), combined
    1-prod(1-p_i) over bloom-only segments (exact-
    entries-complete segments answer exact, excluded).
    None when no bloom-only segment. Estimate only,
    unauthenticated unless state_auth is HMAC."""
    _survive = 1.0
    _any = False
    for seg in (state or {}).get(
            "pruned_segments") or []:
        if type(seg) is not dict:
            continue
        if type(seg.get("txid_bloom")) is not str:
            continue
        if type(seg.get("entries")) is list and \
                type(seg.get("count")) is int and \
                len(seg["entries"]) >= seg["count"]:
            continue
        try:
            _bits = bin(int(
                seg["txid_bloom"], 16)).count("1")
        except ValueError:
            continue
        _any = True
        _survive *= 1.0 - (
            _bits / _BLOOM_BITS) ** _BLOOM_K
    return (1.0 - _survive) if _any else None


def _seen_txids(state):
    """Kept + pruned-segment txid hashes: prune must
    not erase replay proof. Segments without entries
    (legacy) contribute nothing -- named residual,
    never fabricated."""
    out = [e["txid_sha256"]
           for e in (state or {}).get("seen") or []]
    for seg in (state or {}).get(
            "pruned_segments") or []:
        if type(seg.get("entries")) is list:
            out += [e["txid_sha256"]
                    for e in seg["entries"]
                    if type(e) is dict
                    and type(e.get("txid_sha256"))
                    is str]
    return out


def _load_state(directory, derived_key=None, dir_fd=None,
                allow_unauthenticated=None,
                allow_unbound=None):
    """Validated state dict or None when absent. Junk/
    foreign state refuses by name. Authenticated state
    requires the key; unauthenticated state is named
    tamper-evidence only and migrates on next write."""
    if dir_fd is not None:
        if not _exists_at(dir_fd, STATE_NAME):
            return None
        if not _regular_at(dir_fd, STATE_NAME):
            raise PublishRefused(
                "publish journal state aliased; refusing")
        raw = _read_at(dir_fd, STATE_NAME)
    else:
        path = directory / STATE_NAME
        if not os.path.lexists(path):
            return None
        if not _regular(path):
            raise PublishRefused(
                "publish journal state aliased; refusing")
        raw = path.read_bytes()
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc
    try:
        doc = json.loads(raw.decode("utf-8"),
                         object_pairs_hook=_no_dupes)
    except (ValueError, UnicodeDecodeError,
            RecursionError) as exc:
        raise PublishRefused(
            f"publish journal state unreadable: {exc}; "
            "refusing -- operator repair: remove "
            f"{STATE_NAME} and recover with "
            "allow_unbound=True and "
            "allow_rollback=True") from exc
    if type(doc) is not dict or doc.get("schema") not in (
            _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
            _STATE_V7_SCHEMA,
            _STATE_V6_SCHEMA, _STATE_V5_SCHEMA,
            _STATE_V4_SCHEMA,
            _STATE_V3_SCHEMA,
            _STATE_V2_SCHEMA, _STATE_V1_SCHEMA) \
            or type(doc.get("dir_id")) is not str \
            or not re.fullmatch(r"[0-9a-f]{32}",
                                doc["dir_id"]) \
            or type(doc.get("seen")) is not list \
            or len(doc["seen"]) > _SEEN_HARD_CAP \
            or not _state_key_set_ok(doc):
        raise PublishRefused(
            "publish journal state schema junk; refusing "
            "-- operator repair: remove "
            f"{STATE_NAME} and recover with "
            "allow_unbound=True")
    if doc["schema"] in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                          _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                          _STATE_V7_SCHEMA,
                          _STATE_V6_SCHEMA,
                          _STATE_V5_SCHEMA,
                          _STATE_V4_SCHEMA,
                          _STATE_V3_SCHEMA):
        if set(doc) & {"seq", "head"} != {"seq", "head"} \
                or type(doc["seq"]) is not int \
                or isinstance(doc["seq"], bool) \
                or doc["seq"] < 0 \
                or type(doc["head"]) is not str \
                or not _SHA_RE.fullmatch(doc["head"]):
            raise PublishRefused(
                "publish journal state seq/head junk; "
                "refusing")
    elif "seq" in doc or "head" in doc:
        raise PublishRefused(
            "publish journal state legacy seq junk; "
            "refusing")
    else:
        doc["seq"] = 0
        doc["head"] = _genesis_head(doc["dir_id"])
    if doc["schema"] in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                          _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                          _STATE_V7_SCHEMA,
                          _STATE_V6_SCHEMA,
                          _STATE_V5_SCHEMA,
                          _STATE_V4_SCHEMA,
                          _STATE_V3_SCHEMA) and \
            doc["seq"] == 0 and \
            doc["head"] != _genesis_head(doc["dir_id"]):
        raise PublishRefused(
            "publish journal state seq0 head junk; "
            "refusing")
    if doc["schema"] in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                          _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                          _STATE_V7_SCHEMA,
                          _STATE_V6_SCHEMA,
                          _STATE_V5_SCHEMA,
                          _STATE_V4_SCHEMA):
        _mig = doc.get("witness_migration_at_seq")
        if type(doc.get("external_anchor_seen")) \
                is not bool or (
                "witness_seen" in doc and type(
                    doc["witness_seen"]) is not bool) or (
                "pruned_segments" in doc and not
                _valid_pruned_segments(
                    doc["pruned_segments"], doc["seq"])) \
                or (doc["schema"] in (
                        _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
            _STATE_V7_SCHEMA,
                        _STATE_V6_SCHEMA,
                        _STATE_V5_SCHEMA)
                    and (type(doc.get("witness_seen"))
                         is not bool
                         or not _valid_pruned_segments(
                             doc.get("pruned_segments"),
                             doc["seq"])
                         or not (_mig is None or (
                             type(_mig) is int
                             and not isinstance(
                                 _mig, bool)
                             and 0 <= _mig
                             <= doc["seq"])))) \
                or (doc["schema"] == _STATE_V4_SCHEMA
                    and "witness_migration_at_seq"
                    in doc):
            raise PublishRefused(
                "publish journal state marker junk; "
                "refusing")
    elif "external_anchor_seen" in doc or \
            "witness_seen" in doc or \
            "pruned_segments" in doc or \
            "witness_migration_at_seq" in doc:
        raise PublishRefused(
            "publish journal state legacy marker junk; "
            "refusing")
    _new_state = ("ancestor_placement_at_seq",
                  "ancestor_placement_loc_hash",
                  "ancestor_placement_weakened_at_seq",
                  "bloom_repair_receipts",
                  "bloom_repair_tombstones",
                  "repair_head", "repair_count")
    if doc["schema"] in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                          _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                          _STATE_V7_SCHEMA,
                          _STATE_V6_SCHEMA):
        _ps = doc.get("ancestor_placement_at_seq")
        _pl = doc.get("ancestor_placement_loc_hash")
        _pw = doc.get(
            "ancestor_placement_weakened_at_seq")
        _amig = doc.get(
            "append_witness_migration_at_seq")
        _aloc = doc.get("append_witness_loc_hash")
        _ckpt_n = doc.get(
            "append_witness_checkpoint_entries")
        _ckpt_t = doc.get(
            "append_witness_checkpoint_tail")
        _append_junk = (
            doc["schema"] in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA)
            and (type(doc.get("append_witness_seen"))
                 is not bool
                 or not (_amig is None or (
                     type(_amig) is int
                     and not isinstance(_amig, bool)
                     and 0 <= _amig <= doc["seq"]))
                 or not (_aloc is None or (
                     type(_aloc) is str
                     and _SHA_RE.fullmatch(_aloc))))) or (
            doc["schema"] in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA,
                _STATE_V10_SCHEMA)
            and (type(_ckpt_n) is not int
                 or isinstance(_ckpt_n, bool)
                 or _ckpt_n < 0
                 or not (_ckpt_t is None or (
                     type(_ckpt_t) is str
                     and _SHA_RE.fullmatch(_ckpt_t)))
                 or ((_ckpt_n == 0) !=
                     (_ckpt_t is None))
                 or not (
                     doc.get("append_witness_domain")
                     is None or (
                         type(doc.get(
                             "append_witness_domain"))
                         is str
                         and re.fullmatch(
                             r"[a-z0-9][a-z0-9_.-]"
                             r"{0,159}",
                             doc["append_witness_"
                                 "domain"]))))) or (
            doc["schema"] not in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA)
            and "append_witness_checkpoint_entries"
            in doc) or (
            doc["schema"] in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA)
            and not (
                doc.get("append_witness_domain_at_seq")
                is None or (
                    type(doc.get(
                        "append_witness_domain_at_seq"))
                    is int
                    and not isinstance(doc.get(
                        "append_witness_domain_at_seq"),
                        bool)
                    and 0 <= doc[
                        "append_witness_domain_at_seq"]
                    <= doc["seq"]))) or (
            doc["schema"] in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA)
            and (type(doc.get("append_receipt_seen"))
                 is not bool
                 or not (doc.get(
                     "append_receipt_at_seq") is None
                     or (type(doc.get(
                         "append_receipt_at_seq"))
                         is int and not isinstance(
                             doc["append_receipt_"
                                 "at_seq"], bool)
                         and 0 <= doc[
                             "append_receipt_at_seq"]
                         <= doc["seq"]))
                 or type(doc.get(
                     "legacy_prefix_bound_entries"))
                 is not int
                 or isinstance(doc[
                     "legacy_prefix_bound_entries"],
                     bool)
                 or doc["legacy_prefix_bound_"
                        "entries"] < 0
                 or not (doc.get(
                     "legacy_prefix_bound_hash")
                     is None or (type(doc.get(
                         "legacy_prefix_bound_hash"))
                         is str and _SHA_RE.fullmatch(
                             doc["legacy_prefix_"
                                 "bound_hash"])))
                 or ((doc["legacy_prefix_bound_"
                           "entries"] == 0) !=
                     (doc.get(
                         "legacy_prefix_bound_hash")
                      is None)))) or (
            doc["schema"] not in (
                _STATE_SCHEMA, _STATE_V11_SCHEMA)
            and "append_receipt_seen" in doc) or (
            doc["schema"] == _STATE_SCHEMA
            and (type(doc.get(
                     "append_receipt_writes_anchored"))
                 is not int
                 or isinstance(doc[
                     "append_receipt_writes_"
                     "anchored"], bool)
                 or doc["append_receipt_writes_"
                        "anchored"] < 0
                 or doc["append_receipt_writes_"
                        "anchored"] > 1000000000
                 or not (doc.get(
                     "append_receipt_head_hash")
                     is None or (type(doc.get(
                         "append_receipt_head_hash"))
                         is str and _SHA_RE.fullmatch(
                             doc["append_receipt_"
                                 "head_hash"])))
                 or ((doc["append_receipt_writes_"
                           "anchored"] == 0) !=
                     (doc.get(
                         "append_receipt_head_hash")
                      is None)))) or (
            doc["schema"] != _STATE_SCHEMA
            and "append_receipt_writes_anchored"
            in doc)
        if not (_ps is None or (
                type(_ps) is int
                and not isinstance(_ps, bool)
                and 0 <= _ps <= doc["seq"])) or \
                not (_pl is None or (
                    type(_pl) is str
                    and _SHA_RE.fullmatch(_pl))) or \
                ((_ps is None) != (_pl is None)) or \
                not (_pw is None or (
                    type(_pw) is int
                    and not isinstance(_pw, bool)
                    and 0 <= _pw <= doc["seq"])) or \
                not _valid_repair_receipts(
                    doc.get("bloom_repair_receipts"),
                    doc["seq"]) or \
                not _valid_hash_list(
                    doc.get("bloom_repair_tombstones"),
                    _REPAIR_CAP) or \
                (doc["schema"] in (
                     _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                     _STATE_V7_SCHEMA)
                 and not _valid_hash_list(
                     doc.get(
                         "bloom_repair_tombstone_keys"),
                     _REPAIR_CAP)) or \
                (doc["schema"] == _STATE_V6_SCHEMA
                 and "bloom_repair_tombstone_keys"
                 in doc) or \
                (doc["schema"] in (
                     _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA)
                 and not _valid_repair_epoch(doc)) or \
                (doc["schema"] not in (
                     _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA, _STATE_V8_SCHEMA)
                 and "repair_epoch" in doc) or \
                _append_junk or \
                (doc["schema"] not in (
                     _STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA, _STATE_V9_SCHEMA)
                 and "append_witness_seen" in doc) or \
                type(doc.get("repair_head")) is not str \
                or not _SHA_RE.fullmatch(
                    doc["repair_head"]) or \
                type(doc.get("repair_count")) is not int \
                or isinstance(doc["repair_count"], bool) \
                or doc["repair_count"] < 0:
            raise PublishRefused(
                "publish journal state placement/"
                "receipt junk; refusing")
    elif any(k in doc for k in _new_state) or \
            "bloom_repair_tombstone_keys" in doc or \
            "append_witness_seen" in doc or \
            "repair_epoch" in doc:
        raise PublishRefused(
            "publish journal state legacy placement "
            "junk; refusing")
    for entry in doc["seen"]:
        if type(entry) is not dict or set(entry) not in (
                {"txid_sha256", "at"},
                {"txid_sha256", "at", "name_hashes"}) \
                or type(entry["txid_sha256"]) is not str \
                or not _SHA_RE.fullmatch(
                    entry["txid_sha256"]) \
                or type(entry["at"]) is not int \
                or isinstance(entry["at"], bool) \
                or entry["at"] < 0 or (
                "name_hashes" in entry and not
                _valid_name_hashes(entry["name_hashes"])):
            raise PublishRefused(
                "publish journal state seen junk; refusing")
    if allow_unauthenticated is None:
        allow_unauthenticated = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED") \
            == "1"
    if allow_unbound is None:
        allow_unbound = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND") == "1"
    if "dir_binding" in doc and (
            type(doc["dir_binding"]) is not str or not
            _SHA_RE.fullmatch(doc["dir_binding"])):
        raise PublishRefused(
            "publish journal state dir_binding junk; "
            "refusing")
    # MAC/downgrade verification BEFORE any transplant
    # override: allow_unbound means "directory moved",
    # never "seen/seq/head are attacker-controlled".
    if "mac" in doc:
        body = {k: doc[k] for k in doc
                if k not in ("mac", "key_id",
                              "state_auth")}
        if doc["schema"] in (_STATE_V11_SCHEMA,
                             _STATE_V10_SCHEMA,
                             _STATE_V9_SCHEMA,
                             _STATE_V8_SCHEMA,
                             _STATE_V7_SCHEMA,
                             _STATE_V6_SCHEMA):
            # /8 MAC covers epoch/chain; /7 keys; /6
            # stamp/receipts. Only fields newer than
            # the doc schema are absent from it.
            if doc["schema"] == _STATE_V6_SCHEMA:
                body.pop(
                    "bloom_repair_tombstone_keys",
                    None)
            if doc["schema"] in (
                    _STATE_V7_SCHEMA,
                    _STATE_V6_SCHEMA):
                for _k in ("repair_epoch",
                           "repair_epoch_anchor",
                           "repair_chain_base",
                           "repair_chain_base_count",
                           "repair_chain_hashes",
                           "repair_legacy_base_seen",
                           "pre7_pruned_keys_seen"):
                    body.pop(_k, None)
        elif doc["schema"] != _STATE_SCHEMA:
            # Legacy writer MAC'd without seq/head/
            # marker; injected fields are not in body.
            body.pop("bloom_repair_tombstone_keys",
                     None)
            body.pop("seq", None)
            body.pop("head", None)
            body.pop("external_anchor_seen", None)
            body.pop("witness_seen", None)
            body.pop("pruned_segments", None)
            body.pop("witness_migration_at_seq", None)
            body.pop("witness_home_shared_seen", None)
            body.pop("witness_loc_hash", None)
            body.pop("ancestor_placement_at_seq", None)
            body.pop("ancestor_placement_loc_hash",
                     None)
            body.pop(
                "ancestor_placement_weakened_at_seq",
                None)
            body.pop("bloom_repair_receipts", None)
            body.pop("bloom_repair_tombstones", None)
            body.pop("repair_head", None)
            body.pop("repair_count", None)
            for _k in ("repair_epoch",
                       "repair_epoch_anchor",
                       "repair_chain_base",
                       "repair_chain_base_count",
                       "repair_chain_hashes",
                       "repair_legacy_base_seen",
                       "pre7_pruned_keys_seen"):
                body.pop(_k, None)
        verified = derived_key is not None and \
            doc["key_id"] == _key_id(derived_key) and \
            type(doc["mac"]) is str and \
            hmac.compare_digest(
                doc["mac"],
                _state_mac(derived_key, body))
        if not verified:
            if not allow_unauthenticated:
                raise PublishRefused(
                    "publish journal state authenticated "
                    "but unverifiable (key_id mismatch, no "
                    "key, or MAC mismatch); refusing -- "
                    "may pass allow_unauthenticated=True "
                    "or remove " + STATE_NAME +
                    " and recover with allow_unbound=True "
                    "and allow_rollback=True")
            doc["state_auth"] = \
                "authenticated_unverified_override"
        else:
            doc["state_auth"] = "hmac-sha256" + (
                "+legacy_fields_unauthenticated"
                if doc["schema"] != _STATE_SCHEMA
                else "")
    elif derived_key is not None:
        if not allow_unauthenticated:
            raise PublishRefused(
                "publish journal state unauthenticated "
                "while a key is available (downgrade/"
                "laundered ledger); refusing -- operator "
                "may pass allow_unauthenticated=True or "
                "set GS_PUBLISH_JOURNAL_ALLOW_"
                "UNAUTHENTICATED=1 for explicit migration")
        doc["state_auth"] = \
            "unauthenticated_downgrade_override"
    else:
        doc["state_auth"] = "unauthenticated_no_key"
    if "dir_binding" in doc and \
            doc["dir_binding"] != _dir_binding(
                directory, dir_fd):
        if not allow_unbound:
            raise PublishRefused(
                "publish journal state transplanted "
                "(dir_binding mismatch); refusing -- "
                "operator may pass allow_unbound=True or set "
                "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1")
        doc["state_auth"] += "+state-transplant-override"
    doc.setdefault("external_anchor_seen", False)
    doc.setdefault("witness_seen", False)
    doc.setdefault("pruned_segments", [])
    doc.setdefault("witness_migration_at_seq", None)
    doc.setdefault("witness_home_shared_seen", False)
    doc.setdefault("witness_loc_hash", None)
    doc.setdefault("ancestor_placement_at_seq", None)
    doc.setdefault("ancestor_placement_loc_hash", None)
    doc.setdefault(
        "ancestor_placement_weakened_at_seq", None)
    doc.setdefault("bloom_repair_receipts", [])
    doc.setdefault("bloom_repair_tombstones", [])
    if "bloom_repair_tombstone_keys" not in doc:
        # Migration: derive searchable keys from
        # receipts still present. Pre-/7 pruned
        # tombstones cannot derive theirs (named
        # residual); anchor head/count still consume
        # the token.
        doc["bloom_repair_tombstone_keys"] = sorted({
            _repair_tombstone_key(
                doc["dir_id"], r["action"],
                r["txid_sha256"], r["journal_seq"])
            for r in doc["bloom_repair_receipts"]})
    if not doc.get("repair_head"):
        doc["repair_head"] = _genesis_head(doc["dir_id"])
    doc.setdefault("repair_count", 0)
    doc.setdefault("repair_epoch", 0)
    doc.setdefault("repair_epoch_anchor", None)
    if doc.get("_pre7_pruned_keys_underivable"):
        doc["pre7_pruned_keys_seen"] = True
    doc.setdefault("pre7_pruned_keys_seen", False)
    doc.setdefault("append_witness_seen", False)
    doc.setdefault(
        "append_witness_migration_at_seq", None)
    doc.setdefault("append_witness_loc_hash", None)
    doc.setdefault(
        "append_witness_checkpoint_entries", 0)
    doc.setdefault(
        "append_witness_checkpoint_tail", None)
    doc.setdefault("append_witness_domain", None)
    doc.setdefault(
        "append_witness_domain_at_seq", None)
    doc.setdefault("append_receipt_seen", False)
    doc.setdefault("append_receipt_at_seq", None)
    doc.setdefault("legacy_prefix_bound_entries", 0)
    doc.setdefault("legacy_prefix_bound_hash", None)
    doc.setdefault(
        "append_receipt_writes_anchored", 0)
    doc.setdefault("append_receipt_head_hash", None)
    doc.setdefault("repair_legacy_base_seen", False)
    if "repair_chain_base" not in doc:
        doc["repair_chain_base"] = doc["repair_head"]
        doc["repair_chain_base_count"] = int(
            doc.get("repair_count") or 0)
        doc["repair_chain_hashes"] = []
        doc["_repair_chain_legacy_base"] = \
            doc["repair_chain_base_count"] > 0
        if doc["_repair_chain_legacy_base"]:
            doc["repair_legacy_base_seen"] = True
    if doc["schema"] in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                         _STATE_V9_SCHEMA, _STATE_V8_SCHEMA) and \
            not _repair_chain_recomputes(doc):
        raise PublishRefused(
            "publish journal repair chain "
            "recomputation mismatch (head does not "
            "recompute from chain base over ordered "
            "receipt hashes); refusing")
    if doc["schema"] not in (_STATE_SCHEMA, _STATE_V11_SCHEMA, _STATE_V10_SCHEMA,
                             _STATE_V9_SCHEMA, _STATE_V8_SCHEMA,
                             _STATE_V7_SCHEMA) and \
            doc.get("bloom_repair_tombstones"):
        doc["_pre7_pruned_keys_underivable"] = True
    if doc["schema"] != _STATE_SCHEMA:
        doc["_legacy_schema"] = doc["schema"]
    return doc


def _write_state(directory, state, derived_key, dir_fd):
    body = {"schema": _STATE_SCHEMA,
            "dir_id": state["dir_id"],
            "dir_binding": _dir_binding(directory, dir_fd),
            "seq": state.get("seq", 0),
            "head": state.get(
                "head", _genesis_head(state["dir_id"])),
            "external_anchor_seen": bool(
                state.get("external_anchor_seen")),
            "witness_seen": bool(
                state.get("witness_seen")),
            "pruned_segments": list(
                state.get("pruned_segments") or []),
            "witness_migration_at_seq": (
                state.get("witness_migration_at_seq")
                if type(state.get(
                    "witness_migration_at_seq")) is int
                else None),
            "witness_home_shared_seen": bool(
                state.get("witness_home_shared_seen")),
            "witness_loc_hash":
                state.get("witness_loc_hash"),
            "ancestor_placement_at_seq": (
                state.get("ancestor_placement_at_seq")
                if type(state.get(
                    "ancestor_placement_at_seq")) is int
                else None),
            "ancestor_placement_loc_hash":
                state.get(
                    "ancestor_placement_loc_hash"),
            "ancestor_placement_weakened_at_seq": (
                state.get(
                    "ancestor_placement_"
                    "weakened_at_seq")
                if type(state.get(
                    "ancestor_placement_"
                    "weakened_at_seq")) is int
                else None),
            "bloom_repair_receipts": _cap_refuse(
                list(state.get(
                    "bloom_repair_receipts") or []),
                64),
            "bloom_repair_tombstones": _cap_refuse(
                list(state.get(
                    "bloom_repair_tombstones") or []),
                _REPAIR_CAP),
            "bloom_repair_tombstone_keys":
                _cap_refuse(sorted(set(state.get(
                    "bloom_repair_tombstone_keys")
                    or [])), _REPAIR_CAP),
            "repair_head": state.get("repair_head")
            or _genesis_head(state["dir_id"]),
            "repair_count": int(
                state.get("repair_count") or 0),
            "repair_epoch": int(
                state.get("repair_epoch") or 0),
            "repair_epoch_anchor":
                state.get("repair_epoch_anchor"),
            "repair_chain_base":
                state.get("repair_chain_base")
                or state.get("repair_head")
                or _genesis_head(state["dir_id"]),
            "repair_chain_base_count": int(
                state.get(
                    "repair_chain_base_count") or 0),
            "repair_chain_hashes": _cap_refuse(
                list(state.get(
                    "repair_chain_hashes") or []),
                _REPAIR_CAP),
            "repair_legacy_base_seen": bool(
                state.get("repair_legacy_base_seen")),
            "pre7_pruned_keys_seen": bool(
                state.get("pre7_pruned_keys_seen")),
            "append_witness_seen": bool(
                state.get("append_witness_seen")),
            "append_witness_migration_at_seq": (
                state.get(
                    "append_witness_migration_at_seq")
                if type(state.get(
                    "append_witness_migration_at_seq"))
                is int else None),
            "append_witness_loc_hash":
                state.get("append_witness_loc_hash"),
            "append_witness_checkpoint_entries": int(
                state.get(
                    "append_witness_checkpoint_"
                    "entries") or 0),
            "append_witness_checkpoint_tail":
                state.get(
                    "append_witness_checkpoint_tail"),
            "append_witness_domain":
                state.get("append_witness_domain"),
            "append_witness_domain_at_seq": (
                state.get(
                    "append_witness_domain_at_seq")
                if type(state.get(
                    "append_witness_domain_at_seq"))
                is int else None),
            "append_receipt_seen": bool(
                state.get("append_receipt_seen")),
            "append_receipt_at_seq": (
                state.get("append_receipt_at_seq")
                if type(state.get(
                    "append_receipt_at_seq")) is int
                else None),
            "legacy_prefix_bound_entries": int(
                state.get(
                    "legacy_prefix_bound_entries")
                or 0),
            "legacy_prefix_bound_hash":
                state.get("legacy_prefix_bound_hash"),
            "append_receipt_writes_anchored": int(
                state.get(
                    "append_receipt_writes_"
                    "anchored") or 0),
            "append_receipt_head_hash":
                state.get(
                    "append_receipt_head_hash"),
            "seen": state["seen"][-_SEEN_HARD_CAP:]}
    if not _valid_repair_epoch(body) or \
            not _repair_chain_recomputes(body):
        raise PublishRefused(
            "publish journal state repair chain "
            "invalid on write; refusing to persist "
            "a bricked epoch/chain")
    doc = dict(body)
    if derived_key is not None:
        doc["key_id"] = _key_id(derived_key)
        doc["mac"] = _state_mac(derived_key, body)
    raw = (json.dumps(doc, indent=2, sort_keys=True,
                      allow_nan=False) + "\n").encode()
    tmp = f".journal-state-tmp-{secrets.token_hex(8)}"
    _write_fsync_at(dir_fd, tmp, raw, 0o600)
    _replace_at(dir_fd, tmp, STATE_NAME)
    os.fsync(dir_fd)


def _ensure_state(directory, derived_key, dir_fd,
                  allow_unauthenticated=None,
                  allow_unbound=None,
                  allow_rollback=None, anchor_path=None,
                  _for_rotation=False):
    _preflight_external(directory, anchor_path)
    state = _load_state(directory, derived_key, dir_fd,
                        allow_unauthenticated,
                        allow_unbound)
    anchors = _load_anchors(
        directory, derived_key, dir_fd,
        allow_unauthenticated, anchor_path,
        state=state)
    if state is not None:
        if any(a.get("witness_home_shared_seen")
               for _w, a in anchors
               if a is not None):
            state["witness_home_shared_seen"] = True
        if not state.get("witness_loc_hash"):
            for _w, a in anchors:
                if a is not None and a.get(
                        "witness_loc_hash"):
                    state["witness_loc_hash"] = a[
                        "witness_loc_hash"]
                    break
    mode = _check_anchor(
        directory, state, anchors, allow_rollback,
        allow_unbound, dir_fd, anchor_path,
        _repair_ok=True, _derived_key=derived_key)
    if state is None:
        state = {"schema": _STATE_SCHEMA,
                 "dir_id": secrets.token_hex(16),
                 "seen": [], "seq": 0,
                 "bloom_repair_tombstone_keys": []}
        state["head"] = _genesis_head(state["dir_id"])
        _write_state(directory, state, derived_key, dir_fd)
        state["state_auth"] = "hmac-sha256" \
            if derived_key is not None else \
            "unauthenticated_no_key"
    if any(a.get("external_anchor_seen")
           for _w, a in anchors if a is not None):
        state["external_anchor_seen"] = True
    if any(a.get("witness_seen")
           for _w, a in anchors if a is not None):
        state["witness_seen"] = True
    _mig_vals = [v for v in (
        [state.get("witness_migration_at_seq")]
        + [a.get("witness_migration_at_seq")
           for _w, a in anchors if a is not None])
        if type(v) is int]
    if _mig_vals:
        state["witness_migration_at_seq"] = max(
            _mig_vals)
    _legacy_anchor = any(
        a.get("schema") not in (
            _ANCHOR_SCHEMA, _ANCHOR_V9_SCHEMA, _ANCHOR_V8_SCHEMA, _ANCHOR_V7_SCHEMA, _ANCHOR_V6_SCHEMA,
            _ANCHOR_V5_SCHEMA,
            _ANCHOR_V4_SCHEMA)
        and a.get("seq", 0) > 0
        and a.get("witness_seen")
        for _w, a in anchors if a is not None)
    if (state.get("_legacy_schema")
            or _legacy_anchor) and \
            state.get("seq", 0) > 0 and (
                state.get("witness_seen")
                or state.get("pruned_segments")
                or _resolve_witness_dir(
                    directory)[0] is not None):
        # Pre-/5 writer could drop witness/segments:
        # history to here is migration-unverified.
        state["witness_migration_at_seq"] = max(
            state.get("witness_migration_at_seq")
            or 0, state.get("seq", 0))
    # Placement stamp merge: later stamp wins
    # (conservative); only HMAC anchors contribute
    # earning stamp, any anchor weakened downgrades.
    for _w, a in anchors:
        if a is None:
            continue
        if a.get("dir_id") != state.get("dir_id"):
            # Foreign anchor: never adopt epoch/chain/
            # stamp or union keys from another dir.
            continue
        if a.get("repair_legacy_base_seen"):
            state["repair_legacy_base_seen"] = True
        if a.get("pre7_pruned_keys_seen"):
            state["pre7_pruned_keys_seen"] = True
        if a.get("anchor_auth") == "hmac-sha256" \
                and type(a.get(
                    "ancestor_placement_at_seq")) is int \
                and a["ancestor_placement_at_seq"] > \
                (state.get(
                    "ancestor_placement_at_seq")
                 if type(state.get(
                     "ancestor_placement_at_seq"))
                 is int else -1):
            state["ancestor_placement_at_seq"] = a[
                "ancestor_placement_at_seq"]
            state["ancestor_placement_loc_hash"] = a.get(
                "ancestor_placement_loc_hash")
        if type(a.get(
                "ancestor_placement_"
                "weakened_at_seq")) is int:
            _cur = state.get(
                "ancestor_placement_weakened_at_seq")
            state[
                "ancestor_placement_weakened_at_seq"] = \
                max(_cur or 0, a[
                    "ancestor_placement_"
                    "weakened_at_seq"])
        _a_epoch = int(a.get("repair_epoch") or 0)
        _s_epoch = int(state.get("repair_epoch") or 0)
        if a.get("anchor_auth") != "hmac-sha256" \
                and _a_epoch > _s_epoch:
            if not allow_rollback:
                raise PublishRefused(
                    "publish journal repair epoch "
                    "unverified: unauthenticated anchor "
                    f"epoch {_a_epoch} ahead of state "
                    f"epoch {_s_epoch}; refusing silent "
                    "epoch downgrade -- operator may "
                    "pass allow_rollback=True to adopt")
            state["_epoch_adopted_unverified"] = True
        if a.get("anchor_auth") != "hmac-sha256" \
                and _a_epoch < _s_epoch:
            state["_epoch_anchor_behind_unverified"] \
                = True
        if _a_epoch > _s_epoch:
            if not allow_rollback:
                raise PublishRefused(
                    "publish journal repair epoch "
                    "rollback: HMAC anchor epoch "
                    f"{_a_epoch} ahead of state epoch "
                    f"{_s_epoch} (pre-rotation state "
                    "restored); refusing -- operator "
                    "may pass allow_rollback=True to "
                    "adopt the anchor epoch")
            state["repair_epoch"] = _a_epoch
            state["repair_epoch_anchor"] = a.get(
                "repair_epoch_anchor")
            state["repair_chain_base"] = a.get(
                "repair_chain_base")
            state["repair_chain_base_count"] = int(
                a.get("repair_chain_base_count")
                or 0)
            state["repair_chain_hashes"] = list(
                a.get("repair_chain_hashes") or [])
            state["repair_head"] = a.get(
                "repair_head")
            state["repair_count"] = int(
                a.get("repair_count") or 0)
            state["bloom_repair_receipts"] = []
            state["bloom_repair_tombstones"] = []
            state["bloom_repair_tombstone_keys"] = []
            state["_epoch_adopted"] = True
            _s_epoch = _a_epoch
        if a.get("anchor_auth") == "hmac-sha256" \
                and _a_epoch == _s_epoch > 0 \
                and a.get("repair_epoch_anchor") \
                != state.get("repair_epoch_anchor"):
            raise PublishRefused(
                "publish journal repair epoch fork: "
                "same epoch, different epoch anchor "
                "in HMAC anchor vs state; refusing")
        if a.get("anchor_auth") == "hmac-sha256" \
                and _a_epoch == _s_epoch:
            _a_count = int(a.get("repair_count") or 0)
            _s_count = int(
                state.get("repair_count") or 0)
            _anc = None
            if _a_count >= _s_count:
                _anc = _chain_head_at(
                    a.get("repair_chain_base"),
                    a.get("repair_chain_hashes"),
                    _a_epoch,
                    int(a.get(
                        "repair_chain_base_count")
                        or 0), _s_count)
                _want = state.get("repair_head")
            else:
                _anc = _chain_head_at(
                    state.get("repair_chain_base"),
                    state.get("repair_chain_hashes"),
                    _s_epoch,
                    int(state.get(
                        "repair_chain_base_count")
                        or 0), _a_count)
                _want = a.get("repair_head")
            if _anc is not None and _anc != _want:
                raise PublishRefused(
                    "publish journal repair chain "
                    "fork: anchor/state heads are not "
                    "ancestor-related at comparable "
                    "count; refusing")
            if _anc is None and not (
                    _a_count == _s_count
                    and a.get("repair_head")
                    == state.get("repair_head")):
                # Count below the other side's chain
                # base: lagging anchor vs lower-count
                # fork is undecidable locally; unioning
                # silently would launder either.
                if allow_rollback or _for_rotation:
                    state["_chain_incomparable_"
                          "override"] = True
                else:
                    raise PublishRefused(
                        "publish journal repair chain "
                        "incomparable below chain base "
                        f"(anchor count {_a_count}, "
                        f"state count {_s_count}); "
                        "refusing -- allow_rollback/"
                        "rotation recovery owed")
        if (int(a.get("repair_count") or 0)
                == int(state.get("repair_count")
                       or 0) > 0
                and a.get("anchor_auth")
                == "hmac-sha256"
                and a.get("repair_head")
                and state.get("repair_head")
                and a["repair_head"]
                != state["repair_head"]):
            raise PublishRefused(
                "publish journal repair chain fork: "
                "equal repair_count, different "
                "repair_head in HMAC anchor vs state; "
                "refusing rather than laundering "
                "either fork")
        # Repair chain: higher count wins head;
        # receipt hashes union as tombstones so a
        # restored older state cannot re-arm token.
        if int(a.get("repair_count") or 0) > int(
                state.get("repair_count") or 0) \
                and a.get("anchor_auth") == \
                "hmac-sha256":
            state["repair_count"] = a["repair_count"]
            state["repair_head"] = a.get("repair_head")
            if _a_epoch == _s_epoch:
                state["repair_chain_hashes"] = list(
                    a.get("repair_chain_hashes") or [])
                state["repair_chain_base"] = a.get(
                    "repair_chain_base")
                state["repair_chain_base_count"] = \
                    int(a.get(
                        "repair_chain_base_count")
                        or 0)
        if _a_epoch < _s_epoch:
            # Pre-rotation anchor: rotation rewrites
            # every anchor, so an HMAC pre-epoch
            # anchor appearing later is a restored/
            # offline fork copy, not lag. Refuse;
            # unauthenticated behind stays named.
            if a.get("anchor_auth") == \
                    "hmac-sha256" and \
                    _predecessor_matches(state, a):
                # Partial rotation write: verified
                # archived predecessor, heal named.
                state["_pre_rotation_predecessor"] \
                    = True
            elif a.get("anchor_auth") == \
                    "hmac-sha256":
                if not allow_rollback:
                    raise PublishRefused(
                        "publish journal repair epoch "
                        "anchor pre-rotation: HMAC "
                        f"anchor epoch {_a_epoch} "
                        f"behind state epoch "
                        f"{_s_epoch} (restored/offline "
                        "fork anchor); refusing -- "
                        "operator may pass "
                        "allow_rollback=True")
                state["_epoch_anchor_pre_rotation"] \
                    = True
            continue
        if a.get("anchor_auth") != "hmac-sha256":
            # Forged/unauthenticated anchor must not
            # poison tombstones (capacity brick) or
            # searchable keys (already-receipted
            # retire without a repair token).
            continue
        _known = {
            _repair_receipt_key(
                r["txid_sha256"], r["journal_seq"],
                r["state_seq"], r["state_head"],
                r["action"], r["token_hash"])
            for r in state.get(
                "bloom_repair_receipts") or []}
        for _h in a.get(
                "bloom_repair_receipt_hashes") or []:
            if _h not in _known and _h not in (
                    state.get(
                        "bloom_repair_tombstones")
                    or []):
                state.setdefault(
                    "bloom_repair_tombstones",
                    []).append(_h)
        for _k in a.get(
                "bloom_repair_tombstone_keys") or []:
            if _k not in (state.get(
                    "bloom_repair_tombstone_keys")
                    or []):
                state.setdefault(
                    "bloom_repair_tombstone_keys",
                    []).append(_k)
        if not _for_rotation and (
                len(state.get(
                    "bloom_repair_tombstones")
                    or []) > _REPAIR_CAP or len(
                    state.get(
                        "bloom_repair_tombstone_keys")
                    or []) > _REPAIR_CAP):
            raise PublishRefused(
                "publish journal repair receipt "
                "capacity exhausted (320) on anchor "
                "union; refusing rather than dropping "
                "tombstones -- operator rotation "
                "owed")
    if state.get("_legacy_schema") not in (
            None, _STATE_V7_SCHEMA,
            _STATE_V6_SCHEMA) and \
            state.get("seq", 0) > 0:
        # pre-/6 -> current: placement never
        # retroactive. /6 stamp/receipts were MAC'd
        # and carry forward.
        state["ancestor_placement_at_seq"] = None
        state["ancestor_placement_loc_hash"] = None
        state["ancestor_placement_weakened_at_seq"] = \
            state.get("seq", 0)
    if state.get("_epoch_adopted"):
        mode += "+repair_epoch_adopted_override" \
            "_migration_unverified"
        state["witness_migration_at_seq"] = max(
            state.get("witness_migration_at_seq")
            or 0, state.get("seq", 0))
    if state.get("_epoch_adopted_unverified"):
        mode += "+repair_epoch_unverified_adopted"
    if state.get("_epoch_anchor_behind_unverified"):
        mode += "+repair_epoch_anchor_behind" \
            "_unverified_named"
    if state.get("_pre_rotation_predecessor"):
        mode += "+pre_rotation_predecessor_verified"
    if state.get("_chain_incomparable_override"):
        mode += "+repair_chain_incomparable" \
            "_override_migration_unverified"
        state["witness_migration_at_seq"] = max(
            state.get("witness_migration_at_seq")
            or 0, state.get("seq", 0))
    if state.get("_epoch_anchor_pre_rotation"):
        mode += "+repair_epoch_anchor_pre_rotation" \
            "_override_migration_unverified"
        state["witness_migration_at_seq"] = max(
            state.get("witness_migration_at_seq")
            or 0, state.get("seq", 0))
    _fork = _union_append_markers(state, anchors)
    if _fork:
        raise PublishRefused(_fork)
    _aval = _check_append_witness(
        directory, state, derived_key)
    if _aval == "configured_migration_unverified":
        mode += "+append_witness_migration_unverified"
    elif _aval == "unconfigured_after_seen_named":
        mode += \
            "+append_witness_unconfigured_after_seen"
    elif _aval == "configured_behind_heal_owed":
        mode += "+append_witness_behind_heal_owed"
    elif _aval in (
            "configured_current_"
            "unauthenticated_named",
            "configured_current_keyed_"
            "shared_writable_named"):
        mode += "+append_witness_unauthenticated" \
            if "unauthenticated" in _aval else \
            "+append_witness_shared_writable_named"
    if _aval == "configured_migration_unverified" \
            and type(state.get(
                "append_witness_migration_at_seq")) \
            is not int:
        # Stamp at wiring-time seq, before this
        # publish advances it: records <= stamp
        # never earn require_append retroactively.
        state["append_witness_migration_at_seq"] = \
            int(state.get("seq") or 0)
    state["anchor_mode"] = mode
    if "state-transplant-override" in \
            state.get("state_auth", ""):
        # Moved directory: rebind state so later
        # publishes do not need a permanent env override.
        _write_state(directory, state, derived_key,
                     dir_fd)
    if "heal_forward" in mode or "genesis" in mode \
            or "migration_unverified" in mode:
        # Safe heals only. Override modes are NOT
        # consumed here: anchor lowering waits for
        # completion (_record_seen), so a crash after
        # an override publish still needs the override
        # to recover.
        _write_anchors(directory, state, derived_key,
                       dir_fd, anchor_path)
    return state


def bloom_probable_repair_token(
        derived_key, dir_id, digest, journal_seq,
        state_seq, state_head, repair_head=None,
        repair_count=0, repair_epoch=0,
        repair_epoch_anchor=None,
        markers=(False, False)):
    """Operator repair token: HMAC under journal key
    over dir/txid/journal-seq/state-seq/head. Bare
    txid hash never repairs; token for another
    dir/seq/head refuses. Set env
    GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR to it."""
    if derived_key is None:
        return None
    msg = b"\x00".join((
        b"bloom-probable-repair-v3",
        str(dir_id).encode(), digest.encode(),
        str(journal_seq or 0).encode(),
        str(state_seq or 0).encode(),
        str(state_head or "").encode(),
        str(repair_head or "").encode(),
        str(repair_count or 0).encode(),
        str(repair_epoch or 0).encode(),
        str(repair_epoch_anchor or "").encode(),
        str(bool(markers and markers[0])).encode(),
        str(bool(markers and len(markers) > 1
                 and markers[1])).encode()))
    return hmac.new(derived_key, msg,
                    hashlib.sha256).hexdigest()


def _bloom_probable_repair_ok(digest, derived_key,
                              dir_id=None,
                              journal_seq=None,
                              state=None):
    env = os.environ.get(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR")
    if env is None:
        return False
    if not _SHA_RE.fullmatch(env):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_"
            "REPAIR junk (repair token hex only); "
            "refusing fail-closed")
    if derived_key is None or state is None:
        return False
    want = bloom_probable_repair_token(
        derived_key, dir_id or state.get("dir_id"),
        digest, journal_seq, state.get("seq", 0),
        state.get("head"),
        state.get("repair_head"),
        state.get("repair_count") or 0,
        int(state.get("repair_epoch") or 0),
        state.get("repair_epoch_anchor"),
        markers=(
            bool(state.get("repair_legacy_base_seen")),
            bool(state.get("pre7_pruned_keys_seen"))))
    return want is not None and \
        hmac.compare_digest(env, want)


def _record_seen(directory, txid, derived_key, dir_fd,
                 allow_unauthenticated=None,
                 allow_unbound=None, seq=None,
                 allow_rollback=None, anchor_path=None,
                 names=None, _probable_repair=False):
    """Record completion in the seen ledger (bounded)
    and advance the monotonic seq/head + anchor.
    Called BEFORE journal unlink so replay is caught.
    Returns (seen_pruned, anchor_mode, seq, head)."""
    state = _ensure_state(
        directory, derived_key, dir_fd,
        allow_unauthenticated, allow_unbound,
        allow_rollback, anchor_path)
    digest = _txid_hash(txid)
    genesis_first = state.get("seq", 0) == 0 and \
        not state["seen"]
    _seen_detail = _txid_seen_detail(
        state, digest, seq=seq)
    _repair_env = os.environ.get(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR")
    _already_receipted = _seen_detail == \
        "bloom_probable" and (any(
            r.get("action") == "bloom_probable"
            and r.get("txid_sha256") == digest
            and r.get("journal_seq") == (seq or 0)
            for r in state.get(
                "bloom_repair_receipts") or [])
            or _repair_tombstone_key(
                state["dir_id"], "bloom_probable",
                digest, seq or 0)
            in (state.get(
                "bloom_repair_tombstone_keys")
                or []))
    _repair = _seen_detail == "bloom_probable" and \
        _probable_repair and not _already_receipted \
        and _bloom_probable_repair_ok(
            digest, derived_key, journal_seq=seq,
            state=state)
    if _repair:
        _append_repair_receipt(state, {
            "action": "bloom_probable",
            "txid_sha256": digest,
            "journal_seq": seq or 0,
            "state_seq": state.get("seq", 0),
            "state_head": state.get("head") or
            _genesis_head(state["dir_id"]),
            "at": int(time.time()),
            "token_hash": _sha(
                (_repair_env or "").encode())})
    if _seen_detail == "bloom_probable" and \
            not _repair and not _already_receipted:
        raise PublishRefused(
            "txid_bloom_probable_replay: txid hits "
            "pruned-segment Bloom only (exact entries "
            "merge-dropped; false positive possible, "
            f"fp_estimate={_bloom_fp_estimate(state)}); "
            "refusing rather than dressing probable "
            "as exact already-seen -- fresh publish "
            "retries with a fresh txid; journal "
            "recovery txid is fixed, operator repair "
            "owed (verify artifact bytes against "
            "journal, then retire journal by hand)")
    already = _seen_detail == "exact" or \
        _already_receipted or (
            _repair and seq is not None
            and seq <= state.get("seq", 0))
    # Genuine pruned probable (seq in segment):
    # retire without advancing seq/head or appending
    # seen (prune seq math stays exact); receipt
    # persistence is named residual.
    if not already:
        if seq is not None and seq <= state.get("seq", 0):
            raise PublishRefused(
                f"publish journal sequence replay: "
                f"journal seq {seq} <= state seq "
                f"{state.get('seq', 0)} with unseen txid; "
                "journal kept, refusing")
        new_seq = seq if seq is not None else \
            state.get("seq", 0) + 1
        state["head"] = _next_head(
            state.get("head",
                      _genesis_head(state["dir_id"])),
            txid, new_seq)
        state["seq"] = new_seq
        _entry = {"txid_sha256": digest,
                  "at": int(time.time())}
        if names is not None:
            _entry["name_hashes"] = name_hashes(names)
        state["seen"].append(_entry)
    _seen_before = list(state["seen"])
    # Retain at least the journal TTL: cap prunes only
    # expired entries; hard cap bounds file size.
    now = int(time.time())
    kept = [e for e in state["seen"]
            if now - e["at"] <= _FRESH_TTL_S]
    expired = [e for e in state["seen"]
               if now - e["at"] > _FRESH_TTL_S]
    state["seen"] = (expired[-_SEEN_CAP:] + kept) \
        if len(kept) <= _SEEN_HARD_CAP else kept
    state["seen"].sort(key=lambda e: e["at"])
    pruned = 0
    if len(state["seen"]) > _SEEN_HARD_CAP:
        pruned = len(state["seen"]) - _SEEN_HARD_CAP
        state["seen"] = state["seen"][-_SEEN_HARD_CAP:]
    _dropped_n = len(_seen_before) - len(state["seen"])
    if _dropped_n > 0:
        _dropped = _seen_before[:_dropped_n]
        if _seen_before[_dropped_n:] == state["seen"]:
            _segs = list(
                state.get("pruned_segments") or [])
            _prev_upto = _segs[-1]["upto_seq"] \
                if _segs else 0
            _first_seq = state.get("seq", 0) \
                - len(_seen_before) + 1
            _upto = _first_seq + _dropped_n - 1
            _head = None
            _heads = None
            if _first_seq == _prev_upto + 1 and \
                    _upto > _prev_upto:
                _head = _segs[-1]["head"] if _segs \
                    else _genesis_head(state["dir_id"])
                if _head is not None:
                    _heads = []
                    for _i, _e in enumerate(_dropped):
                        _head = head_chain_next(
                            _head, _e["txid_sha256"],
                            _first_seq + _i)
                        _heads.append(_head)
            _union = set()
            _union_ok = True
            for _e in _dropped:
                if not _valid_name_hashes(
                        _e.get("name_hashes")):
                    _union_ok = False
                    break
                _union |= set(_e["name_hashes"])
                if len(_union) > 512:
                    _union_ok = False
                    break
            if _head is not None:
                # Verify checkpoint chains via kept
                # digests to current head before
                # discarding; unverifiable -> unknown.
                _chain = _head
                for _i, _e in enumerate(state["seen"]):
                    _chain = head_chain_next(
                        _chain, _e["txid_sha256"],
                        _upto + _i + 1)
                if _chain != state.get("head"):
                    _head = None
                    _heads = None
                    _union_ok = False
            if _upto > _prev_upto:
                _segs.append({
                    "upto_seq": _upto, "head": _head,
                    "count": _dropped_n,
                    "name_hashes": sorted(_union)
                    if _union_ok and _union else None,
                    "heads": _heads,
                    "entries": [{
                        "txid_sha256":
                            _e["txid_sha256"],
                        "name_hashes":
                            _e.get("name_hashes")
                            if _valid_name_hashes(
                                _e.get("name_hashes"))
                            else None}
                        for _e in _dropped],
                    "txid_bloom": _bloom_of([{
                        "txid_sha256":
                            _e["txid_sha256"]}
                        for _e in _dropped]),
                    "commit": "0" * 64})
                while len(_segs) > 64:
                    _a, _b = _segs[0], _segs[1]
                    _u = None
                    if _a["name_hashes"] is not None \
                            and _b["name_hashes"] \
                            is not None:
                        _uu = set(_a["name_hashes"]) | \
                            set(_b["name_hashes"])
                        _u = sorted(_uu) \
                            if len(_uu) <= 512 else None
                    _mh = None
                    if type(_a.get("heads")) is list \
                            and type(_b.get(
                                "heads")) is list and \
                            len(_a["heads"]) + len(
                                _b["heads"]) <= 4096:
                        _mh = _a["heads"] + _b["heads"]
                    _me = None
                    if type(_a.get("entries")) is list \
                            and type(_b.get(
                                "entries")) is list and \
                            len(_a["entries"]) + len(
                                _b["entries"]) <= 4096:
                        _me = _a["entries"] + \
                            _b["entries"]
                    _merged = {
                        "upto_seq": _b["upto_seq"],
                        "head": _b["head"],
                        "count": _a["count"]
                        + _b["count"],
                        "name_hashes": _u,
                        "heads": _mh,
                        "commit": "0" * 64}
                    if _me is not None:
                        _merged["entries"] = _me
                    _ba, _bb = _a.get(
                        "txid_bloom"), _b.get(
                        "txid_bloom")
                    if type(_ba) is str and \
                            type(_bb) is str and \
                            len(_ba) == len(_bb):
                        _merged["txid_bloom"] = bytes(
                            x | y for x, y in zip(
                                bytes.fromhex(_ba),
                                bytes.fromhex(_bb))
                        ).hex()
                    elif type(_ba) is str or \
                            type(_bb) is str:
                        # One side proof missing: merged
                        # bloom would false-negative the
                        # other side; drop + alarm via
                        # segment_replay_proof_missing.
                        pass
                    _segs = [_merged] + _segs[2:]
                state["pruned_segments"] = \
                    _recommit_segments(_segs)
    if _resolve_external_anchor(
            anchor_path, directory)[0] is not None:
        state["external_anchor_seen"] = True
    if _resolve_witness_dir(directory)[0] is not None:
        state["witness_seen"] = True
    _write_state(directory, state, derived_key, dir_fd)
    written = _write_anchors(
        directory, state, derived_key, dir_fd,
        anchor_path)
    return pruned, state.get("anchor_mode", "") \
        + ("+bloom_probable_repair_operator"
           if _repair else "") \
        + ("+bloom_probable_repair_already_receipted"
           if _already_receipted else "") \
        + ("+genesis_unverified_first_completion"
           if genesis_first and not already else "") \
        + "->" + written, state.get("seq", 0), \
        state.get("head")


def _fsync_dir(directory: Path) -> None:
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_fsync(path: Path, raw: bytes, mode: int) -> None:
    fd = os.open(str(path),
                 os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os.chmod(path, mode)


def _regular(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return (_stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1)


def _check_dir(directory) -> Path:
    if type(directory) is not str \
            and not isinstance(directory, Path):
        raise PublishRefused(
            f"publish dir junk: {type(directory).__name__}")
    if type(directory) is str and not directory.strip():
        raise PublishRefused("publish dir junk: empty")
    directory = Path(os.path.abspath(str(directory)))
    _abs = directory
    if directory.is_symlink() or not directory.is_dir() \
            or any(parent.is_symlink()
                   for parent in _abs.parents):
        raise PublishRefused(
            f"publish dir missing/aliased: {directory}")
    return directory


def _check_name(name) -> str:
    if type(name) is not str or not _NAME_RE.fullmatch(name) \
            or ".." in name or name in (
                JOURNAL_NAME, STATE_NAME, ANCHOR_NAME,
                LOCK_NAME) \
            or name != name.strip() or name.endswith(".") \
            or len(name.encode("utf-8")) > 200:
        raise PublishRefused(f"publish file name junk: {name!r}")
    return name


def _journal_path(directory: Path) -> Path:
    return directory / JOURNAL_NAME


def _load_journal(directory: Path, key=None,
                  allow_unauthenticated=None,
                  allow_unbound=None, _lock_fd=None,
                  _derived=None, _skip_auth=False,
                  allow_stale=None, _now=None,
                  allow_rollback=None,
                  anchor_path=None) -> dict | None:
    """Parsed+validated+authenticated journal, None when
    absent. Junk/foreign journal refuses by name (never
    guessed away). Authenticated journal requires the
    same key; unauthenticated/legacy journal while a key
    is available is a downgrade and refuses unless
    allow_unauthenticated (explicit operator override)."""
    path = _journal_path(directory)
    if _lock_fd is not None:
        if not _exists_at(_lock_fd, JOURNAL_NAME):
            return None
        if not _regular_at(_lock_fd, JOURNAL_NAME):
            raise PublishRefused(
                f"publish journal aliased: {path}; "
                "recovery owed, refusing")
    elif not os.path.lexists(path):
        return None
    elif not _regular(path):
        raise PublishRefused(
            f"publish journal aliased: {path}; "
            "recovery owed, refusing")
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc

    def _no_constant(name):
        raise ValueError(f"non-finite constant {name}")

    try:
        doc = json.loads(
            (_read_at(_lock_fd, JOURNAL_NAME)
             if _lock_fd is not None
             else path.read_bytes()).decode("utf-8"),
            object_pairs_hook=_no_dupes,
            parse_constant=_no_constant)
    except (OSError, ValueError, UnicodeDecodeError,
            RecursionError) as exc:
        raise PublishRefused(
            f"publish journal unreadable: {exc}; "
            "recovery owed, refusing") from exc
    legacy = type(doc) is dict and \
        doc.get("schema") == _LEGACY_SCHEMA
    fresh_schema = type(doc) is dict and \
        doc.get("schema") in (_SCHEMA, _V4_SCHEMA)
    seq_schema = type(doc) is dict and \
        doc.get("schema") == _SCHEMA
    bound_schema = type(doc) is dict and \
        doc.get("schema") in (
            _SCHEMA, _V4_SCHEMA, _V3_SCHEMA)
    if type(doc) is not dict or set(doc) != (
            {"schema", "txid", "files"} if legacy else
            {"schema", "txid", "seq", "issued_at",
             "expires_at", "files", "auth"}
            if seq_schema else
            {"schema", "txid", "issued_at", "expires_at",
             "files", "auth"} if fresh_schema else
            {"schema", "txid", "files", "auth"}) \
            or doc.get("schema") not in (
                _SCHEMA, _V4_SCHEMA, _V3_SCHEMA,
                _V2_SCHEMA, _LEGACY_SCHEMA) \
            or type(doc.get("txid")) is not str \
            or not _TXID_RE.fullmatch(doc["txid"]) \
            or type(doc.get("files")) is not list \
            or not doc["files"]:
        raise PublishRefused(
            "publish journal schema junk; recovery owed, "
            "refusing")
    txid = doc["txid"]
    if seq_schema and (type(doc["seq"]) is not int
            or isinstance(doc["seq"], bool)
            or doc["seq"] < 1):
        raise PublishRefused(
            "publish journal seq junk; recovery owed, "
            "refusing")
    if fresh_schema and (
            type(doc["issued_at"]) is not int
            or isinstance(doc["issued_at"], bool)
            or type(doc["expires_at"]) is not int
            or isinstance(doc["expires_at"], bool)
            or doc["issued_at"] < 0
            or not doc["issued_at"] < doc["expires_at"]
            or doc["expires_at"] - doc["issued_at"]
            > _FRESH_TTL_S + _FUTURE_SKEW_S):
        raise PublishRefused(
            "publish journal freshness junk; recovery "
            "owed, refusing")
    seen = set()
    for entry in doc["files"]:
        if type(entry) is not dict or set(entry) != {
                "name", "staged", "backup", "new_sha256",
                "old_sha256", "mode"}:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        name = _check_name(entry["name"])
        if name in seen:
            raise PublishRefused(
                "publish journal duplicate file; "
                "recovery owed, refusing")
        seen.add(name)
        if entry["staged"] != f"{_STAGE_PREFIX}{txid}-{name}" \
                or type(entry["new_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["new_sha256"]) \
                or type(entry["mode"]) is not int \
                or isinstance(entry["mode"], bool) \
                or not 0 <= entry["mode"] <= 0o7777:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        if entry["old_sha256"] is None:
            if entry["backup"] is not None:
                raise PublishRefused(
                    "publish journal backup junk; "
                    "recovery owed, refusing")
        elif type(entry["old_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["old_sha256"]) \
                or entry["backup"] != \
                f"{_BACKUP_PREFIX}{txid}-{name}":
            raise PublishRefused(
                "publish journal backup junk; recovery "
                "owed, refusing")
    # Authentication / downgrade gate.
    if legacy:
        mode = "unauthenticated_legacy"
        auth = {"mode": mode}
    else:
        auth = doc["auth"]
        if type(auth) is not dict or auth.get("mode") not in (
                "hmac-sha256", "unauthenticated_no_key"):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
        mode = auth["mode"]
        if mode == "hmac-sha256" and (
                set(auth) != ({"mode", "key_id", "mac",
                               "dir_binding", "nonce"}
                              if fresh_schema else
                              {"mode", "key_id", "mac",
                               "dir_binding"}
                              if bound_schema else
                              {"mode", "key_id", "mac"})
                or type(auth["key_id"]) is not str
                or not re.fullmatch(r"[0-9a-f]{16}",
                                    auth["key_id"])
                or type(auth["mac"]) is not str
                or not _SHA_RE.fullmatch(auth["mac"])):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
        if bound_schema and (
                type(auth.get("dir_binding")) is not str
                or not _SHA_RE.fullmatch(
                    auth["dir_binding"])):
            raise PublishRefused(
                "publish journal dir_binding junk; "
                "recovery owed, refusing")
        if fresh_schema and (
                type(auth.get("nonce")) is not str
                or not re.fullmatch(r"[0-9a-f]{32}",
                                    auth["nonce"])):
            raise PublishRefused(
                "publish journal nonce junk; recovery "
                "owed, refusing")
        if mode == "unauthenticated_no_key" and \
                set(auth) != ({"mode", "dir_binding",
                               "nonce"}
                              if fresh_schema else
                              {"mode", "dir_binding"}
                              if bound_schema else {"mode"}):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
    # Tri-state: None = operator env may decide,
    # explicit False vetoes the env, True allows.
    if allow_unauthenticated is not None and \
            type(allow_unauthenticated) is not bool:
        raise PublishRefused(
            "allow_unauthenticated junk (exact bool only)")
    if allow_unbound is not None and \
            type(allow_unbound) is not bool:
        raise PublishRefused(
            "allow_unbound junk (exact bool only)")
    if allow_stale is not None and \
            type(allow_stale) is not bool:
        raise PublishRefused(
            "allow_stale junk (exact bool only)")
    if allow_stale is None:
        allow_stale = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_STALE") == "1"
    if allow_unbound is None:
        allow_unbound = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND") == "1"
    if allow_unauthenticated is None:
        # Operator-reachable downgrade override for
        # existing callers that pass no parameter;
        # explicit False vetoes it.
        allow_unauthenticated = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED") == "1"
    available = _derived if _derived is not None \
        else _journal_key(key)[0]
    # /4 binding folds the state dir_id; missing state
    # is a binding mismatch, never silently unbound.
    state = None
    dir_id = None
    anchors = []
    if not _skip_auth:
        # Every schema: seen-ledger replay check and
        # state validation before any swap.
        state = _load_state(
            directory, available, _lock_fd,
            allow_unauthenticated, allow_unbound)
        anchors = _load_anchors(
            directory, available, _lock_fd,
            allow_unauthenticated, anchor_path,
            state=state)
        doc["_anchor_mode"] = _check_anchor(
            directory, state, anchors, allow_rollback,
            allow_unbound, _lock_fd, anchor_path)
        doc["_state_seq"] = state.get("seq", 0) \
            if state else None
        dir_id = state["dir_id"] if state else None
    doc["_dir_id"] = dir_id
    doc["_state_auth"] = state["state_auth"] \
        if state else None
    if seq_schema and state is not None and \
            doc["seq"] > state.get("seq", 0) + 1:
        raise PublishRefused(
            f"publish journal sequence gap: journal "
            f"seq {doc['seq']} > state seq "
            f"{state.get('seq', 0)} + 1 (intermediate "
            "completions missing/rolled back); journal "
            "kept, refusing before any swap")
    _repair_env = os.environ.get(
        "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_REPAIR")
    if _repair_env is not None and not _skip_auth \
            and not _SHA_RE.fullmatch(_repair_env):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_BLOOM_PROBABLE_"
            "REPAIR junk (repair token hex only); "
            "refusing fail-closed")
    _detail = _txid_seen_detail(
        state, _txid_hash(txid),
        seq=doc.get("seq") if seq_schema else None) \
        if state is not None else "none"
    _probable_repair = _detail == "bloom_probable" \
        and not _skip_auth and \
        _bloom_probable_repair_ok(
            _txid_hash(txid), available,
            journal_seq=doc.get("seq")
            if seq_schema else None, state=state)
    # Already-receipted (crash after receipt write,
    # before journal unlink; identical copy back):
    # searchable keys from state plus HMAC anchors
    # only. Computed at load so the genuine
    # seq<=state case retires instead of bricking;
    # auth verdict deferred below so a downgrade
    # override cannot launder forged keys.
    _already_receipted = False
    if _detail == "bloom_probable" and state \
            is not None and not _skip_auth:
        _digest = _txid_hash(txid)
        _jseq = doc.get("seq") if seq_schema else 0
        _keys = set(state.get(
            "bloom_repair_tombstone_keys") or [])
        for _w, _a in anchors or []:
            if _a is not None and _a.get(
                    "anchor_auth") == "hmac-sha256":
                _keys |= set(_a.get(
                    "bloom_repair_tombstone_keys")
                    or [])
        _already_receipted = any(
            r.get("action") == "bloom_probable"
            and r.get("txid_sha256") == _digest
            and r.get("journal_seq") == (_jseq or 0)
            for r in state.get(
                "bloom_repair_receipts") or []) or \
            _repair_tombstone_key(
                state["dir_id"], "bloom_probable",
                _digest, _jseq or 0) in _keys
    doc["_already_receipted"] = _already_receipted
    if _detail == "bloom_probable" and not (
            seq_schema and doc["seq"] ==
            state.get("seq", 0) + 1) and \
            not _probable_repair and \
            not _already_receipted:
        # All schemas, before any swap: legacy journal
        # probable replay must not roll forward then
        # refuse in cleanup. Seq==state+1 crash-before-
        # record with seq-proven FP already filtered
        # by segment upto_seq in detail.
        raise PublishRefused(
            "txid_bloom_probable_replay: journal txid "
            "hits pruned Bloom only (probable, not "
            "exact); journal kept, refusing before "
            "any swap fail-closed; operator repair "
            "owed")
    if _detail == "unknown_proof_missing" and not (
            seq_schema and doc["seq"] ==
            state.get("seq", 0) + 1):
        raise PublishRefused(
            "segment_replay_proof_missing: pruned "
            "segment without entries/bloom, journal "
            "replay undecidable; journal kept, "
            "refusing before any swap")
    if seq_schema and state is not None and \
            doc["seq"] <= state.get("seq", 0) and \
            not _already_receipted and \
            not _txid_seen(state, _txid_hash(txid)):
        raise PublishRefused(
            f"publish journal sequence replay: journal "
            f"seq {doc['seq']} <= state seq "
            f"{state.get('seq', 0)} with unseen txid; "
            "journal kept, refusing before any swap")
    doc["_seen_detail"] = _detail
    doc["_seen"] = doc["_seen_detail"] == "exact" \
        or _already_receipted
    if _skip_auth:
        doc["_anchor_mode"] = "unchecked_reader_skip"
        doc["auth_mode"] = mode
        doc["freshness_mode"] = "fresh" \
            if fresh_schema else "unfresh-legacy"
        doc["journal_age_s"] = None
        return doc
    if mode == "hmac-sha256":
        if available is None:
            raise PublishRefused(
                "publish journal authenticated but no key "
                "available; foreign/unverifiable, journal "
                "kept, refusing")
        if auth["key_id"] != _key_id(available):
            raise PublishRefused(
                "publish journal key_id mismatch (foreign "
                "journal or wrong key); journal kept, "
                "refusing")
        body_auth = {"mode": mode,
                     "key_id": auth["key_id"]}
        if bound_schema:
            body_auth["dir_binding"] = auth["dir_binding"]
        if fresh_schema:
            body_auth["nonce"] = auth["nonce"]
        body = {"schema": doc["schema"],
                "txid": doc["txid"], "files": doc["files"],
                "auth": body_auth}
        if fresh_schema:
            body["issued_at"] = doc["issued_at"]
            body["expires_at"] = doc["expires_at"]
        if seq_schema:
            body["seq"] = doc["seq"]
        if not hmac.compare_digest(
                auth["mac"], _journal_mac(available, body)):
            raise PublishRefused(
                "publish journal MAC mismatch (foreign/"
                "tampered journal); journal kept, refusing")
        if bound_schema:
            if (fresh_schema and dir_id is None) or \
                    auth["dir_binding"] != _dir_binding(
                        directory, _lock_fd,
                        dir_id if fresh_schema else None):
                if not allow_unbound:
                    raise PublishRefused(
                        "publish journal dir_binding "
                        "mismatch (transplanted/moved/"
                        "recreated directory or state "
                        "missing); journal kept, refusing "
                        "-- operator may pass "
                        "allow_unbound=True or set "
                        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1")
                mode = "hmac-sha256-dir-mismatch-override"
        elif not allow_unbound:
            raise PublishRefused(
                "publish journal authenticated but "
                "unbound legacy /2 (no directory "
                "binding; transplantable); journal kept, "
                "refusing -- operator may pass "
                "allow_unbound=True explicitly")
        else:
            mode = "hmac-sha256-unbound-legacy-override"
    elif available is not None and not allow_unauthenticated:
        raise PublishRefused(
            f"publish journal {mode} while a key is "
            "available (downgrade/foreign); journal kept, "
            "refusing -- operator may pass "
            "allow_unauthenticated=True or set "
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED=1")
    elif mode != "hmac-sha256":
        # Unauthenticated: binding (when present) is
        # forgeable, so it only catches accidental
        # transplant; unbound legacy recovers named,
        # never dressed as bound/authenticated.
        if bound_schema:
            if (fresh_schema and dir_id is None) or \
                    auth["dir_binding"] != _dir_binding(
                        directory, _lock_fd,
                        dir_id if fresh_schema else None):
                if not allow_unbound:
                    raise PublishRefused(
                        "publish journal dir_binding "
                        "mismatch (transplanted/moved/"
                        "recreated directory); journal "
                        "kept, refusing -- operator may "
                        "pass allow_unbound=True or set "
                        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1")
                mode = mode + "-dir-mismatch-override"
        else:
            mode = mode + "-unbound-legacy"
        if available is not None:
            mode = mode + "-downgrade-override"
    if fresh_schema:
        now = int(time.time()) if _now is None else _now
        doc["journal_age_s"] = max(
            0, now - doc["issued_at"])
        if doc["issued_at"] > now + _FUTURE_SKEW_S:
            if not allow_stale:
                raise PublishRefused(
                    "publish journal future-dated "
                    f"(issued_at {doc['issued_at']} > now "
                    f"{now} + {_FUTURE_SKEW_S}s skew); "
                    "journal kept, refusing -- operator "
                    "may pass allow_stale=True or set "
                    "GS_PUBLISH_JOURNAL_ALLOW_STALE=1")
            doc["freshness_mode"] = "future_override"
        elif now > doc["expires_at"]:
            if not allow_stale:
                raise PublishRefused(
                    "publish journal expired (stale "
                    f"replay window closed, age "
                    f"{doc['journal_age_s']}s); journal "
                    "kept, refusing -- operator may pass "
                    "allow_stale=True or set "
                    "GS_PUBLISH_JOURNAL_ALLOW_STALE=1")
            doc["freshness_mode"] = "stale_override"
        else:
            doc["freshness_mode"] = "fresh"
    else:
        doc["journal_age_s"] = None
        doc["freshness_mode"] = "unfresh-legacy"
    if _already_receipted:
        if available is not None and not (
                mode == "hmac-sha256" and
                doc.get("_state_auth") ==
                "hmac-sha256"):
            raise PublishRefused(
                "txid_bloom_probable_replay: "
                "already-receipted keys present but "
                "journal/state not HMAC while a key "
                "is available (forged keys under "
                "downgrade override never retire); "
                "journal kept, refusing")
        mode = mode + \
            "+bloom_probable_repair_already_receipted" \
            + ("" if available is not None else
               "_unauthenticated")
    if _probable_repair:
        # Repair earns only on MAC-valid journal;
        # unauthenticated/downgrade modes refuse.
        if mode != "hmac-sha256" or \
                doc.get("_state_auth") != \
                "hmac-sha256" or allow_stale or \
                allow_rollback or \
                allow_unauthenticated or \
                allow_unbound or "override" in \
                str(doc.get("_anchor_mode") or ""):
            raise PublishRefused(
                "txid_bloom_probable_replay: repair "
                "env set but journal not MAC-valid "
                f"(auth={mode}); journal kept, "
                "refusing -- repair never "
                "unauthenticated")
        doc["_bloom_probable_repair"] = True
        doc["_seen"] = True
        mode = mode + "+bloom_probable_repair_operator"
    doc["auth_mode"] = mode
    return doc


def journal_blocks(directory, names=None, key=None,
                   allow_unauthenticated=None,
                   allow_unbound=None,
                   allow_stale=None,
                   allow_rollback=None,
                   anchor_path=None) -> str | None:
    """Reader guard: refusal naming recovery owed when a
    journal covers any of `names` (all files when None),
    else None. Read-only; junk journal also blocks."""
    if names is not None:
        if type(names) is str:
            names = [names]
        if type(names) is not list or any(
                type(n) is not str for n in names):
            return "journal_blocks names junk; refusing"
    try:
        directory = _check_dir(directory)
        doc = _load_journal(directory, _skip_auth=True)
    except PublishRefused as exc:
        return str(exc)
    if doc is None:
        # Readers must not proceed on rolled-back state
        # just because no journal is present.
        try:
            derived = _journal_key(key)[0]
            st = _load_state(
                directory, derived, None,
                allow_unauthenticated, allow_unbound)
            anchors = _load_anchors(
                directory, derived, None,
                allow_unauthenticated, anchor_path,
                state=st)
            _check_anchor(
                directory, st, anchors, allow_rollback,
                allow_unbound, None, anchor_path)
            if st is not None:
                _fork = _union_append_markers(
                    st, anchors)
                if _fork:
                    return _fork
                _check_append_witness(
                    directory, st, derived)
            else:
                _check_append_witness(
                    directory, None, derived)
        except PublishRefused as exc:
            return str(exc)
        return None
    covered = [e["name"] for e in doc["files"]]
    if names is not None:
        covered = [n for n in covered if n in set(names)]
        if not covered:
            # Append witness ahead/fork blocks even
            # readers of uncovered names.
            try:
                _derived = _journal_key(key)[0]
                _st = _load_state(
                    directory, _derived, None,
                    allow_unauthenticated,
                    allow_unbound)
                _anchors = _load_anchors(
                    directory, _derived, None,
                    allow_unauthenticated,
                    anchor_path, state=_st)
                if _st is not None:
                    _fork = _union_append_markers(
                        _st, _anchors)
                    if _fork:
                        return _fork
                _check_append_witness(
                    directory, _st, _derived)
            except PublishRefused as exc:
                return str(exc)
            return None
    try:
        doc = _load_journal(
            directory, key, allow_unauthenticated,
            allow_unbound, allow_stale=allow_stale,
            allow_rollback=allow_rollback,
            anchor_path=anchor_path)
    except PublishRefused as exc:
        return str(exc)
    if doc is None:
        return None  # recovery completed between loads
    return ("publish journal present (auth="
            + doc["auth_mode"] + ", freshness="
            + doc["freshness_mode"] + ", state="
            + str(doc.get("_state_auth")) + ", anchor="
            + str(doc.get("_anchor_mode")) + ") for "
            + ", ".join(covered)
            + "; crash recovery owed before reading "
            "(recover_publish), refusing half-published "
            "state")


# --- anchor_mode surfacing (caller alarm contract) ---
# anchor_mode is the alarm channel for migration /
# genesis / override / opt-out honesty. A caller that
# discards it silently launders those names, so every
# production caller surfaces through anchor_alarms() /
# surface_anchor() and readers through anchor_status().
_ALARM_TOKENS = (
    "migration_unverified",
    "genesis_unverified",
    "allow_rollback_env_armed",
    "external_optout",
    "in_dir_only",
    "fork_unverified",
    "heal_forward",
    "override",
    "unchecked_reader_skip",
    "unanchored",
    "external_default_unavailable",
    "shared_parent",
    "shared_ancestor",
    "group_writable_parent",
    "anchor_writable_by_others",
    "unauthenticated",
    "witness_unconfigured_after_seen",
    "witness_missing",
    "witness_home_shared",
    "default_sibling_parent_restore_unprotected",
    "configured_sibling_parent_restore_unprotected",
    "segment_replay_proof_missing",
    "bloom_probable_repair_operator",
    "bloom_probable_repair_already_receipted",
    "repair_legacy_base_unverified",
    "pre7_pruned_keys_underivable",
    "repair_epoch_anchor_pre_rotation",
    "append_witness_unconfigured_after_seen",
    "append_witness_migration_unverified",
    "append_witness_behind_heal_owed",
    "append_witness_unauthenticated",
    "append_witness_shared_writable_named",
)


def anchor_alarms(mode) -> list:
    """Alarm tokens present in an anchor_mode string.
    Missing/junk mode is itself an alarm: a discarded
    or fabricated mode must never read as clean."""
    if type(mode) is not str or not mode.strip():
        return ["anchor_mode_missing"]
    alarms = [t for t in _ALARM_TOKENS if t in mode]
    known = ("anchored", "genesis", "migration",
             "optout", "in_dir_only", "override",
             "heal_forward", "fork_unverified",
             "unavailable", "shared", "unauthenticated",
             "group_writable", "writable_by_others",
             "unanchored", "unchecked_reader_skip",
             "witness")
    if not any(t in mode for t in known):
        alarms.append("anchor_mode_unknown")
    return alarms


def surface_anchor(mode, where="publish", stream=None):
    """Write ANCHOR-ALARM lines for alarm tokens to
    stderr (or stream); returns the alarm list. Clean
    anchored modes stay silent; unauthenticated_no_key
    alone is named in the mode, not an alarm here."""
    alarms = anchor_alarms(mode)
    out = stream if stream is not None else sys.stderr
    for token in alarms:
        try:
            print(f"ANCHOR-ALARM {where}: {token} "
                  f"(anchor_mode={mode!r}); migration/"
                  "genesis/override honesty -- not proven "
                  "anchored history", file=out)
        except OSError:
            pass  # alarm channel full: never brick work
    return alarms


def surface_recover(result, where="recover",
                    stream=None):
    """Surface recover auth/freshness/state honesty
    (stale/future override, unfresh/unbound legacy,
    unauthenticated) plus anchor alarms. Returns all
    alarm tokens; non-raising on a full stream."""
    if type(result) is not dict:
        return surface_anchor(None, where=where,
                              stream=stream)
    alarms = surface_anchor(
        result.get("anchor_mode"), where=where,
        stream=stream)
    for field in ("auth_mode", "freshness_mode",
                  "state_auth"):
        val = result.get(field)
        if type(val) is str and any(
                t in val for t in (
                    "override", "legacy",
                    "unauthenticated", "unfresh")):
            alarms.append(f"{field}:{val}")
            out = stream if stream is not None \
                else sys.stderr
            try:
                print(f"ANCHOR-ALARM {where}: "
                      f"{field}={val!r}", file=out)
            except OSError:
                pass
    return alarms


def _restore_scope(mode):
    """Whole-restore protection scope from mode segments:
    only a clean operator-configured external anchor
    catches dir+parent restore. Shared/group-writable
    parent, writable anchor, heal-forward, override,
    unauthenticated, genesis/migration, default
    sibling, in-dir/opt-out all downgrade named --
    substring presence never dresses weak scope."""
    if type(mode) is not str or not mode:
        return "unknown_unverified"
    if "genesis_unverified" in mode or \
            "migration_unverified" in mode:
        return "unverified_genesis_or_migration"
    weak = ("shared_parent", "shared_ancestor",
            "group_writable", "writable_by_others",
            "heal_forward", "override",
            "unauthenticated", "fork_unverified",
            "allow_rollback_env_armed",
            "witness_unconfigured_after_seen",
            "witness_missing", "witness_genesis",
            "witness_migration", "witness_home_shared")
    _ext_weak = (
        "configured_sibling_parent_restore" in mode
        or "external_anchored" not in mode or any(
            w in mode for w in weak))
    if "external_configured" in mode and not (
            _ext_weak and
            "witness_anchored" in mode and
            "witness_configured" in mode and
            "[hmac-sha256]" in mode):
        if "configured_sibling_parent_restore" in mode:
            return ("configured_sibling_parent_"
                    "restore_unprotected")
        if any(w in mode for w in weak) or \
                "external_anchored" not in mode:
            return ("configured_external_weak_"
                    "unprotected")
        if "witness_migrated_at_seq_" in mode:
            return ("operator_configured_external_"
                    "post_migration")
        return "operator_configured_external"
    if "witness_anchored" in mode and \
            "witness_configured" in mode:
        # Weak tokens from the default sibling segment
        # do not contaminate witness scope; witness-
        # segment shared tags, non-HMAC witness auth,
        # and witness heal/override/missing do.
        _segs = mode.split("+")
        _wcfg = [x for x in _segs
                 if x.startswith("witness_configured")]
        _wanch = [x for x in _segs
                  if x.startswith("witness_anchored")]
        if not _wanch or not any(
                "[hmac-sha256]" in x for x in _wanch) \
                or any(w in x for x in _wcfg
                       for w in weak) or any(
                x.startswith("witness_") and any(
                    w in x for w in (
                        "override", "heal_forward",
                        "missing", "unconfigured",
                        "genesis", "migration",
                        "fork_unverified"))
                for x in _segs):
            return "witness_weak_unprotected"
        if "witness_migrated_at_seq_" in mode:
            # Clean witness, but pre-migration history
            # unverified: only records after the
            # migration seq earn (seq check enforces).
            return "witness_external_post_migration"
        return "witness_external"
    if "witness_unconfigured_after_seen" in mode:
        return "witness_unconfigured_unprotected"
    if "external_default_sibling" in mode:
        return "default_sibling_parent_restore_unprotected"
    if "external_optout" in mode or \
            "in_dir_only" in mode:
        return "in_dir_only_restore_unprotected"
    if "unavailable" in mode:
        return "external_unavailable_unprotected"
    return "unknown_unverified"


def _restore_scope_bound(scope):
    """Ancestor bound for a restore_scope: clean
    external/witness earns dir+parent restore
    detection ONLY. An anchor/witness living under a
    restored ancestor (grandparent, home tree) is
    restored with it -- named on every status/info,
    never dressed whole-tree. Weak scopes protect
    not even parent restore."""
    if scope in ("operator_configured_external",
                 "witness_external"):
        return ("dir_and_parent_only_ancestor_"
                "restore_unprotected")
    if scope in ("witness_external_post_migration",
                 "operator_configured_external_"
                 "post_migration"):
        return ("dir_and_parent_only_post_migration_"
                "ancestor_restore_unprotected")
    if scope == "unverified_genesis_or_migration":
        return "unverified_no_restore_bound"
    return "none_parent_restore_unprotected"



def _mount_info(path):
    """(fstype, source, mountpoint, mount_id,
    major:minor, mount_root) from
    /proc/self/mountinfo longest-prefix, or None.
    Different st_dev alone is not a restore-domain
    proof: bind/remount shares mount source, tmpfs
    is volatile, nfs/fuse source is remote-defined.
    Unreadable mountinfo earns nothing."""
    try:
        target = os.path.realpath(str(path))
        best = None
        with open("/proc/self/mountinfo",
                  encoding="utf-8",
                  errors="surrogateescape") as fh:
            for line in fh:
                parts = line.rstrip("\n").split(" ")
                if " - " not in line or len(parts) < 10:
                    continue
                sep = parts.index("-")
                if sep < 5 or len(parts) < sep + 4:
                    continue
                mnt = parts[4].replace(
                    "\\040", " ").replace(
                    "\\011", "\t").replace(
                    "\\012", "\n").replace(
                    "\\134", "\\")
                if target == mnt or target.startswith(
                        mnt.rstrip("/") + "/"):
                    if best is None or len(mnt) >= len(
                            best[2]):
                        best = (parts[sep + 1],
                                parts[sep + 2], mnt,
                                parts[0], parts[2],
                                parts[3])
        return best
    except (OSError, ValueError):
        return None


_VOLATILE_FSTYPES = ("tmpfs", "ramfs", "nfs",
                     "nfs4", "fuse", "fuseblk",
                     "overlay", "squashfs")


_STATFS_MAGIC = {
    "ext2": 0xEF53, "ext3": 0xEF53, "ext4": 0xEF53,
    "xfs": 0x58465342, "btrfs": 0x9123683E,
    "zfs": 0x2FC12FC1, "f2fs": 0xF2F52010,
    "vfat": 0x4D44, "exfat": 0x2011BAB0,
    "ntfs3": 0x7366746E}


def _statfs_magic(path):
    """statfs(2) f_type or None. Cross-checks
    mountinfo fstype: a fake/bind-mounted /proc can
    claim ext4 over tmpfs, but the kernel statfs
    magic of the actual path cannot be relabelled
    by proc contents."""
    try:
        import ctypes
        class _Statfs(ctypes.Structure):
            _fields_ = [("f_type", ctypes.c_long),
                        ("f_bsize", ctypes.c_long),
                        ("f_blocks", ctypes.c_ulong),
                        ("f_bfree", ctypes.c_ulong),
                        ("f_bavail", ctypes.c_ulong),
                        ("f_files", ctypes.c_ulong),
                        ("f_ffree", ctypes.c_ulong),
                        ("f_fsid", ctypes.c_int * 2),
                        ("f_namelen", ctypes.c_long),
                        ("f_frsize", ctypes.c_long),
                        ("f_flags", ctypes.c_long),
                        ("f_spare", ctypes.c_long * 4)]
        libc = ctypes.CDLL(None, use_errno=True)
        buf = _Statfs()
        if libc.statfs(str(path).encode(), ctypes.byref(buf)) != 0:
            return None
        return buf.f_type & 0xFFFFFFFF
    except Exception:  # noqa: BLE001 - disclosure
        return None


def _block_parent_ids(major_minor):
    """Set of parent block device maj:min identities
    for a device, via sysfs: a partition resolves to
    its parent disk, a dm/md device to itself plus
    its slaves (recursively one level). None when
    sysfs cannot verify -- earned geometry fails
    closed to disclosure, because distinct attested
    labels on same-disk partitions are exactly the
    lie this check exists to catch."""
    try:
        base = Path("/sys/dev/block") / major_minor
        if not base.exists():
            return None
        real = base.resolve()
        ids = set()
        if (real / "partition").exists():
            dev = (real.parent / "dev").read_text(
                encoding="ascii").strip()
            if not re.fullmatch(r"[0-9]+:[0-9]+", dev):
                return None
            ids.add(dev)
        else:
            ids.add(major_minor)
        if real.name.startswith("loop"):
            # Loop image: parent is the backing
            # file's host device; two images in one
            # backup tree are one restore domain.
            backing = (real / "loop" /
                       "backing_file").read_text(
                           encoding="utf-8").strip()
            host = os.stat(backing).st_dev
            host_mm = (f"{os.major(host)}:"
                       f"{os.minor(host)}")
            sub = _block_parent_ids(host_mm)
            if not sub:
                return None
            ids |= sub
        _dirs = [real]
        if (real / "partition").exists():
            _dirs.append(real.parent)
        for _d in _dirs:
          slaves = _d / "slaves"
          if slaves.is_dir():
            for slave in slaves.iterdir():
                sdev = (slave.resolve() / "dev") \
                    .read_text(encoding="ascii").strip()
                if not re.fullmatch(
                        r"[0-9]+:[0-9]+", sdev):
                    return None
                if sdev not in ids:
                    ids.add(sdev)
                    sub = _block_parent_ids(sdev)
                    if sub:
                        ids |= sub
        return ids or None
    except (OSError, ValueError, RecursionError):
        return None


def _disk_serial_hash(parents):
    """Hash of parent disk serial/WWN from sysfs, or
    None when unavailable (named weaker attestation).
    Fake sysfs can lie -- binding label to the read
    serial catches label reuse across disks, it is
    not restore-domain proof."""
    try:
        vals = []
        for mm in sorted(parents or []):
            real = (Path("/sys/dev/block") / mm).resolve()
            found = None
            for cand in (real / "device" / "serial",
                         real / "device" / "wwn",
                         real / "wwid"):
                try:
                    v = cand.read_text(
                        encoding="ascii").strip()
                except OSError:
                    continue
                if v:
                    found = v
                    break
            if found is None:
                return None
            vals.append(found)
        if not vals:
            return None
        return _sha(json.dumps(
            vals, separators=(",", ":")).encode())
    except (OSError, ValueError):
        return None


def _disk_serial_hashes(parents):
    """Per-parent serial hash set (partial coverage
    kept: known serials still overlap-check even
    when a sibling parent exposes none)."""
    out = set()
    for mm in sorted(parents or []):
        try:
            real = (Path("/sys/dev/block") / mm).resolve()
        except (OSError, ValueError):
            continue
        for cand in (real / "device" / "serial",
                     real / "device" / "wwn",
                     real / "wwid"):
            try:
                v = cand.read_text(
                    encoding="ascii").strip()
            except OSError:
                continue
            if v:
                out.add(_sha(v.encode()))
                break
    return out


def _source_block_parents(mount):
    """Parents via mount source device (btrfs/zfs
    anonymous st_dev): source /dev/... rdev ->
    sysfs parents. Btrfs multi-device: union all
    member devices from /sys/fs/btrfs; membership
    unverifiable -> None (disclosure). ZFS dataset
    source is not a device -> None (vdevs
    unverified, named by caller)."""
    try:
        fstype, source = mount[0], mount[1]
        if not source.startswith("/dev/"):
            return None
        info = os.stat(source)
        if not _stat.S_ISBLK(info.st_mode):
            return None
        mm = f"{os.major(info.st_rdev)}:" \
            f"{os.minor(info.st_rdev)}"
        parents = _block_parent_ids(mm)
        if not parents:
            return None
        if fstype == "btrfs":
            base = Path("/sys/fs/btrfs")
            members = None
            if base.is_dir():
                for uuid_dir in base.iterdir():
                    devs = uuid_dir / "devices"
                    if not devs.is_dir():
                        continue
                    mms = []
                    for d in devs.iterdir():
                        try:
                            mms.append((d / "dev")
                                       .read_text(
                                           encoding="ascii")
                                       .strip())
                        except OSError:
                            mms = None
                            break
                    if mms and mm in mms:
                        if members is not None and \
                                sorted(members) != \
                                sorted(mms):
                            return None
                        members = mms
            if members is None:
                return None
            for m in members:
                sub = _block_parent_ids(m)
                if not sub:
                    return None
                parents |= sub
        return parents
    except (OSError, ValueError):
        return None


def _placement_geometry(directory, cand):
    """(earned_bool, loc_hash, domain_name) for a
    candidate anchor path (file or parent geometry).
    Earned: root-separated, different st_dev,
    different mount source, candidate fstype not
    volatile/remote. Loc hash binds realpath+dev+
    mount source+fstype (hash only, no path leak)."""
    try:
        pub = Path(os.path.realpath(str(directory)))
        pub_dev = os.stat(pub).st_dev
        real = Path(os.path.realpath(str(cand)))
        if real == pub or pub in real.parents:
            return False, None, "same_tree"
        probe = real if os.path.exists(real) \
            else real.parent
        dev = os.stat(probe).st_dev
    except OSError:
        return False, None, "unreadable"
    common = os.path.commonpath([str(pub), str(real)])
    pm = _mount_info(pub)
    cm = _mount_info(probe)
    if pm is None or cm is None:
        return False, None, "mountinfo_unreadable_named"
    _att_pub = os.environ.get(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_PUBLISH")
    _att_cand = os.environ.get(
        "GS_PUBLISH_JOURNAL_PLACEMENT_DOMAIN_ANCHOR")
    if "zfs" in (pm[0], cm[0]):
        return False, loc if False else _sha(
            json.dumps([str(real), cm[0], cm[1]],
                       separators=(",", ":"))
            .encode()), \
            "zfs_vdev_unverified_named_disclosure"
    _pub_parents = _source_block_parents(pm) \
        if pm[0] == "btrfs" else \
        _block_parent_ids(pm[4])
    _cand_parents = _source_block_parents(cm) \
        if cm[0] == "btrfs" else \
        _block_parent_ids(cm[4])
    _pub_serial = _disk_serial_hash(_pub_parents)
    _cand_serial = _disk_serial_hash(_cand_parents)
    _pub_serial_set = _disk_serial_hashes(_pub_parents)
    _cand_serial_set = _disk_serial_hashes(
        _cand_parents)
    if _pub_serial_set & _cand_serial_set:
        return False, _sha(b"serial-overlap"), \
            "same_disk_serial_partial_coverage_named_disclosure"
    _pub_magic = _statfs_magic(pub)
    _cand_magic = _statfs_magic(probe)
    _serial_env = os.environ.get(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED")
    if _serial_env not in (None, "0", "1"):
        return False, _sha(b"serial-env-junk"), \
            "serial_unavailable_attested_env_junk_named_disclosure"
    loc = _sha(json.dumps(
        [str(real), dev, cm[0], cm[1], cm[3], cm[4],
         cm[5], _att_pub, _att_cand,
         sorted(_pub_parents or []),
         sorted(_cand_parents or []),
         _pub_magic, _cand_magic,
         _pub_serial, _cand_serial, _serial_env],
        separators=(",", ":")).encode())
    if common != os.sep:
        return False, loc, "not_root_separated"
    if dev == pub_dev:
        return False, loc, "same_device"
    if cm[1] == pm[1]:
        return False, loc, "same_mount_source_bind_or_remount"
    if cm[0].split(".")[0] in _VOLATILE_FSTYPES or \
            cm[0].startswith("fuse"):
        return False, loc, \
            f"volatile_or_remote_fstype_{cm[0]}"
    _allow = ("ext2", "ext3", "ext4", "xfs", "btrfs",
              "zfs", "f2fs", "vfat", "exfat", "ntfs3")
    if cm[0] not in _allow or pm[0] not in _allow:
        return False, loc, \
            f"fstype_not_persistent_local_allowlist_{cm[0]}"
    if cm[3] == pm[3]:
        return False, loc, "same_mount_id"
    def _mm_ok(mm, d):
        try:
            maj, mnr = mm.split(":")
            return int(maj) == os.major(d) and \
                int(mnr) == os.minor(d)
        except (ValueError, AttributeError):
            return False
    def _anon_ok(mount, parents):
        # btrfs/zfs anonymous st_dev (major 0):
        # mountinfo mm cannot match st_dev; parents
        # must instead verify via source device.
        # Parents None falls through to the named
        # btrfs/zfs unverified disclosure below.
        return mount[0] in ("btrfs", "zfs") \
            and mount[4].startswith("0:")
    if not (_mm_ok(cm[4], dev)
            or _anon_ok(cm, _cand_parents)) or \
            not (_mm_ok(pm[4], pub_dev)
                 or _anon_ok(pm, _pub_parents)):
        return False, loc, "mountinfo_st_dev_mismatch"
    if cm[5] != "/" or pm[5] != "/":
        return False, loc, "bind_mount_root_offset"
    if _pub_parents is None or \
            _cand_parents is None:
        if "zfs" in (pm[0], cm[0]):
            return False, loc, \
                "zfs_vdev_unverified_named_disclosure"
        if "btrfs" in (pm[0], cm[0]):
            return False, loc, \
                "btrfs_member_devices_unverified_named_disclosure"
        return False, loc, \
            "block_parent_unverified_named_disclosure"
    if _pub_parents & _cand_parents:
        return False, loc, \
            "same_parent_block_device_partitions_or_slaves"
    if _pub_magic != _STATFS_MAGIC.get(pm[0]) or \
            _cand_magic != _STATFS_MAGIC.get(cm[0]):
        return False, loc, \
            "statfs_magic_mountinfo_fstype_mismatch_named"
    _label_re = r"[A-Za-z0-9][A-Za-z0-9._-]{7,127}"
    if not _att_pub or not _att_cand or \
            not re.fullmatch(_label_re, _att_pub) or \
            not re.fullmatch(_label_re, _att_cand) or \
            _att_pub.casefold() == _att_cand.casefold():
        return False, loc, \
            "domain_attestation_missing_or_same_named_not_proof"
    if _pub_serial is not None and \
            _pub_serial == _cand_serial:
        return False, loc, \
            "same_disk_serial_named_disclosure"
    if (_pub_serial is None) != \
            (_cand_serial is None):
        return False, loc, \
            "serial_partial_exposure_named_disclosure"
    for _att, _serial, _peer in (
            (_att_pub, _pub_serial, _cand_serial),
            (_att_cand, _cand_serial, _pub_serial)):
        if _serial is not None and \
                _serial[:12] not in _att.casefold():
            return False, loc, \
                "attestation_label_not_serial_bound_named_not_proof"
        if _peer is not None and \
                _peer[:12] in _att.casefold():
            return False, loc, \
                "attestation_label_contains_peer_serial_named_not_proof"
    if _pub_serial is None and _cand_serial is None:
        # Both-sides serial unavailable: labels alone
        # cannot distinguish same-disk partitions
        # beyond parent disjointness; attested-only
        # earning is explicit opt-in, never default.
        if _serial_env != "1":
            return False, loc, \
                "serial_unavailable_both_sides_named_disclosure"
        return True, loc, \
            "different_mount_source_serial_unavailable_attested_only_not_restore_domain_proof"
    return True, loc, \
        "different_mount_source_serial_bound_attested_domain_not_restore_domain_proof"


def _valid_repair_epoch(doc):
    """state/8 + anchor/6 epoch/chain field junk."""
    epoch = doc.get("repair_epoch")
    anchor = doc.get("repair_epoch_anchor")
    base = doc.get("repair_chain_base")
    base_count = doc.get("repair_chain_base_count")
    hashes = doc.get("repair_chain_hashes")
    count = doc.get("repair_count")
    return type(epoch) is int \
        and not isinstance(epoch, bool) \
        and epoch >= 0 \
        and ((epoch == 0 and anchor is None) or
             (epoch > 0 and type(anchor) is str
              and _SHA_RE.fullmatch(anchor))) \
        and type(base) is str \
        and bool(_SHA_RE.fullmatch(base)) \
        and type(base_count) is int \
        and not isinstance(base_count, bool) \
        and type(count) is int \
        and not isinstance(count, bool) \
        and 0 <= base_count <= count \
        and _valid_hash_list(hashes, _REPAIR_CAP) \
        and len(hashes) == count - base_count \
        and type(doc.get(
            "repair_legacy_base_seen")) is bool \
        and type(doc.get(
            "pre7_pruned_keys_seen")) is bool


def _repair_head_next2(prev_head, receipt_hash,
                       epoch, count):
    return _sha(json.dumps(
        ["repair-chain/2", prev_head, receipt_hash,
         epoch, count], separators=(",", ":")).encode())


def _repair_chain_recomputes(doc):
    head = doc.get("repair_chain_base")
    base_count = int(
        doc.get("repair_chain_base_count") or 0)
    for i, h in enumerate(
            doc.get("repair_chain_hashes") or []):
        head = _repair_head_next2(
            head, h,
            int(doc.get("repair_epoch") or 0),
            base_count + i + 1)
    return head == doc.get("repair_head")


def _chain_head_at(base, hashes, epoch,
                   base_count, count):
    """Head after (count-base_count) hashes, or None
    when count is outside the comparable range."""
    if count < base_count or \
            count - base_count > len(hashes or []):
        return None
    head = base
    for i in range(count - base_count):
        head = _repair_head_next2(
            head, hashes[i], epoch,
            base_count + i + 1)
    return head


def _repair_keys_hash(state):
    return _sha(json.dumps(
        [sorted(state.get(
            "bloom_repair_tombstone_keys") or []),
         list(state.get("repair_chain_hashes")
              or []),
         sorted(state.get(
             "bloom_repair_tombstones") or [])],
        separators=(",", ":")).encode())


def _epoch_anchor_digest(doc):
    """Epoch anchor over predecessor fields only (no
    token hash): a lagging pre-rotation anchor can
    be verified as the archived predecessor vs an
    offline fork from its own fields."""
    return _sha(json.dumps(
        [doc.get("repair_epoch_anchor"),
         int(doc.get("repair_epoch") or 0),
         _repair_keys_hash(doc),
         doc.get("repair_head"),
         int(doc.get("repair_count") or 0),
         bool(doc.get("repair_legacy_base_seen")),
         bool(doc.get("pre7_pruned_keys_seen")),
         int(doc.get("seq") or 0),
         doc.get("head")],
        separators=(",", ":")).encode())


def _predecessor_matches(state, anchor):
    return int(anchor.get("repair_epoch") or 0) == \
        int(state.get("repair_epoch") or 0) - 1 and \
        state.get("repair_epoch_anchor") is not None \
        and _epoch_anchor_digest(anchor) == \
        state.get("repair_epoch_anchor")


def repair_epoch_rotate_token(
        derived_key, dir_id, epoch, repair_head,
        repair_count, keys_hash, seq=0, head=None,
        epoch_anchor=None, markers=(False, False)):
    """Operator rotation token: HMAC over dir/epoch/
    head/count/keys-hash. Bare env 1 never rotates;
    no key never rotates (unauthenticated rollover
    would launder tombstone erasure)."""
    if derived_key is None:
        return None
    msg = b"\x00".join((
        b"repair-epoch-rotate-v1",
        str(dir_id).encode(),
        str(epoch or 0).encode(),
        str(repair_head or "").encode(),
        str(repair_count or 0).encode(),
        str(keys_hash or "").encode(),
        str(seq or 0).encode(),
        str(head or "").encode(),
        str(epoch_anchor or "").encode(),
        str(bool(markers and markers[0])).encode(),
        str(bool(markers and len(markers) > 1
                 and markers[1])).encode()))
    return hmac.new(derived_key, msg,
                    hashlib.sha256).hexdigest()


def _valid_repair_receipts(val, seq):
    if type(val) is not list or len(val) > 64:
        return False
    seen = set()
    for r in val:
        if type(r) is not dict or set(r) != {
                "action", "txid_sha256", "journal_seq",
                "state_seq", "state_head", "at",
                "token_hash"} \
                or r.get("action") not in (
                    "bloom_probable",
                    "witness_home_relocation") \
                or type(r.get("token_hash")) is not str \
                or not _SHA_RE.fullmatch(
                    r["token_hash"]) \
                or type(r["txid_sha256"]) is not str \
                or not _SHA_RE.fullmatch(
                    r["txid_sha256"]) \
                or type(r["journal_seq"]) is not int \
                or isinstance(r["journal_seq"], bool) \
                or not 0 <= r["journal_seq"] \
                or type(r["state_seq"]) is not int \
                or isinstance(r["state_seq"], bool) \
                or not 0 <= r["state_seq"] <= seq \
                or type(r["state_head"]) is not str \
                or not _SHA_RE.fullmatch(
                    r["state_head"]) \
                or type(r["at"]) is not int \
                or isinstance(r["at"], bool) \
                or r["at"] < 0:
            return False
        k = (r["action"], r["txid_sha256"],
             r["journal_seq"], r["state_seq"],
             r["state_head"], r["token_hash"])
        if k in seen:
            return False
        seen.add(k)
    return True


def _valid_hash_list(val, cap):
    return type(val) is list and len(val) <= cap \
        and all(type(h) is str
                and _SHA_RE.fullmatch(h) for h in val) \
        and len(set(val)) == len(val)


def _repair_receipt_hash(receipt):
    return _sha(json.dumps(
        receipt, sort_keys=True,
        separators=(",", ":")).encode())


def _repair_receipt_key(digest, journal_seq,
                        state_seq, state_head,
                        action="bloom_probable",
                        token_hash="0" * 64):
    return _repair_receipt_hash({
        "action": action,
        "txid_sha256": digest,
        "journal_seq": journal_seq or 0,
        "state_seq": state_seq or 0,
        "state_head": state_head or "",
        "at": 0, "token_hash": token_hash})


def _repair_head_next(prev_head, receipt):
    return _sha(json.dumps(
        [prev_head, receipt], sort_keys=True,
        separators=(",", ":")).encode())


def _cap_refuse(val, cap):
    if len(val) > cap:
        raise PublishRefused(
            "publish journal repair receipt capacity "
            f"exhausted ({cap}); refusing rather "
            "than silently dropping tombstones -- "
            "operator rotation of the publish "
            "directory owed")
    return val


def _repair_tombstone_key(dir_id, action, digest,
                          journal_seq):
    # Bound to the directory: foreign keys unioned
    # under overrides cannot retire a transplant.
    return _sha(json.dumps(
        [dir_id, action, digest, journal_seq or 0],
        separators=(",", ":")).encode())


def _append_repair_receipt(state, receipt):
    receipts = list(
        state.get("bloom_repair_receipts") or [])
    tomb = list(
        state.get("bloom_repair_tombstones") or [])
    _keys = list(state.get(
        "bloom_repair_tombstone_keys") or [])
    _new_key = _repair_tombstone_key(
        state["dir_id"], receipt["action"],
        receipt["txid_sha256"],
        receipt["journal_seq"])
    if _new_key in _keys:
        # Duplicate append would self-brick on next
        # load (duplicate receipts are junk); the
        # repair is already receipted, noop.
        return
    _epoch_local = int(
        state.get("repair_count") or 0) - int(
        state.get("repair_chain_base_count") or 0)
    if _epoch_local >= _REPAIR_CAP or (
            _new_key not in _keys
            and len(_keys) >= _REPAIR_CAP):
        raise PublishRefused(
            "publish journal repair receipt capacity "
            "exhausted (320 this epoch); refusing "
            "rather than silently dropping "
            "tombstones -- operator repair epoch "
            "rotation owed (HMAC token via "
            "GS_PUBLISH_JOURNAL_REPAIR_ROTATE, "
            "rotate_repair_epoch)")
    if _new_key not in _keys:
        _keys.append(_new_key)
    state["bloom_repair_tombstone_keys"] = _keys
    receipts.append(receipt)
    while len(receipts) > 64:
        old = receipts.pop(0)
        tomb.append(_repair_receipt_key(
            old["txid_sha256"], old["journal_seq"],
            old["state_seq"], old["state_head"],
            old["action"], old["token_hash"]))
    state["bloom_repair_receipts"] = receipts
    state["bloom_repair_tombstones"] = _cap_refuse(
        tomb, _REPAIR_CAP)
    _rh = _repair_receipt_hash(receipt)
    _hashes = list(
        state.get("repair_chain_hashes") or [])
    if "repair_chain_base" not in state:
        state["repair_chain_base"] = \
            state.get("repair_head") or \
            _genesis_head(state["dir_id"])
        state["repair_chain_base_count"] = int(
            state.get("repair_count") or 0)
    _hashes.append(_rh)
    state["repair_chain_hashes"] = _hashes
    state["repair_count"] = int(
        state.get("repair_count") or 0) + 1
    state["repair_head"] = _repair_head_next2(
        state.get("repair_head")
        or _genesis_head(state["dir_id"]), _rh,
        int(state.get("repair_epoch") or 0),
        state["repair_count"])


def _ancestor_placement(directory, scope,
                        anchor_path=None, state=None,
                        anchors=None):
    return _ancestor_placement_detail(
        directory, scope, anchor_path, state,
        anchors)[0]


def _ancestor_placement_detail(directory, scope,
                               anchor_path=None,
                               state=None,
                               anchors=None):
    """earned_separate_mount_domain |
    disclosure_only_same_tree | none_weak_scope |
    unverified. Earned only for clean scope whose
    agreeing HMAC configured/witness anchor geometry
    is root-separated + different device + different
    mount source (non-volatile fstype) AND the
    placement-at-seq stamp in state/anchor matches
    the current loc hash with stamp seq <= state
    seq. No stamp (legacy/copy just landed) earns
    nothing retroactively; seq check additionally
    requires publish_seq > stamp. Placement is a
    local read, not authenticity; earning under
    require_ancestor_bound also needs HMAC state."""
    if scope not in ("operator_configured_external",
                     "witness_external",
                     "witness_external_post_migration",
                     "operator_configured_external_"
                     "post_migration"):
        if scope == "unverified_genesis_or_migration":
            return "unverified", \
                "none_or_disclosure_only"
        return "none_weak_scope", \
            "none_or_disclosure_only"
    if directory is None or state is None:
        return "disclosure_only_same_tree", \
            "none_or_disclosure_only"
    candidates = []
    try:
        ext, src = _resolve_external_anchor(
            anchor_path, directory)
    except PublishRefused:
        ext, src = None, ""
    if ext is not None and src.startswith(
            "external_configured"):
        candidates.append(("external", Path(ext)))
    try:
        wpath, _ws = _witness_path(
            directory, (state or {}).get("dir_id"))
    except PublishRefused:
        wpath = None
    if wpath is not None:
        candidates.append(("witness", Path(wpath)))
    _agree = {}
    for _w, _a in anchors or []:
        if type(_a) is dict and \
                _a.get("dir_id") == \
                state.get("dir_id") and type(
                    _a.get("seq")) is int and \
                _a["seq"] <= state.get("seq", 0) and \
                (_a["seq"] < state.get("seq", 0)
                 or _a.get("head") ==
                 state.get("head")) and \
                _a.get("anchor_auth") == "hmac-sha256":
            _agree[_w] = _a
    _stamp_seq = state.get(
        "ancestor_placement_at_seq")
    _stamp_loc = state.get(
        "ancestor_placement_loc_hash")
    _weakened = state.get(
        "ancestor_placement_weakened_at_seq")
    for where, cand in candidates:
        if where not in _agree:
            continue
        try:
            if cand.is_symlink() or \
                    not _regular(cand):
                continue
        except OSError:
            continue
        earned, loc, _domain = _placement_geometry(
            directory, cand)
        if not earned:
            continue
        # Stamp must match this loc, predate-or-equal
        # current seq, and not be weakened after it.
        # Anchor stamp may corroborate an older state
        # stamp only at the same loc (later stamp is
        # conservative, adopted in _ensure_state).
        if type(_stamp_seq) is int and \
                not isinstance(_stamp_seq, bool) and \
                0 <= _stamp_seq <= state.get("seq", 0) \
                and _stamp_loc == loc and not (
                    type(_weakened) is int
                    and _weakened >= _stamp_seq):
            _strength = (
                "serial_unavailable_attested_only_"
                "not_restore_domain_proof"
                if "serial_unavailable_attested_only"
                in _domain else
                "operator_attested_labels_not_"
                "restore_domain_proof")
            return "earned_separate_mount_domain", \
                _strength
    return "disclosure_only_same_tree", \
        "none_or_disclosure_only"


def _gen_key_or_none(key=None):
    try:
        return _journal_key(key)[0]
    except Exception:
        return None


def _gen_key_state(key=None):
    try:
        return _journal_key(key)[0], False
    except Exception:
        return None, True


def _status_doc(mode, alarms, blocked, st,
                seq_default=None, scope=None,
                placement=None, attestation=None,
                append_witness=None, gen_key=None,
                gen_junk=False):
    seen = (st or {}).get("seen", [])
    doc = {"anchor_mode": mode, "alarms": alarms,
           "blocked": blocked,
           "seq": (st or {}).get("seq", 0) if st
           else seq_default,
           "head": (st or {}).get("head"),
           "state_auth": (st or {}).get("state_auth"),
           "seen_txids": [e["txid_sha256"] for e in seen],
           "seen_name_hashes": [
               e.get("name_hashes") for e in seen],
           "pruned_segments": list(
               (st or {}).get("pruned_segments")
               or []),
           "witness_migration_at_seq": (
               (st or {}).get(
                   "witness_migration_at_seq")
               if type((st or {}).get(
                   "witness_migration_at_seq")) is int
               else None),
           "restore_scope": scope or _restore_scope(mode),
           "restore_ancestor_placement":
               placement or "unverified",
           "ancestor_placement_attestation": (
               attestation if attestation in (
                   "operator_attested_labels_"
                   "not_restore_domain_proof",
                   "serial_unavailable_attested_"
                   "only_not_restore_domain_proof")
               and placement ==
               "earned_separate_mount_domain"
               else "none_or_disclosure_only"),
           "append_witness": (
               append_witness
               if append_witness in _APPEND_VALUES
               else "unconfigured_named_owed"),
           "append_witness_migration_at_seq": (
               (st or {}).get(
                   "append_witness_migration_at_seq")
               if type((st or {}).get(
                   "append_witness_migration_at_seq"))
               is int else None),
           "append_witness_checkpoint_entries": (
               (st or {}).get(
                   "append_witness_checkpoint_"
                   "entries")
               if type((st or {}).get(
                   "append_witness_checkpoint_"
                   "entries")) is int else 0),
           "append_witness_domain": (
               (st or {}).get(
                   "append_witness_domain")
               if type((st or {}).get(
                   "append_witness_domain")) is str
               else "unconfigured_named_owed"),
           "append_witness_domain_at_seq": (
               (st or {}).get(
                   "append_witness_domain_at_seq")
               if type((st or {}).get(
                   "append_witness_domain_at_seq"))
               is int else None),
           "append_witness_log_entries": (
               (st or {}).get("_append_log_entries")
               if type((st or {}).get(
                   "_append_log_entries")) is int
               else None),
           "append_witness_checkpoint_exact": bool(
               (st or {}).get(
                   "_append_checkpoint_exact")),
           "append_witness_checkpoint_tail": (
               (st or {}).get(
                   "append_witness_checkpoint_tail")
               if type((st or {}).get(
                   "append_witness_checkpoint_tail"))
               is str else None),
           "append_receipt": (
               (st or {}).get("_append_receipt")
               if (st or {}).get(
                   "_append_receipt")
               in _RECEIPT_VALUES
               else "unconfigured_named_owed"),
           "append_receipt_at_seq": (
               (st or {}).get(
                   "_append_receipt_at_seq")
               if type((st or {}).get(
                   "_append_receipt_at_seq")) is int
               else None),
           "append_receipt_domain": (
               (st or {}).get(
                   "_append_receipt_domain")
               if type((st or {}).get(
                   "_append_receipt_domain")) is str
               else "unconfigured_named_owed"),
           "append_receipt_writes": (
               (st or {}).get(
                   "_append_receipt_writes")
               if type((st or {}).get(
                   "_append_receipt_writes")) is int
               else None),
           "append_receipt_chain": (
               (st or {}).get(
                   "_append_receipt_chain")
               if type((st or {}).get(
                   "_append_receipt_chain")) is str
               else "unconfigured_named_owed"),
           "append_receipt_writes_anchored": (
               (st or {}).get(
                   "append_receipt_writes_"
                   "anchored")
               if type((st or {}).get(
                   "append_receipt_writes_"
                   "anchored")) is int else 0),
           "append_receipt_head_hash": (
               (st or {}).get(
                   "append_receipt_head_hash")
               if type((st or {}).get(
                   "append_receipt_head_hash"))
               is str else None),
           "append_receipt_anchored_lag": (
               max(0, int((st or {}).get(
                   "_append_receipt_writes") or 0)
                   - int((st or {}).get(
                       "_anchored_persisted_"
                       "writes")
                       if type((st or {}).get(
                           "_anchored_persisted_"
                           "writes")) is int
                       else (st or {}).get(
                           "append_receipt_writes_"
                           "anchored") or 0))
               if type((st or {}).get(
                   "_append_receipt_writes")) is int
               else None),
           "receipt_rollback_window": (
               "anchored_writes_head_in_state_"
               "anchor_coordinated_restore_incl_"
               "receipt_and_pre_anchor_migration_"
               "rollback_named_not_closed"),
           "append_receipt_migration_window": (
               "pre_anchor_migration_receipt_"
               "rollback_named_until_first_"
               "anchored_publish_not_closed"
               if st is None else
               "pre_anchor_migration_receipt_"
               "rollback_named_until_first_"
               "anchored_publish_not_closed"
               if (st or {}).get("_append_receipt")
               in _RECEIPT_VALUES
               and (st or {}).get("_append_receipt")
               != "unconfigured_named_owed"
               and int((st or {}).get(
                   "_anchored_persisted_writes")
                   if type((st or {}).get(
                       "_anchored_persisted_"
                       "writes")) is int
                   else (st or {}).get(
                       "append_receipt_writes_"
                       "anchored") or 0) == 0
               else "anchored_or_unconfigured_"
               "no_migration_window"),
           "legacy_prefix_bound_entries": (
               (st or {}).get(
                   "legacy_prefix_bound_entries")
               if type((st or {}).get(
                   "legacy_prefix_bound_entries"))
               is int else 0),
           "legacy_loc": (
               "loc_unproven_named_bound_prefix_only"
               if type((st or {}).get(
                   "legacy_prefix_bound_entries"))
               is int and (st or {}).get(
                   "legacy_prefix_bound_entries") > 0
               else "no_legacy_prefix"),
           "pre7_rotation_due": bool(
               (st or {}).get(
                   "_pre7_pruned_keys_underivable")
               or (st or {}).get(
                   "pre7_pruned_keys_seen")),
           "identical_copy_window": (
               "same_inode_same_tick_identical_"
               "content_named_not_closed"),
           "post_final_window": (
               "swap_after_final_recheck_named_"
               "caller_window_not_closed"),
           "coordinated_snapshot_replay": (
               "append_witness_configured_current_"
               "keyed_snapshot_replay_refused"
               if append_witness ==
               "configured_current_keyed"
               and not blocked
               else "append_witness_configured_"
               "unauthenticated_named_not_proof"
               if append_witness ==
               "configured_current_"
               "unauthenticated_named"
               else "named_not_closed_external_"
               "append_only_witness_owed"),
           "ancestor_placement_at_seq": (
               (st or {}).get(
                   "ancestor_placement_at_seq")
               if type((st or {}).get(
                   "ancestor_placement_at_seq")) is int
               else None),
           "ancestor_placement_weakened_at_seq": (
               (st or {}).get(
                   "ancestor_placement_"
                   "weakened_at_seq")
               if type((st or {}).get(
                   "ancestor_placement_"
                   "weakened_at_seq")) is int
               else None),
           "repair_count": int(
               (st or {}).get("repair_count") or 0),
           "repair_epoch": int(
               (st or {}).get("repair_epoch") or 0),
           "repair_chain": (
               "legacy_base_unverified_named"
               if (st or {}).get(
                   "_repair_chain_legacy_base")
               or (st or {}).get(
                   "repair_legacy_base_seen")
               or (int((st or {}).get(
                       "repair_epoch") or 0) == 0
                   and int((st or {}).get(
                       "repair_chain_base_count")
                       or 0) > 0)
               else "recomputed_current_epoch"
               if (st or {}).get(
                   "repair_chain_hashes")
               else "genesis_or_epoch_base"),
           "repair_head": (st or {}).get(
               "repair_head"),
           "repair_epoch_anchor": (st or {}).get(
               "repair_epoch_anchor"),
           "repair_chain_digest": _sha(json.dumps(
               [(st or {}).get("repair_chain_base"),
                int((st or {}).get(
                    "repair_chain_base_count") or 0),
                list((st or {}).get(
                    "repair_chain_hashes") or [])],
               separators=(",", ":")).encode())
               if st else None,
           "repair_keys_hash": _repair_keys_hash(st)
               if st and st.get("dir_id") else None,
           "repair_capacity_remaining": max(0, min(
               _REPAIR_CAP - (
                   int((st or {}).get(
                       "repair_count") or 0)
                   - int((st or {}).get(
                       "repair_chain_base_count")
                       or 0)),
               _REPAIR_CAP - len((st or {}).get(
                   "bloom_repair_tombstone_keys")
                   or []),
               _REPAIR_CAP - len((st or {}).get(
                   "bloom_repair_tombstones")
                   or []))),
           "pre7_pruned_tombstone_keys": (
               "underivable_named"
               if (st or {}).get(
                   "_pre7_pruned_keys_underivable")
               or (st or {}).get(
                   "pre7_pruned_keys_seen")
               else "none_or_searchable"),
           "bloom_repair_receipts": len(
               (st or {}).get(
                   "bloom_repair_receipts") or []),
           "pruned_bloom_fp_estimate":
               _bloom_fp_estimate(st),
           "status_generation_auth": (
               "hmac-sha256" if gen_key
               else "junk_key_refused_generation_"
               "never_verifies" if gen_junk
               else "unkeyed_consistency_named_"
               "not_authenticity"),
           "status_generation_window": (
               "hmac_key_holder_authenticity_"
               "unkeyed_recompute_forgery_named"
               if gen_key else
               "junk_key_blocked_generation_"
               "named_never_verifies" if gen_junk
               else "field_binding_consistency_"
               "recompute_forgery_named_not_"
               "authenticity")}
    doc["restore_scope_bound"] = \
        _restore_scope_bound(doc["restore_scope"])
    doc["status_generation"] = \
        _status_generation_value(doc, gen_key)
    return doc


def anchor_status(directory, key=None,
                  allow_unauthenticated=None,
                  allow_unbound=None,
                  allow_rollback=None,
                  anchor_path=None,
                  _dir_fd=None) -> dict:
    """Read-only anchor check for readers: returns
    {anchor_mode, alarms, blocked, seq, head,
    state_auth, seen_txids, seen_name_hashes,
    restore_scope, status_generation}. With _dir_fd
    (reader_lock pinned inode) journal/state/in-dir
    anchor read dir_fd-relative, so a path rename+
    replace cannot substitute another directory's
    status (ABA); the external anchor remains
    path-based and dir_id-bound. Creates nothing."""
    _st = None
    _gen_key, _gen_junk = _gen_key_state(key)
    try:
        directory = _check_dir(directory)
        if _dir_fd is not None:
            _journal_present = _exists_at(
                _dir_fd, JOURNAL_NAME)
        else:
            _journal_present = _load_journal(
                directory, _skip_auth=True) is not None
        if _journal_present:
            if _dir_fd is not None:
                blocked = ("publish journal present in "
                           "pinned directory; recovery "
                           "owed before reading")
            else:
                blocked = journal_blocks(
                    directory, key=key,
                    allow_unauthenticated=
                    allow_unauthenticated,
                    allow_unbound=allow_unbound,
                    allow_rollback=allow_rollback,
                    anchor_path=anchor_path)
            try:
                _st = _load_state(
                    directory, _journal_key(key)[0],
                    _dir_fd, allow_unauthenticated,
                    allow_unbound)
            except PublishRefused:
                _st = None
            return _status_doc(
                None, ["journal_present"],
                blocked or
                "publish journal present; recovery owed",
                _st, append_witness=
                _append_witness_value(
                    directory, _st,
                    _journal_key(key)[0])[0]
                if _st is not None else None,
                gen_key=_gen_key, gen_junk=_gen_junk)
        derived = _journal_key(key)[0]
        st = _load_state(directory, derived, _dir_fd,
                         allow_unauthenticated,
                         allow_unbound)
        _st = st
        anchors = _load_anchors(
            directory, derived, _dir_fd,
            allow_unauthenticated, anchor_path,
            state=st)
        mode = _check_anchor(
            directory, st, anchors, allow_rollback,
            allow_unbound, _dir_fd, anchor_path)
    except PublishRefused as exc:
        _av = None
        if _st is None:
            try:
                if _resolve_append_witness(
                        directory) is not None:
                    _av = "configured_blocked"
            except Exception:
                _av = "configured_blocked"
        if _st is not None:
            try:
                _av = _append_witness_value(
                    directory, _st,
                    _journal_key(key)[0])[0]
            except Exception:
                _av = "configured_blocked"
        return _status_doc(
            None, ["anchor_refused"], str(exc), _st,
            append_witness=_av,
            gen_key=_gen_key, gen_junk=_gen_junk)
    except OSError as exc:
        return _status_doc(
            None, ["anchor_unreadable"],
            f"anchor status unreadable: {exc}", None,
            gen_key=_gen_key, gen_junk=_gen_junk)
    # Epoch/chain status must match publish: readers
    # never earn on a state publish would refuse.
    _epoch_blocked = None
    _extra_alarms = []
    if st is not None:
        _s_epoch = int(st.get("repair_epoch") or 0)
        for _w, _a in anchors:
            if _a is None or _a.get("dir_id") != \
                    st.get("dir_id"):
                continue
            _a_epoch = int(
                _a.get("repair_epoch") or 0)
            if _a_epoch > _s_epoch:
                _epoch_blocked = (
                    "publish journal repair epoch "
                    "rollback/unverified: anchor "
                    f"epoch {_a_epoch} ahead of "
                    f"state epoch {_s_epoch}; "
                    "recovery/rotation owed")
                break
            if _a.get("anchor_auth") != \
                    "hmac-sha256" and (
                    _a_epoch != _s_epoch or (
                        int(_a.get("repair_count")
                            or 0) == int(
                            st.get("repair_count")
                            or 0) and _a.get(
                            "repair_head") != st.get(
                            "repair_head"))):
                _extra_alarms.append(
                    "unauthenticated_anchor_fork_named")
            if _a_epoch < _s_epoch and \
                    _a.get("anchor_auth") == \
                    "hmac-sha256" and \
                    _predecessor_matches(st, _a):
                _extra_alarms.append(
                    "pre_rotation_predecessor_verified")
                continue
            if _a_epoch < _s_epoch and \
                    _a.get("anchor_auth") == \
                    "hmac-sha256":
                _epoch_blocked = (
                    "publish journal repair epoch "
                    "anchor pre-rotation in status: "
                    f"HMAC anchor epoch {_a_epoch} "
                    f"behind state epoch {_s_epoch} "
                    "(restored/offline fork anchor); "
                    "refusing")
                break
            if _a.get("anchor_auth") == \
                    "hmac-sha256" and \
                    _a_epoch == _s_epoch:
                if _s_epoch > 0 and _a.get(
                        "repair_epoch_anchor") != \
                        st.get("repair_epoch_anchor"):
                    _epoch_blocked = (
                        "publish journal repair "
                        "epoch fork in status; "
                        "refusing")
                    break
                _a_count = int(
                    _a.get("repair_count") or 0)
                _s_count = int(
                    st.get("repair_count") or 0)
                if _a_count >= _s_count:
                    _anc = _chain_head_at(
                        _a.get("repair_chain_base"),
                        _a.get("repair_chain_hashes"),
                        _a_epoch,
                        int(_a.get(
                            "repair_chain_base_count")
                            or 0), _s_count)
                    _want = st.get("repair_head")
                else:
                    _anc = _chain_head_at(
                        st.get("repair_chain_base"),
                        st.get("repair_chain_hashes"),
                        _s_epoch,
                        int(st.get(
                            "repair_chain_base_count")
                            or 0), _a_count)
                    _want = _a.get("repair_head")
                if _anc is not None and \
                        _anc != _want:
                    _epoch_blocked = (
                        "publish journal repair "
                        "chain fork in status; "
                        "refusing")
                    break
                if _anc is None and not (
                        _a_count == _s_count
                        and _a.get("repair_head")
                        == st.get("repair_head")):
                    _epoch_blocked = (
                        "publish journal repair "
                        "chain incomparable below "
                        "chain base in status; "
                        "refusing")
                    break
                # Union-adjusted capacity/keys-hash:
                # status must not promise room the
                # anchor union would brick.
                _keys = set(st.get(
                    "bloom_repair_tombstone_keys")
                    or []) | set(_a.get(
                        "bloom_repair_tombstone_keys")
                        or [])
                st["bloom_repair_tombstone_keys"] = \
                    sorted(_keys)
                _tomb = set(st.get(
                    "bloom_repair_tombstones")
                    or []) | set(_a.get(
                        "bloom_repair_receipt_hashes")
                        or [])
                st["bloom_repair_tombstones"] = \
                    sorted(_tomb)
                # Anchor-only markers block readers
                # too (partial rotation write).
                if _a.get("repair_legacy_base_seen"):
                    st["repair_legacy_base_seen"] = True
                if _a.get("pre7_pruned_keys_seen"):
                    st["pre7_pruned_keys_seen"] = True
                if _a.get("append_witness_seen"):
                    st["append_witness_seen"] = True
                _fork = _union_append_markers(
                    st, [(_w, _a)])
                if _fork and _epoch_blocked is None:
                    _epoch_blocked = _fork
                if not st.get(
                        "append_witness_loc_hash") and \
                        _a.get(
                            "append_witness_loc_hash"):
                    st["append_witness_loc_hash"] = \
                        _a["append_witness_loc_hash"]
                _am = _a.get(
                    "append_witness_migration_at_seq")
                if type(_am) is int:
                    _cur_am = st.get(
                        "append_witness_"
                        "migration_at_seq")
                    st["append_witness_"
                       "migration_at_seq"] = max(
                           _cur_am or 0, _am)
    _append_val, _append_refusal, _atail = \
        _append_witness_value(
            directory, st, derived)
    if st is not None:
        try:
            _apath = _resolve_append_witness(
                directory)
        except PublishRefused:
            _apath = None
            st["append_witness_domain"] = \
                "disclosure_junk_path_named_not_proof"
        if _apath is not None:
            st["append_witness_domain"] = \
                _append_domain(directory, _apath)
        else:
            st["append_witness_domain"] = \
                "unconfigured_named_owed"
            st["append_witness_domain_at_seq"] = None
    if _append_val == \
            "unconfigured_after_seen_named":
        _extra_alarms.append(
            "append_witness_unconfigured_after_seen")
    elif _append_val == \
            "configured_migration_unverified":
        _extra_alarms.append(
            "append_witness_migration_unverified")
    elif _append_val == \
            "configured_behind_heal_owed":
        _extra_alarms.append(
            "append_witness_behind_heal_owed")
    elif _append_val == (
            "configured_current_"
            "unauthenticated_named"):
        _extra_alarms.append(
            "append_witness_unauthenticated")
    elif _append_val == "configured_blocked":
        _extra_alarms.append(
            "append_witness_blocked")
        if _epoch_blocked is None:
            _epoch_blocked = _append_refusal
    _placement_detail = _ancestor_placement_detail(
        directory, _restore_scope(mode),
        anchor_path, st, anchors=anchors)
    if _epoch_blocked is not None:
        return _status_doc(
            mode, anchor_alarms(mode) +
            _extra_alarms + ["repair_epoch_blocked"],
            _epoch_blocked, st, seq_default=0,
            scope=_restore_scope(mode),
            placement=_placement_detail[0],
            attestation=_placement_detail[1],
            append_witness=_append_val,
            gen_key=_gen_key, gen_junk=_gen_junk)
    _scope = _restore_scope(mode)
    if _scope in ("operator_configured_external",
                  "operator_configured_external_"
                  "post_migration"):
        _ext, _src = _resolve_external_anchor(
            anchor_path, directory)
        if _ext is not None and (
                Path(_ext).parent ==
                Path(directory).parent or str(
                    Path(_ext)).startswith(
                    str(Path(directory).parent)
                    + os.sep)) and \
                _resolve_witness_dir(
                    directory)[0] is None:
            # Configured but sibling: parent restore
            # takes it, same weakness as default.
            _scope = ("configured_sibling_parent_"
                      "restore_unprotected")
    return _status_doc(
        mode, anchor_alarms(mode) + _extra_alarms,
        None, st,
        seq_default=0, scope=_scope,
        placement=_placement_detail[0],
        attestation=_placement_detail[1],
        append_witness=_append_val,
        gen_key=_gen_key, gen_junk=_gen_junk)


def anchor_status_at(held, directory, **kw):
    """anchor_status pinned to a held reader_lock inode.
    Junk/unheld refuses by name (blocked doc), never
    falls back to a path read."""
    if type(held) is not _ReaderLock or \
            getattr(held, "_dir_fd", None) is None:
        return _status_doc(
            None, ["reader_lock_missing"],
            "anchor status without held reader lock; "
            "refusing path read", None,
            gen_key=_gen_key_state(kw.get("key"))[0],
            gen_junk=_gen_key_state(kw.get("key"))[1])
    return anchor_status(directory, _dir_fd=held._dir_fd,
                         **kw)


# --- sidecar anchor-record authentication ---
# Pre/post records bound into gate/vertical sidecars (and
# the context trace) were unauthenticated naming: a sidecar
# writer could forge a plausible anchored mode. Sealing
# MACs the record (minus its auth field) under the journal
# key, domain-separated, bound to kind + artifact hash so
# a record cannot transplant across artifacts/kinds. With
# no key the record is named unauthenticated_no_key --
# alarm, never dressed. Legacy records (no auth field)
# alarm anchor_auth_missing; while a key IS available an
# unauthenticated/legacy record is a downgrade and refuses,
# mirroring journal auth. MAC proves key-holder authorship
# of the naming, not that the mode was true at publish.
def anchor_bind(*parts) -> str:
    """Hash binding an anchor record to its artifact."""
    try:
        canon = json.dumps(list(parts), sort_keys=True,
                           separators=(",", ":"),
                           allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PublishRefused(
            f"anchor bind junk parts: {exc}") from exc
    return hashlib.sha256(
        _SIDECAR_DOMAIN + canon).hexdigest()


def _record_canon(record: dict) -> bytes:
    body = {k: v for k, v in record.items()
            if k != "anchor_auth"}
    try:
        return json.dumps(body, sort_keys=True,
                          separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PublishRefused(
            f"anchor record junk canon: {exc}") from exc


def key_available(key=None) -> bool:
    """True when a journal key is available (junk key
    refuses via _journal_key, never silently False)."""
    return _journal_key(key)[0] is not None


def anchor_key_snapshot():
    """Raw key material snapshot for one publish/validate
    operation, so env rotation/removal between phases
    cannot produce a mixed pre/post artifact. Returns
    raw str/bytes or None; pass as key= to seal/verify.
    Weak identity fallback snapshots as None, matching
    _journal_key; weak dedicated key refuses there."""
    if JOURNAL_KEY_ENV in os.environ:
        return os.environ[JOURNAL_KEY_ENV]
    ident = os.environ.get(_IDENTITY_KEY_ENV)
    if ident and len(ident.encode(
            "utf-8", "surrogatepass")) >= 32:
        return ident
    return None


def dir_bind_token(directory) -> str:
    """Directory identity hash for sidecar binds: a
    sealed pair copied to another/recreated directory
    fails MAC there. Path itself never stored."""
    return _dir_binding(Path(directory))


def seal_anchor_record(record, kind, bind, key=None):
    """Copy of record + anchor_auth (MAC or named
    unauthenticated_no_key). Junk record/kind/bind
    refuses; key junk refuses via _journal_key."""
    if type(record) is not dict or \
            type(kind) is not str or not re.fullmatch(
            r"[a-z0-9][a-z0-9-]*", kind or "") or \
            type(bind) is not str or \
            not _SHA_RE.fullmatch(bind):
        raise PublishRefused(
            "anchor record seal junk record/kind/bind; "
            "refusing")
    if "anchor_auth" in record:
        raise PublishRefused(
            "anchor record already carries anchor_auth; "
            "refusing to reseal")
    derived, _src = _journal_key(key)
    out = dict(record)
    if derived is None:
        out["anchor_auth"] = {
            "auth": "unauthenticated_no_key"}
        return out
    mac = hmac.new(
        derived,
        _SIDECAR_DOMAIN + kind.encode("utf-8") + b"\x00"
        + bind.encode("ascii") + b"\x00"
        + _record_canon(record),
        hashlib.sha256).hexdigest()
    out["anchor_auth"] = {
        "auth": "hmac-sha256",
        "key_id": _key_id(derived), "mac": mac}
    return out


def verify_anchor_record(record, kind, bind, key=None):
    """Alarm list for a sealed/legacy anchor record.
    Authenticated+valid -> []. Unauthenticated/legacy
    with no key -> named alarm. Forgery, transplant,
    downgrade (unauthenticated/legacy while key
    available), authenticated without key, junk auth
    -> PublishRefused."""
    if type(record) is not dict or \
            type(kind) is not str or not re.fullmatch(
            r"[a-z0-9][a-z0-9-]*", kind or "") or \
            type(bind) is not str or \
            not _SHA_RE.fullmatch(bind):
        raise PublishRefused(
            "anchor record verify junk record/kind/bind; "
            "refusing")
    derived, _src = _journal_key(key)
    if "anchor_auth" not in record:
        auth = None
    else:
        auth = record["anchor_auth"]
        if auth is None:
            raise PublishRefused(
                "anchor record anchor_auth null junk; "
                "refusing")
    if auth is None:
        if derived is not None:
            raise PublishRefused(
                "anchor record legacy unauthenticated "
                "while a key is available (downgrade); "
                "refusing -- republish to seal")
        return ["anchor_auth_missing"]
    if type(auth) is not dict:
        raise PublishRefused(
            "anchor record anchor_auth junk; refusing")
    if auth == {"auth": "unauthenticated_no_key"}:
        if derived is not None:
            raise PublishRefused(
                "anchor record unauthenticated_no_key "
                "while a key is available (downgrade); "
                "refusing -- republish to seal")
        return ["anchor_unauthenticated_no_key"]
    if set(auth) != {"auth", "key_id", "mac"} or \
            auth.get("auth") != "hmac-sha256" or \
            type(auth.get("key_id")) is not str or \
            type(auth.get("mac")) is not str or \
            not _SHA_RE.fullmatch(auth["mac"]):
        raise PublishRefused(
            "anchor record anchor_auth junk; refusing")
    if derived is None:
        raise PublishRefused(
            "anchor record authenticated but no key "
            "available; refusing (never dressed)")
    if auth["key_id"] != _key_id(derived):
        raise PublishRefused(
            "anchor record key_id mismatch (foreign "
            "record or wrong key); refusing")
    want = hmac.new(
        derived,
        _SIDECAR_DOMAIN + kind.encode("utf-8") + b"\x00"
        + bind.encode("ascii") + b"\x00"
        + _record_canon(record),
        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, auth["mac"]):
        raise PublishRefused(
            "anchor record MAC mismatch (forged or "
            "transplanted naming); refusing")
    return []


def surface_auth_alarms(alarms, where="sidecar",
                        stream=None):
    """ANCHOR-ALARM lines for auth alarms; non-raising."""
    if type(alarms) is str:
        alarms = [alarms]
    alarms = list(alarms or [])
    out = stream if stream is not None else sys.stderr
    for token in alarms:
        try:
            print(f"ANCHOR-ALARM {where}: {token}; "
                  "anchor naming not authenticated",
                  file=out)
        except OSError:
            pass
    return alarms


def _seq_field(record, name):
    """(value|None, junk_bool) for a seq field."""
    if type(record) is not dict or name not in record:
        return None, False
    val = record[name]
    if type(val) is not int or isinstance(val, bool) \
            or val < 0:
        return None, True
    return val, False


def _head_field(record, name):
    if type(record) is not dict or name not in record:
        return None, False
    val = record[name]
    if val is None:
        return None, False
    if type(val) is not str or not _SHA_RE.fullmatch(val):
        return None, True
    return val, False


def _stale_policy(require_current, max_seq_lag,
                  _env_req=None, _env_lag=None,
                  _env_snap=False):
    """Resolve (require, max_lag, policy, source,
    refusal). Tri-state: explicit param wins over env;
    explicit False/None-lag veto is named, never silent;
    junk param or junk env refuses fail-closed (a
    mis-set freshness gate must not degrade to alarm)."""
    # Witness31 breaker: caller may pass a
    # pre-status-access env snapshot; evil status
    # keys must never flip policy mid-call.
    env_req = _env_req if _env_snap else \
        os.environ.get(
            "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT")
    env_lag = _env_lag if _env_snap else \
        os.environ.get(
            "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG")
    if require_current is not None and \
            type(require_current) is not bool:
        return None, None, "junk", "explicit", (
            "require_current junk (exact bool/None "
            "only); refusing")
    if max_seq_lag is not None and \
            max_seq_lag is not False and (
            type(max_seq_lag) is not int
            or isinstance(max_seq_lag, bool)
            or max_seq_lag < 0
            or max_seq_lag > 1000000):
        return None, None, "junk", "explicit", (
            "max_seq_lag junk (exact int "
            "0..1000000/None only); refusing")
    source = "default_alarm"
    require = require_current
    if require is None:
        if env_req is None or env_req == "0":
            require = False
            if env_req == "0":
                source = "env_off"
        elif env_req == "1":
            require = True
            source = "env_persistent"
        else:
            return None, None, "junk", "env", (
                "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT "
                "junk (0/1 only); refusing "
                "fail-closed")
    elif require is False and env_req == "1":
        source = "explicit_veto_env"
    elif require is True:
        source = "explicit"
    # Per-knob matrix: an explicit knob ignores its
    # env entirely (armed or junk, veto named when it
    # overrides an armed env); an unset knob reads
    # env and junk env refuses fail-closed. Explicit
    # require_current=False does not swallow the lag
    # knob, and vice versa.
    lag = max_seq_lag
    if lag is False:
        # Explicit disarm: vetoes env lag, policy
        # stays alarm (writer self-read exemption).
        if env_lag is not None and source in (
                "default_alarm", "env_off"):
            source = "explicit_veto_env"
        lag = None
    elif lag is None:
        if env_lag is not None:
            if not re.fullmatch(r"[0-9]{1,7}",
                                env_lag) or \
                    int(env_lag) > 1000000:
                return None, None, "junk", "env", (
                    "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG "
                    "junk (ASCII digits, "
                    "<=1000000 only); refusing "
                    "fail-closed")
            lag = int(env_lag)
            if source in ("default_alarm", "env_off"):
                source = "env_persistent"
    elif env_lag is not None and source in (
            "default_alarm", "env_off"):
        source = "explicit_veto_env"
    elif source in ("default_alarm", "env_off"):
        source = "explicit"
    if require:
        policy = "require_current"
    elif lag is not None:
        policy = f"max_seq_lag_{lag}"
    else:
        policy = "alarm"
    return require, lag, policy, source, None


def _checkpoint_ancestry(status, pub_seq, pub_head,
                         cur_seq, cur_head,
                         authenticated=False):
    """True iff pub is a prune-checkpoint boundary
    (segment upto_seq/head match) and the segment
    head chains via kept seen digests to cur head."""
    if type(status) is not dict or not cur_head:
        return False
    seen = status.get("seen_txids")
    if type(seen) is not list or not all(
            type(x) is str and _SHA_RE.fullmatch(x)
            for x in seen):
        return False
    if not authenticated:
        # Segment heads are state naming; only a
        # keyed (MAC) state authenticates them.
        return False
    segs = status.get("pruned_segments") or []
    if not segs or not all(
            type(x) is dict for x in segs):
        return False
    prev = 0
    prev_commit = None
    boundary = False
    for seg in segs:
        if type(seg.get("upto_seq")) is not int \
                or type(seg.get("count")) is not int \
                or type(seg.get("head")) is not str \
                or (seg.get("name_hashes") is not None
                    and not _valid_name_hashes(
                        seg.get("name_hashes"))) \
                or (type(seg.get("heads")) is list
                    and not all(
                        type(h) is str
                        for h in seg["heads"])) \
                or (type(seg.get("entries")) is list
                    and not all(
                        type(e) is dict and type(
                            e.get("txid_sha256"))
                        is str
                        for e in seg["entries"])):
            return False
        try:
            _commit = _segment_commit(
                prev_commit, seg)
        except (KeyError, TypeError, ValueError,
                AttributeError):
            return False
        if seg.get("commit") != _commit:
            return False
        prev_commit = seg["commit"]
        upto, count = seg.get("upto_seq"), \
            seg.get("count")
        if type(upto) is not int or \
                type(count) is not int or \
                upto != prev + count or \
                not seg.get("head") or \
                not _segment_chain_ok(seg, prev):
            return False
        if upto == pub_seq and \
                seg.get("head") == pub_head:
            boundary = True
        elif prev < pub_seq < upto:
            # Non-boundary pruned ancestry via
            # per-entry heads (commit-covered, keyed
            # state authenticated above).
            _heads = seg.get("heads")
            if type(_heads) is list and \
                    len(_heads) == count and \
                    _heads[pub_seq - prev - 1] == \
                    pub_head and \
                    _heads[-1] == seg.get("head"):
                boundary = True
        prev = upto
    if not boundary:
        return False
    last = segs[-1]
    delta = cur_seq - last["upto_seq"]
    if delta < 0 or len(seen) < delta:
        return False
    head = last["head"]
    for i, digest in enumerate(
            seen[-delta:] if delta else []):
        head = head_chain_next(
            head, digest, last["upto_seq"] + i + 1)
    return head == cur_head


_STATUS_GENERATION_KEYS = (
    "anchor_mode", "alarms", "blocked", "seq",
    "head",
    "state_auth", "seen_txids", "seen_name_hashes",
    "pruned_segments", "witness_migration_at_seq",
    "restore_scope", "restore_scope_bound",
    "restore_ancestor_placement",
    "ancestor_placement_attestation",
    "ancestor_placement_at_seq",
    "ancestor_placement_weakened_at_seq",
    "repair_count", "bloom_repair_receipts",
    "repair_epoch", "repair_chain", "repair_head",
    "repair_epoch_anchor", "repair_chain_digest",
    "repair_keys_hash", "repair_capacity_remaining",
    "pre7_pruned_tombstone_keys", "append_witness",
    "append_witness_migration_at_seq",
    "append_witness_checkpoint_entries",
    "append_witness_domain",
    "append_witness_domain_at_seq",
    "append_witness_log_entries",
    "append_witness_checkpoint_exact",
    "append_witness_checkpoint_tail",
    "append_receipt", "append_receipt_at_seq",
    "append_receipt_domain",
    "append_receipt_writes", "append_receipt_chain",
    "append_receipt_writes_anchored",
    "append_receipt_head_hash",
    "append_receipt_anchored_lag",
    "append_receipt_migration_window",
    "receipt_rollback_window",
    "legacy_prefix_bound_entries", "legacy_loc",
    "pre7_rotation_due", "identical_copy_window",
    "post_final_window",
    "coordinated_snapshot_replay",
    "pruned_bloom_fp_estimate",
    "status_generation_auth",
    "status_generation_window")


_GEN_DOMAIN = b"gs-status-generation-v1\0"
_GEN_WINDOW_KEYED = (
    "hmac_key_holder_authenticity_"
    "unkeyed_recompute_forgery_named")
_GEN_WINDOW_UNKEYED = (
    "field_binding_consistency_"
    "recompute_forgery_named_not_authenticity")
_GEN_AUTH_UNKEYED = (
    "unkeyed_consistency_named_not_authenticity")


def _status_generation_value(status, gen_key=None):
    """Generation over the exact key set: HMAC
    under the derived journal key when keyed
    (key-holder authenticity; sha recompute
    forgery refuses), else unkeyed consistency
    digest (recompute forgery named)."""
    canon = json.dumps(
        {k: status[k]
         for k in _STATUS_GENERATION_KEYS},
        sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")
    if gen_key:
        return hmac.new(gen_key, _GEN_DOMAIN + canon,
                        hashlib.sha256).hexdigest()
    return _sha(canon)


def _status_generation_ok(status, key=None,
                          _key_snap=False):
    """True iff status_generation verifies over
    the exact generation key set. Keyed status
    (auth=hmac-sha256) verifies only under the
    journal key (explicit or env): sha recompute
    forgery refuses. Unkeyed status verifies by
    sha consistency only when the checker holds
    no key; with a key present unkeyed is a
    downgrade and refuses. Junk key env refuses
    fail-closed."""
    if type(status) is not dict:
        return False
    gen = status.get("status_generation")
    if type(gen) is not str or \
            not _SHA_RE.fullmatch(gen):
        return False
    if set(status) != (
            set(_STATUS_GENERATION_KEYS)
            | {"status_generation"}):
        # Extra injected fields or missing fields
        # never verify: generation binds the exact
        # status shape, alarms included.
        return False
    _alarms = status.get("alarms")
    if type(_alarms) is not list or \
            len(_alarms) > 64 or any(
                type(a) is not str or len(a) > 512
                for a in _alarms):
        return False
    _auth = status.get("status_generation_auth")
    _window = status.get("status_generation_window")
    if type(_auth) is not str or \
            type(_window) is not str or \
            (_auth, _window) not in (
            ("hmac-sha256", _GEN_WINDOW_KEYED),
            (_GEN_AUTH_UNKEYED, _GEN_WINDOW_UNKEYED)):
        # Junk-key pair (and every mismatch) never
        # verifies, under any checker.
        return False
    if type(status.get("seen_txids")) is not list \
            or type(status.get(
                "seen_name_hashes")) is not list \
            or type(status.get(
                "pruned_segments")) is not list:
        return False
    try:
        # Snapshot-none is a checker holding no
        # key, never a live env re-read.
        _checker = (_journal_key(key)[0]
                    if key is not None
                    else None) if _key_snap else \
            _journal_key(key)[0]
    except Exception:
        return False
    if _auth == "hmac-sha256" and not _checker:
        return False
    if _auth != "hmac-sha256" and _checker:
        # Downgrade: keyed checker never accepts
        # unkeyed consistency as generation proof.
        return False
    try:
        calc = _status_generation_value(
            status, _checker)
    except (TypeError, ValueError,
            RecursionError):
        # Deeply nested junk refuses, never crashes
        # the checker (fail-closed).
        return False
    return hmac.compare_digest(calc, gen)


_ALLOW_UNKEYED_REQUIRE_ENV = (
    "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_GATES")


def _allow_unkeyed_require(_env=None,
                           _env_snap=False):
    """(allowed, junk_refusal|None): explicit operator
    opt-in for unkeyed consistency to earn require
    gates. Default refuses: sha recompute forgery is
    indistinguishable from genuine unkeyed status, so
    require gates earn on HMAC generation only."""
    env = _env if _env_snap else os.environ.get(
        _ALLOW_UNKEYED_REQUIRE_ENV)
    if env is None or env == "0":
        return False, None
    if env == "1":
        return True, None
    return False, (
        "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_REQUIRE_"
        "GATES junk (0/1 only); refusing fail-closed")


def anchor_record_seq_check(pre, post, status,
                            keyed=False,
                            authenticated=False,
                            require_current=None,
                            max_seq_lag=None,
                            require_external_anchor=None,
                            require_ancestor_bound=None,
                            _stale_source=None,
                            key=None):
    """Seq/head replay check for a sealed pre/post pair
    against current anchor_status. Returns (alarms,
    refusal|None, info). A byte-identical old artifact
    restored over a newer one keeps a valid MAC and a
    clean current anchor, but its publish_seq is far
    behind current seq: named anchor_record_stale_seq
    (superseded-or-replayed, indistinguishable from
    seq alone -- alarm + info, never dressed current;
    refused only under require_current/max_seq_lag
    policy: a legit historical artifact in a busy
    directory is also stale, so the default stays
    alarm; consumers that earn anything from
    freshness require current or downgrade on it).
    Current seq behind the record, head mismatch at
    equal seq, post present without its postbind
    publish in state, incoherent ordering, junk/null
    seq/head, mixed seq generations, and head-chain
    ancestry failure (seen ledger recompute from
    publish_head to current head) refuse. Legacy
    records with no seq alarm anchor_seq_missing
    unkeyed and refuse keyed (downgrade: republish).
    Unkeyed seq is forgeable: status names
    current_unauthenticated, never dressed clean.
    Whole-directory restore (artifact+state+anchors)
    remains indistinguishable and is named residual,
    not closed here."""
    alarms = []
    # Witness30 breaker: single-read knob env
    # snapshot before any status access; late
    # gates consume it, never re-read env (env
    # mutation mid-call cannot desync gate,
    # trust, value and refusal).
    _env_snap = {name: os.environ.get(name)
                 for name in (
                     "GS_PUBLISH_JOURNAL_REQUIRE_"
                     "EXTERNAL_ANCHOR",
                     "GS_PUBLISH_JOURNAL_REQUIRE_"
                     "ANCESTOR_BOUND",
                     _REQUIRE_APPEND_ENV,
                     _REQUIRE_APPEND_DOMAIN_ENV,
                     _REQUIRE_APPEND_RECEIPT_ENV,
                     "GS_PUBLISH_JOURNAL_PLACEMENT_"
                     "SERIAL_UNAVAILABLE_ATTESTED",
                     _ALLOW_UNKEYED_REQUIRE_ENV,
                     "GS_PUBLISH_JOURNAL_REQUIRE_"
                     "CURRENT",
                     "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG")}
    # Witness31 breaker: key material snapshot
    # before any status access too; an evil
    # status key mutating env mid-call must
    # never dress generation as HMAC/opt-in.
    _key_snap = key if key is not None else \
        anchor_key_snapshot()
    # Blocked state type-first once: evil/subclass
    # blocked never truthiness-tested, never
    # crashes; any present blocked (exact str,
    # empty, or junk) voids trust naming.
    _blocked_raw = (status.get("blocked")
                    if type(status) is dict else None)
    _blocked_str = (_blocked_raw
                    if type(_blocked_raw) is str
                    else None)
    # Prior truthiness semantics, type-first:
    # falsy junk blocked voids witness28-30
    # trust naming but never refused and never
    # downgraded info (refusal order preserved);
    # truthy blocked refuses. Exact builtin
    # lengths only; other objects count truthy
    # without calling their __bool__.
    if _blocked_raw is None:
        _blocked_truthy = False
    elif type(_blocked_raw) in (str, bool, int,
                                float):
        _blocked_truthy = bool(_blocked_raw)
    elif isinstance(_blocked_raw, str):
        _blocked_truthy = str.__len__(
            _blocked_raw) > 0
    elif isinstance(_blocked_raw, list):
        _blocked_truthy = list.__len__(
            _blocked_raw) > 0
    elif isinstance(_blocked_raw, (tuple, dict,
                                   set)):
        _blocked_truthy = len(_blocked_raw) > 0
    else:
        _blocked_truthy = True
    _gen_ok = _status_generation_ok(
        status, _key_snap, _key_snap=True)
    _gen_keyed = bool(_gen_ok and type(status) is dict
                      and type(status.get(
                          "status_generation_auth")) is str
                      and status.get(
                          "status_generation_auth")
                      == "hmac-sha256")
    _allow_unkeyed, _allow_junk = \
        _allow_unkeyed_require(
            _env_snap[_ALLOW_UNKEYED_REQUIRE_ENV],
            _env_snap=True)
    # Generation earns a require gate only keyed, or
    # unkeyed under explicit named operator opt-in.
    _gen_earns = bool(_gen_ok and (_gen_keyed
                                   or _allow_unkeyed))
    # Clean naming is earned, never caller-asserted:
    # authenticated record + HMAC-keyed generation.
    # Unkeyed consistency (genuine or recompute-
    # forged) and unverified generation both name
    # unauthenticated, opt-in included.
    suffix = ("" if (authenticated is True
                     and _gen_keyed)
              else "_unauthenticated") + (
        "" if _gen_ok else "_generation_unverified")
    _require, _max_lag, _policy, _psource, _pref = \
        _stale_policy(
            require_current, max_seq_lag,
            _env_snap[
                "GS_PUBLISH_JOURNAL_REQUIRE_CURRENT"],
            _env_snap[
                "GS_PUBLISH_JOURNAL_MAX_SEQ_LAG"],
            _env_snap=True)
    def _knob(param, env_name):
        if param is not None:
            return (param is True,
                    type(param) is not bool)
        env = _env_snap[env_name]
        if env is None or env == "0":
            return False, False
        if env == "1":
            return True, False
        return False, True
    def _env_knob(env_name):
        env = _env_snap[env_name]
        if env is None or env == "0":
            return False, False
        if env == "1":
            return True, False
        return False, True
    _ext_armed, _ext_junk = _knob(
        require_external_anchor,
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR")
    _anc_armed, _anc_junk = _knob(
        require_ancestor_bound,
        "GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_BOUND")
    _app_armed, _app_junk = _env_knob(
        _REQUIRE_APPEND_ENV)
    _dom_armed, _dom_junk = _env_knob(
        _REQUIRE_APPEND_DOMAIN_ENV)
    _rec_armed, _rec_junk = _env_knob(
        _REQUIRE_APPEND_RECEIPT_ENV)
    _serial_armed, _serial_junk = _env_knob(
        "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
        "UNAVAILABLE_ATTESTED")
    _gate_junk = (_pref is not None or _ext_junk
                  or _anc_junk or _app_junk
                  or _dom_junk or _rec_junk
                  or _serial_junk
                  or _allow_junk is not None
                  or type(keyed) is not bool
                  or type(authenticated) is not bool)
    _gate_armed = (_require or _max_lag is not None
                   or _ext_armed or _anc_armed
                   or _app_armed or _dom_armed
                   or _rec_armed)
    info = {"anchor_seq_status": "legacy_missing",
            "record_publish_seq": None,
            "current_seq": None, "current_head": None,
            "seq_lag": None,
            "stale_policy": _policy,
            # Witness30: falsy junk source never
            # masks via producer source fallback.
            "stale_policy_source": (
                _stale_source
                if _stale_source is not None
                else _psource),
            "current_anchor_mode": (
                status.get("anchor_mode")
                if type(status) is dict and type(
                    status.get("anchor_mode")) is str
                else None),
            "state_auth": (
                status.get("state_auth")
                if type(status) is dict and type(
                    status.get("state_auth")) is str
                else None),
            "stream_seq_lag": None,
            "lag_basis": "directory_global",
            "restore_scope": (
                status.get("restore_scope")
                if type(status) is dict and type(
                    status.get("restore_scope"))
                is str and status.get(
                    "restore_scope")
                else _restore_scope(
                    status.get("anchor_mode"))
                if type(status) is dict else
                "unknown_unverified"),
            # Bound derived from scope, never trusted
            # from status (forged bound cannot dress
            # weak scope as dir+parent protected).
            "restore_scope_bound":
                _restore_scope_bound(
                    status.get("restore_scope")
                    if type(status) is dict and type(
                        status.get("restore_scope"))
                    is str and status.get(
                        "restore_scope")
                    else _restore_scope(
                        status.get("anchor_mode"))
                    if type(status) is dict
                    else "unknown_unverified"),
            "pruned_bloom_fp_estimate": (
                status.get("pruned_bloom_fp_estimate")
                if type(status) is dict else None),
            # Witness30: resolved knob values on
            # every return (None only when junk),
            # never None-until-late beside trust.
            "require_external_anchor": (
                None if _ext_junk else _ext_armed),
            "require_ancestor_bound": (
                None if _anc_junk else _anc_armed),
            # Witness31: serial-attested knob and
            # late-finalized diagnostics resolved
            # on every return (None/False initial,
            # never absent-as-clean beside trust).
            "placement_serial_unavailable_"
            "attested": (
                None if _serial_junk
                else _serial_armed),
            "anchor_head_ancestry": None,
            "pruned_segment_overlap": None,
            # Witness32: union diagnostics resolved
            # on every return (None unevaluated,
            # never absent-as-clean).
            "pruned_segment_union_undecidable":
                None,
            "pruned_segment_union_overlap": None,
            "restore_scope_disarmed_explicit":
                None,
            "ancestor_placement_attestation": (
            status.get(
                "ancestor_placement_attestation")
            if type(status) is dict and type(status.get("ancestor_placement_attestation")) is str and status.get("ancestor_placement_attestation") in (
                "operator_attested_labels_"
                "not_restore_domain_proof",
                "serial_unavailable_attested_"
                "only_not_restore_domain_proof",
                "none_or_disclosure_only")
            else "none_or_disclosure_only"),
        "restore_ancestor_placement": (
            status.get(
                "restore_ancestor_placement")
            if type(status) is dict and type(status.get("restore_ancestor_placement")) is str and status.get("restore_ancestor_placement") in (
                    "earned_separate_mount_domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope", "unverified")
                else "unverified"),
            "ancestor_placement_at_seq": (
                status.get(
                    "ancestor_placement_at_seq")
                if type(status) is dict and type(
                    status.get(
                        "ancestor_placement_at_seq"))
                is int and not isinstance(
                    status.get(
                        "ancestor_placement_at_seq"),
                    bool) else None),
            "witness_migration_at_seq": (
                status.get("witness_migration_at_seq")
                if type(status) is dict and type(
                    status.get(
                        "witness_migration_at_seq"))
                is int and not isinstance(status.get(
                    "witness_migration_at_seq"), bool)
                else None),
            "repair_chain": (
                status.get("repair_chain")
                if type(status) is dict and type(
                    status.get("repair_chain")) is str
                and status.get("repair_chain") in (
                    "legacy_base_unverified_named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base")
                else None),
            "pre7_pruned_tombstone_keys": (
                status.get(
                    "pre7_pruned_tombstone_keys")
                if type(status) is dict and type(
                    status.get(
                        "pre7_pruned_tombstone_keys"))
                is str and status.get(
                    "pre7_pruned_tombstone_keys") in (
                    "underivable_named",
                    "none_or_searchable")
                else None),
            "append_witness": (
                status.get("append_witness")
                if type(status) is dict and type(status.get("append_witness")) is str and status.get("append_witness") in _APPEND_VALUES
                else None),
            "append_witness_migration_at_seq": (
                status.get(
                    "append_witness_migration_at_seq")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_"
                        "migration_at_seq")) is int
                and not isinstance(status.get(
                    "append_witness_migration_at_seq"),
                    bool) else None),
            "append_witness_domain": (
                status.get("append_witness_domain")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_domain"))
                is str else None),
            "append_witness_checkpoint_entries": (
                status.get(
                    "append_witness_checkpoint_"
                    "entries")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_checkpoint_"
                        "entries")) is int
                and not isinstance(status.get(
                    "append_witness_checkpoint_"
                    "entries"), bool) else None),
            "append_witness_domain_at_seq": (
                status.get(
                    "append_witness_domain_at_seq")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_domain_at_seq"))
                is int and not isinstance(status.get(
                    "append_witness_domain_at_seq"),
                    bool) else None),
            "append_receipt": (
                status.get("append_receipt")
                if type(status) is dict and type(status.get("append_receipt")) is str and status.get("append_receipt")
                in _RECEIPT_VALUES else None),
            "append_receipt_at_seq": (
                status.get("append_receipt_at_seq")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_at_seq"))
                is int and not isinstance(status.get(
                    "append_receipt_at_seq"), bool)
                else None),
            "append_receipt_domain": (
                status.get("append_receipt_domain")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_domain"))
                is str else None),
            "append_receipt_writes": (
                status.get("append_receipt_writes")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_writes"))
                is int and not isinstance(status.get(
                    "append_receipt_writes"), bool)
                else None),
            "append_receipt_chain": (
                status.get("append_receipt_chain")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_chain"))
                is str else None),
            "append_receipt_writes_anchored": (
                status.get(
                    "append_receipt_writes_"
                    "anchored")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_writes_"
                        "anchored")) is int
                and not isinstance(status.get(
                    "append_receipt_writes_"
                    "anchored"), bool)
                else None),
            "append_receipt_head_hash": (
                status.get(
                    "append_receipt_head_hash")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_head_hash"))
                is str else None),
            "append_receipt_anchored_lag": (
                status.get(
                    "append_receipt_anchored_lag")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_anchored_"
                        "lag")) is int
                and not isinstance(status.get(
                    "append_receipt_anchored_lag"),
                    bool) else None),
            "receipt_rollback_window": (
                status.get(
                    "receipt_rollback_window")
                if type(status) is dict and type(status.get("receipt_rollback_window")) is str and status.get("receipt_rollback_window") == (
                    "anchored_writes_head_in_state_"
                    "anchor_coordinated_restore_"
                    "incl_receipt_and_pre_anchor_"
                    "migration_rollback_named_"
                    "not_closed")
                else None),
            "legacy_prefix_bound_entries": (
                status.get(
                    "legacy_prefix_bound_entries")
                if type(status) is dict and type(
                    status.get(
                        "legacy_prefix_bound_"
                        "entries")) is int
                and not isinstance(status.get(
                    "legacy_prefix_bound_entries"),
                    bool) else None),
            "legacy_loc": (
                status.get("legacy_loc")
                if type(status) is dict and type(status.get("legacy_loc")) is str and status.get("legacy_loc") in (
                    "loc_unproven_named_bound_"
                    "prefix_only",
                    "no_legacy_prefix") else None),
            "append_witness_log_entries": (
                status.get(
                    "append_witness_log_entries")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_log_"
                        "entries")) is int
                and not isinstance(status.get(
                    "append_witness_log_entries"),
                    bool) else None),
            "append_witness_checkpoint_exact": (
                status.get(
                    "append_witness_checkpoint_"
                    "exact")
                if type(status) is dict and type(
                    status.get(
                        "append_witness_checkpoint_"
                        "exact")) is bool else None),
            "pre7_rotation_due": (
                status.get("pre7_rotation_due")
                if type(status) is dict and type(
                    status.get(
                        "pre7_rotation_due")) is bool
                else None),
            "append_witness_markers_present": (
                type(status) is dict and all(
                    k in status for k in (
                        "append_witness_migration_"
                        "at_seq",
                        "append_witness_checkpoint_"
                        "entries",
                        "append_witness_domain",
                        "append_witness_domain_"
                        "at_seq",
                        "append_receipt",
                        "append_receipt_at_seq",
                        "append_receipt_domain",
                        "append_receipt_writes",
                        "append_receipt_chain",
                        "append_receipt_writes_"
                        "anchored",
                        "append_receipt_head_hash",
                        "receipt_rollback_window",
                        "append_receipt_anchored_lag",
                        "legacy_prefix_bound_entries",
                        "legacy_loc",
                        "append_witness_log_entries",
                        "append_witness_checkpoint_"
                        "exact",
                        "pre7_rotation_due",
                        "pre7_pruned_tombstone_"
                        "keys"))),
            "append_receipt_migration_window": (
                status.get(
                    "append_receipt_migration_"
                    "window")
                if type(status) is dict and type(
                    status.get(
                        "append_receipt_migration_"
                        "window")) is str
                and status.get(
                    "append_receipt_migration_"
                    "window") in (
                    "pre_anchor_migration_receipt_"
                    "rollback_named_until_first_"
                    "anchored_publish_not_closed",
                    "anchored_or_unconfigured_"
                    "no_migration_window")
                else None),
            "status_generation_verified": _gen_ok,
            "status_generation_keyed": _gen_keyed,
            "allow_unkeyed_require_gates": (
                _allow_unkeyed
                if _allow_junk is None else None),
            "status_generation_auth": (
                status.get("status_generation_auth")
                if type(status) is dict and type(
                    status.get(
                        "status_generation_auth")) is str
                and type(status.get(
                        "status_generation_window"))
                is str and (
                    status.get(
                        "status_generation_auth"),
                    status.get(
                        "status_generation_window")) in (
                    ("hmac-sha256",
                     "hmac_key_holder_authenticity_"
                     "unkeyed_recompute_forgery_named"),
                    ("unkeyed_consistency_named_"
                     "not_authenticity",
                     "field_binding_consistency_"
                     "recompute_forgery_named_not_"
                     "authenticity"),
                    ("junk_key_refused_generation_"
                     "never_verifies",
                     "junk_key_blocked_generation_"
                     "named_never_verifies"))
                else None),
            "status_generation_gate": (
                "junk_require_knob_refuses_"
                "generation_not_earned"
                if _gate_junk else
                "armed_stale_or_require_gate_"
                "refuses_unverified_or_unkeyed_"
                "without_named_opt_in"
                if _gate_armed
                else "alarm_only_named_not_gated_"
                "verified_exposed"),
            "status_generation_window": (
                status.get(
                    "status_generation_window")
                if type(status) is dict and type(
                    status.get(
                        "status_generation_auth")) is str
                and type(status.get(
                        "status_generation_window"))
                is str and (
                    status.get(
                        "status_generation_auth"),
                    status.get(
                        "status_generation_window")) in (
                    ("hmac-sha256",
                     "hmac_key_holder_authenticity_"
                     "unkeyed_recompute_forgery_named"),
                    ("unkeyed_consistency_named_"
                     "not_authenticity",
                     "field_binding_consistency_"
                     "recompute_forgery_named_not_"
                     "authenticity"),
                    ("junk_key_refused_generation_"
                     "never_verifies",
                     "junk_key_blocked_generation_"
                     "named_never_verifies"))
                else None),
            "identical_copy_window": (
                "same_inode_same_tick_identical_"
                "content_named_not_closed"),
            "post_final_window": (
                "swap_after_final_recheck_named_"
                "caller_window_not_closed"),
            "coordinated_snapshot_replay": (
                status.get(
                    "coordinated_snapshot_replay")
                if type(status) is dict and type(status.get("coordinated_snapshot_replay")) is str and status.get("coordinated_snapshot_replay") in (
                    "named_not_closed_external_"
                    "append_only_witness_owed",
                    "append_witness_configured_"
                    "current_keyed_snapshot_"
                    "replay_refused",
                    "append_witness_configured_"
                    "unauthenticated_named_not_proof")
                else None),
            "require_append_witness": (
                None if (_app_junk or _dom_junk
                         or _rec_junk)
                else bool(_app_armed or _dom_armed
                          or _rec_armed)),
            "require_append_domain": (
                None if _dom_junk else _dom_armed),
            "require_append_receipt": (
                None if _rec_junk else _rec_armed),
            "current_alarms": (
                list(status["alarms"])
                if type(status) is dict
                and type(status.get("alarms")) is list
                and len(status["alarms"]) <= 64
                and all(type(a) is str
                        and len(a) <= 512
                        for a in status["alarms"])
                else ["status_alarms_junk_"
                      "unverified_named"]
                if type(status) is dict else [])}
    info["status_info_trust"] = (
        "hmac_keyed_generation_authenticated"
        if (_gen_keyed
            and authenticated is True) else
        "hmac_keyed_generation_record_"
        "unauthenticated_named"
        if _gen_keyed else
        "unkeyed_consistency_operator_opt_in_"
        "named_not_authenticity"
        if (_gen_ok and _allow_unkeyed) else
        "unkeyed_consistency_named_"
        "not_authenticity" if _gen_ok else
        "generation_unverified_named_"
        "not_authenticity")
    info["current_alarms_trust"] = (
        "hmac_keyed_generation"
        if _gen_keyed else
        "unkeyed_consistency_operator_opt_in_"
        "named_not_authenticity"
        if (_gen_ok and _allow_unkeyed) else
        "unkeyed_consistency_named_"
        "not_authenticity" if _gen_ok else
        "generation_unverified_named_"
        "not_authenticity")
    # Witness23: lag/current-seq numerics are
    # status-asserted; name their trust on every
    # return (early refusals included) so a clean
    # seq_lag=0 never reads earned without keyed
    # generation (or named opt-in). Gates read raw
    # lag values below; naming never earns.
    # Breaker: junk knobs / blocked status void
    # earning like the rest of info (keyed/opt-in
    # trust never survives them), and seq_lag
    # carries the record-authentication dimension
    # (publish_seq/name hashes are record-side).
    _lag_trust = info["current_alarms_trust"]
    if _gate_junk or _blocked_truthy:
        _lag_trust = (
            "not_earned_junk_knob_or_blocked_"
            "named_not_authenticity")
    info["current_seq_trust"] = _lag_trust
    if authenticated is not True and _lag_trust == \
            "hmac_keyed_generation":
        _lag_trust = (
            "hmac_keyed_generation_record_"
            "unauthenticated_named")
    elif authenticated is not True and \
            "operator_opt_in" in _lag_trust:
        _lag_trust += "_record_unauthenticated_named"
    info["seq_lag_trust"] = _lag_trust
    info["stream_seq_lag_trust"] = _lag_trust
    # Witness24: current_head is a status-asserted
    # hash and anchor_seq_status/record_publish_seq
    # read clean beside it; name their trust on
    # every return. Head is status-only (like
    # current_seq); anchor status spans status +
    # record (like seq_lag); record seq carries
    # the record-authentication dimension only.
    # Junk knobs / blocked void all three.
    info["current_head_trust"] = \
        info["current_seq_trust"]
    info["anchor_seq_status_trust"] = _lag_trust
    if _gate_junk or _blocked_truthy:
        info["record_publish_seq_trust"] = (
            "not_earned_junk_knob_or_blocked_"
            "named_not_authenticity")
    elif not (type(post) is dict
              and type(post.get("publish_seq"))
              is int
              and post.get("publish_seq") > 0):
        # Breaker: caller-asserted record trust
        # never dresses a missing/junk record seq.
        info["record_publish_seq_trust"] = (
            "record_seq_missing_or_junk_named_"
            "not_authenticity")
    elif authenticated is True and keyed is True:
        info["record_publish_seq_trust"] = (
            "record_authenticated_keyed_named")
    elif authenticated is True:
        info["record_publish_seq_trust"] = (
            "record_authenticated_unkeyed_named_"
            "not_status_authenticity")
    else:
        info["record_publish_seq_trust"] = (
            "record_unauthenticated_named_"
            "not_authenticity")
    # Witness25: witness/receipt numerics read
    # clean beside the lag/head trust names
    # (anchored_lag=0, head hash, entry counts);
    # name their trust on every return. Status-
    # only dimension (like current_seq); missing
    # or junk values are named, never dressed by
    # keyed/opt-in trust; junk/blocked already
    # void via current_seq_trust. Display only:
    # witness21 nulling and gates unchanged.
    for _tk, _vk, _kind in (
            ("append_receipt_anchored_lag_trust",
             "append_receipt_anchored_lag", "int"),
            ("append_receipt_head_hash_trust",
             "append_receipt_head_hash", "str"),
            ("append_receipt_writes_anchored_trust",
             "append_receipt_writes_anchored",
             "int"),
            ("append_witness_checkpoint_entries_"
             "trust",
             "append_witness_checkpoint_entries",
             "int"),
            ("append_witness_log_entries_trust",
             "append_witness_log_entries", "int"),
            ("legacy_prefix_bound_entries_trust",
             "legacy_prefix_bound_entries", "int")):
        _v = info.get(_vk)
        _ok = (type(_v) is int and _v >= 0
               if _kind == "int" else
               type(_v) is str
               and _SHA_RE.fullmatch(_v))
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked"):
            info[_tk] = info["current_seq_trust"]
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    # Witness26: at_seq stamps, receipt writes/
    # chain and bloom estimate read clean beside
    # the witness25 trust names (a stamp reads
    # post-migration earned, chain a hash, bloom
    # 0.0 no false positives); name their trust
    # on every return. Status-only dimension;
    # missing/junk named, never dressed by
    # keyed/opt-in trust; junk/blocked void all.
    # Junk bloom also reads unknown here, not
    # only on late returns. Display only:
    # witness21 nulling and gates unchanged.
    for _tk, _vk, _kind in (
            ("ancestor_placement_at_seq_trust",
             "ancestor_placement_at_seq", "int"),
            ("witness_migration_at_seq_trust",
             "witness_migration_at_seq", "int"),
            ("append_witness_migration_at_seq_"
             "trust",
             "append_witness_migration_at_seq",
             "int"),
            ("append_witness_domain_at_seq_trust",
             "append_witness_domain_at_seq", "int"),
            ("append_receipt_at_seq_trust",
             "append_receipt_at_seq", "int"),
            ("append_receipt_writes_trust",
             "append_receipt_writes", "int"),
            ("append_receipt_chain_trust",
             "append_receipt_chain", "str"),
            ("pruned_bloom_fp_estimate_trust",
             "pruned_bloom_fp_estimate", "float")):
        _v = info.get(_vk)
        _ok = (type(_v) is int and _v >= 0
               if _kind == "int" else
               type(_v) is str
               and _SHA_RE.fullmatch(_v)
               if _kind == "str" else
               type(_v) is float
               and 0.0 <= _v <= 1.0)
        if _kind == "float" and not _ok:
            info[_vk] = None
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked"):
            info[_tk] = info["current_seq_trust"]
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    # Witness27: bool/enum diagnostics read clean
    # beside the witness25/26 trust names
    # (checkpoint_exact, rotation not due, markers
    # present, no legacy prefix, no migration
    # window, tombstones searchable, genesis
    # repair, replay refused); name their trust on
    # every return. Status-only dimension (like
    # current_seq); missing/junk values are named,
    # never dressed by keyed/opt-in trust;
    # junk/blocked void all eight. Warning values
    # (exact=False, rotation due, loc unproven,
    # migration named, underivable, legacy base,
    # replay named) are present values carrying
    # the trust dimension, not missing. Markers
    # False means marker keys absent: named
    # missing, never dressed. Enum subclass
    # values read unknown (exact str only).
    # Display only except junk subclass enum
    # values fail closed in require gates that
    # read info; witness20/21 nulling and refusal
    # order otherwise unchanged.
    for _tk, _vk, _valid in (
            ("append_witness_checkpoint_exact_trust",
             "append_witness_checkpoint_exact",
             (True, False)),
            ("pre7_rotation_due_trust",
             "pre7_rotation_due", (True, False)),
            ("append_witness_markers_present_trust",
             "append_witness_markers_present",
             (True,)),
            ("legacy_loc_trust", "legacy_loc", (
                "loc_unproven_named_bound_"
                "prefix_only", "no_legacy_prefix")),
            ("append_receipt_migration_window_"
             "trust",
             "append_receipt_migration_window", (
                "pre_anchor_migration_receipt_"
                "rollback_named_until_first_"
                "anchored_publish_not_closed",
                "anchored_or_unconfigured_"
                "no_migration_window")),
            ("pre7_pruned_tombstone_keys_trust",
             "pre7_pruned_tombstone_keys", (
                "underivable_named",
                "none_or_searchable")),
            ("repair_chain_trust", "repair_chain", (
                "legacy_base_unverified_named",
                "recomputed_current_epoch",
                "genesis_or_epoch_base")),
            ("coordinated_snapshot_replay_trust",
             "coordinated_snapshot_replay", (
                "named_not_closed_external_"
                "append_only_witness_owed",
                "append_witness_configured_"
                "current_keyed_snapshot_"
                "replay_refused",
                "append_witness_configured_"
                "unauthenticated_named_not_proof"))):
        _v = info.get(_vk)
        _ok = (type(_v) is bool and _v in _valid
               if _valid[0] is True or
               _valid[0] is False else
               type(_v) is str and _v in _valid)
        if isinstance(_v, str) and type(_v) is not str:
            info[_vk] = None
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked"):
            info[_tk] = info["current_seq_trust"]
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    # Witness28: scope/domain diagnostics read
    # clean beside the witness25-27 trust names
    # (external scope, dir+parent bound, earned
    # placement/domain, configured-current
    # witness/receipt); name their trust on every
    # return. Status-only dimension (like
    # current_seq); missing/junk values are named,
    # never dressed by keyed/opt-in trust;
    # junk/blocked void all eight. Placement/
    # attestation info defaults (unverified/none)
    # never mask raw junk/missing. Arbitrary
    # clean variants and earned-domain variants
    # are junk; disclosure domains are warning
    # values carrying the dimension. Enum/domain
    # str-subclass values read unknown (exact str
    # only), fail-closed in gates reading info.
    # Display only apart from subclass/junk-scope
    # fail-closed; witness20/21 nulling, gates
    # and refusal order otherwise unchanged.
    def _domain_ok(_v):
        # Exact producer disclosure set (geometry
        # names + fstype interpolation only);
        # arbitrary disclosure_clean variants junk.
        if type(_v) is not str:
            return False
        if _v in ("earned_separate_mount_domain_"
                  "attested_not_restore_domain_proof",
                  "unconfigured_named_owed",
                  "unconfigured_after_seen_named",
                  "disclosure_geometry_unreadable_"
                  "named",
                  "disclosure_junk_path_named",
                  "disclosure_junk_path_named_"
                  "not_proof",
                  "disclosure_same_domain_as_log_"
                  "named_not_proof"):
            return True
        if re.fullmatch(
                r"disclosure_(volatile_or_remote_"
                r"fstype|fstype_not_persistent_"
                r"local_allowlist)_[A-Za-z0-9_.\-]+"
                r"_named_not_proof", _v):
            return True
        return _v in tuple(
            "disclosure_" + _n + "_named_not_proof"
            for _n in (
                "same_tree", "unreadable",
                "mountinfo_unreadable_named",
                "zfs_vdev_unverified_named_"
                "disclosure",
                "same_disk_serial_partial_"
                "coverage_named_disclosure",
                "serial_unavailable_attested_env_"
                "junk_named_disclosure",
                "not_root_separated", "same_device",
                "same_mount_source_bind_or_"
                "remount", "same_mount_id",
                "mountinfo_st_dev_mismatch",
                "bind_mount_root_offset",
                "btrfs_member_devices_unverified_"
                "named_disclosure",
                "block_parent_unverified_named_"
                "disclosure",
                "same_parent_block_device_"
                "partitions_or_slaves",
                "statfs_magic_mountinfo_fstype_"
                "mismatch_named",
                "domain_attestation_missing_or_"
                "same_named_not_proof",
                "same_disk_serial_named_"
                "disclosure",
                "serial_partial_exposure_named_"
                "disclosure",
                "attestation_label_not_serial_"
                "bound_named_not_proof",
                "attestation_label_contains_peer_"
                "serial_named_not_proof",
                "serial_unavailable_both_sides_"
                "named_disclosure"))
    _scope_values = (
            "unknown_unverified",
            "unverified_genesis_or_migration",
            "configured_sibling_parent_restore_"
            "unprotected",
            "configured_external_weak_unprotected",
            "operator_configured_external_"
            "post_migration",
            "operator_configured_external",
            "witness_weak_unprotected",
            "witness_external_post_migration",
            "witness_external",
            "witness_unconfigured_unprotected",
            "default_sibling_parent_restore_"
            "unprotected",
            "in_dir_only_restore_unprotected",
            "external_unavailable_unprotected")
    # Raw junk/subclass scope never masks via
    # anchor_mode derivation; absent scope derives
    # only to a known non-unknown value.
    _scope_ok = type(info.get("restore_scope")) \
        is str and info["restore_scope"] in \
        _scope_values and (
            type(status) is dict
            and "restore_scope" in status
            and type(status["restore_scope"]) is str
            and status["restore_scope"]
            in _scope_values
            or type(status) is dict
            and "restore_scope" not in status
            and info["restore_scope"]
            != "unknown_unverified")
    for _tk, _vk, _ok in (
            ("restore_scope_trust", "restore_scope",
             _scope_ok),
            ("restore_scope_bound_trust",
             "restore_scope_bound",
             _scope_ok and type(info.get(
                 "restore_scope_bound")) is str
             and info["restore_scope_bound"] in (
                 "dir_and_parent_only_ancestor_"
                 "restore_unprotected",
                 "dir_and_parent_only_post_"
                 "migration_ancestor_restore_"
                 "unprotected",
                 "unverified_no_restore_bound",
                 "none_parent_restore_"
                 "unprotected")),
            ("restore_ancestor_placement_trust",
             "restore_ancestor_placement",
             type(status) is dict and type(status.get(
                 "restore_ancestor_placement")) is str
             and status[
                 "restore_ancestor_placement"] in (
                     "earned_separate_mount_domain",
                     "disclosure_only_same_tree",
                     "none_weak_scope", "unverified")),
            ("ancestor_placement_attestation_trust",
             "ancestor_placement_attestation",
             type(status) is dict and type(status.get(
                 "ancestor_placement_attestation"))
             is str and status[
                 "ancestor_placement_attestation"]
             in ("operator_attested_labels_"
                 "not_restore_domain_proof",
                 "serial_unavailable_attested_"
                 "only_not_restore_domain_proof",
                 "none_or_disclosure_only")),
            ("append_witness_trust", "append_witness",
             type(info.get("append_witness")) is str
             and info["append_witness"]
             in _APPEND_VALUES),
            ("append_witness_domain_trust",
             "append_witness_domain",
             _domain_ok(info.get(
                 "append_witness_domain"))),
            ("append_receipt_trust", "append_receipt",
             type(info.get("append_receipt")) is str
             and info["append_receipt"]
             in _RECEIPT_VALUES),
            ("append_receipt_domain_trust",
             "append_receipt_domain",
             _domain_ok(info.get(
                 "append_receipt_domain")))):
        _v = info.get(_vk)
        if isinstance(_v, str) and type(_v) is not str:
            info[_vk] = None
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked") \
                or _blocked_raw is not None:
            info[_tk] = (
                "not_earned_junk_knob_or_blocked_"
                "named_not_authenticity")
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    if not _scope_ok:
        # Junk scope never derives a clean bound
        # in info; bound reads unprotected. The
        # junk value stays diagnostic in info
        # (witness20 suffix naming when generation
        # does not earn); gates read it as unknown
        # via _raw_gate below, fail-closed.
        info["restore_scope_bound"] = (
            "none_parent_restore_unprotected")
        if type(status) is dict and \
                "restore_scope" in status and type(
                    status["restore_scope"]) is not str:
            info["restore_scope"] = \
                "unknown_unverified"
    # Witness29: mode/auth/basis/window
    # diagnostics read clean beside the
    # witness25-28 trust names (anchored mode,
    # hmac state auth, stream lag basis, receipt
    # rollback window, generation auth/window,
    # identical/post-final windows); name their
    # trust on every return. Status-only
    # dimension (like current_seq); missing/junk
    # values are named, never dressed by
    # keyed/opt-in trust; junk/blocked (incl.
    # falsy junk blocked) void all eight.
    # Anchor mode is a producer segment string:
    # exact producer segment grammar only,
    # arbitrary clean segments are junk. Empty
    # blocked is falsy junk and voids too.
    # State auth is the exact producer set (with
    # transplant suffix); generation auth/window
    # exact producer values. Lag basis trust is
    # the dimension only: the basis value itself
    # is finalized later (stream/legacy) under
    # witness22 naming. Display only;
    # witness20/21/22 nulling/suffixing, gates
    # and refusal order unchanged.
    def _mode_ok(_v):
        # Exact producer segment grammar: where
        # segments, source suffix, witness source,
        # fixed warning segments, migrated-at-seq
        # and load-state suffix segments only.
        # Arbitrary clean segments are junk.
        if type(_v) is not str or not _v or \
                len(_v) > 2048:
            return False
        _where = (
            r"(?:in_dir|in_dir_missing|external|"
            r"external_missing|external_default_"
            r"sibling_present|witness|witness_"
            r"missing|witness_genesis_unknown|"
            r"witness_unconfigured_after_seen)")
        _auth = (
            r"\[(?:hmac-sha256|authenticated_"
            r"unverified_override|unauthenticated_"
            r"downgrade_override|unauthenticated_"
            r"no_key|None)\]")
        _ovr = r"_override_(?:explicit|env_persistent)"
        _shared = (
            r"(?:_(?:sticky_shared_parent|shared_"
            r"parent|group_writable_parent|shared_"
            r"ancestor|anchor_writable_by_others))*")
        _seg = (
            r"(?:anchor_genesis_unverified|"
            + _where + r"_anchored" + _auth + r"|"
            + _where + r"_heal_forward_ancestry_"
            r"verified" + _auth + r"|"
            + _where + r"_heal_forward_fork_"
            r"unverified" + _ovr + _auth + r"|"
            + _where + _ovr + r"|"
            + _where + r"_(?:state_missing|dir_"
            r"mismatch|rollback|fork)" + _ovr + r"|"
            + _where + r"_binding_mismatch_override|"
            + _where + r"_genesis_unverified|"
            r"witness_unconfigured_after_seen|"
            r"witness_genesis_unverified|"
            r"witness_migration_unverified|"
            r"external_default_sibling_migration_"
            r"unverified|external_configured_"
            r"migration_unverified|external_missing_"
            r"moved_dir_override|external_configured_"
            r"(?:explicit|env)" + _shared + r"|"
            r"external_default_sibling" + _shared + r"|"
            r"external_optout_in_dir_only|external_"
            r"default_unavailable_(?:root|missing_"
            r"parent|aliased_parent|shared_parent|"
            r"unwritable_parent)_in_dir_only|"
            r"witness_configured_(?:env|xdg)"
            + _shared + r"(?:_witness_home_shared)?|"
            r"witness_home_repair_migration_"
            r"unverified|witness_home_repair_"
            r"available_publish_owed|witness_"
            r"relocated_migration_unverified|"
            r"legacy_schema_migration_unverified|"
            r"witness_migrated_at_seq_[0-9]+|"
            r"default_sibling_parent_restore_"
            r"unprotected|configured_sibling_parent_"
            r"restore_unprotected|repair_legacy_"
            r"base_unverified_named|pre7_pruned_"
            r"keys_underivable_named|segment_"
            r"replay_proof_missing|allow_rollback_"
            r"env_(?:armed|vetoed)|repair_epoch_"
            r"adopted_override_migration_"
            r"unverified|repair_epoch_unverified_"
            r"adopted|repair_epoch_anchor_behind_"
            r"unverified_named|pre_rotation_"
            r"predecessor_verified|repair_chain_"
            r"incomparable_override_migration_"
            r"unverified|repair_epoch_anchor_pre_"
            r"rotation_override_migration_"
            r"unverified|append_witness_migration_"
            r"unverified|append_witness_"
            r"unconfigured_after_seen|append_"
            r"witness_behind_heal_owed|append_"
            r"witness_unauthenticated|append_"
            r"witness_shared_writable_named)")
        return re.fullmatch(
            _seg + r"(?:\+" + _seg + r")*", _v) \
            is not None
    _state_auth_values = tuple(
        _b + _s for _b in (
            "hmac-sha256",
            "hmac-sha256+legacy_fields_"
            "unauthenticated",
            "authenticated_unverified_override",
            "unauthenticated_downgrade_override",
            "unauthenticated_no_key")
        for _s in ("", "+state-transplant-override"))
    for _tk, _vk, _ok in (
            ("current_anchor_mode_trust",
             "current_anchor_mode",
             _mode_ok(info.get("current_anchor_mode"))),
            ("state_auth_trust", "state_auth",
             type(info.get("state_auth")) is str
             and info["state_auth"]
             in _state_auth_values),
            ("lag_basis_trust", "lag_basis",
             type(info.get("lag_basis")) is str
             and info["lag_basis"] in (
                 "directory_global", "stream_names",
                 "stream_names_pruned_segment",
                 "directory_global_legacy_names")),
            ("receipt_rollback_window_trust",
             "receipt_rollback_window",
             type(info.get(
                 "receipt_rollback_window")) is str
             and info["receipt_rollback_window"] == (
                 "anchored_writes_head_in_state_"
                 "anchor_coordinated_restore_"
                 "incl_receipt_and_pre_anchor_"
                 "migration_rollback_named_"
                 "not_closed")),
            ("status_generation_auth_trust",
             "status_generation_auth",
             type(info.get(
                 "status_generation_auth")) is str
             and info["status_generation_auth"] in (
                 "hmac-sha256",
                 "unkeyed_consistency_named_"
                 "not_authenticity",
                 "junk_key_refused_generation_"
                 "never_verifies")),
            ("status_generation_window_trust",
             "status_generation_window",
             type(info.get(
                 "status_generation_window")) is str
             and info["status_generation_window"] in (
                 "hmac_key_holder_authenticity_"
                 "unkeyed_recompute_forgery_named",
                 "field_binding_consistency_"
                 "recompute_forgery_named_not_"
                 "authenticity",
                 "junk_key_blocked_generation_"
                 "named_never_verifies")),
            ("identical_copy_window_trust",
             "identical_copy_window",
             info.get("identical_copy_window") == (
                 "same_inode_same_tick_identical_"
                 "content_named_not_closed")),
            ("post_final_window_trust",
             "post_final_window",
             info.get("post_final_window") == (
                 "swap_after_final_recheck_named_"
                 "caller_window_not_closed"))):
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked") \
                or _blocked_raw is not None:
            info[_tk] = (
                "not_earned_junk_knob_or_blocked_"
                "named_not_authenticity")
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    # Witness30: policy/generation/knob
    # diagnostics read clean beside the
    # witness25-29 trust names (require_current
    # policy, explicit source, generation
    # verified/keyed, armed gate, allow-unkeyed
    # opt-in, require external/ancestor knobs);
    # name their trust on every return.
    # Operator/config fields are caller/env
    # assertions, never status authenticity:
    # valid values name operator-config, keyed
    # generation and opt-in never dress them.
    # Generation verified/keyed/gate carry the
    # status-only dimension (like current_seq).
    # Missing/junk values (incl. arbitrary or
    # subclass stale source, junk policy lag,
    # junk allow/require knobs) are named;
    # junk/blocked (incl. falsy junk blocked)
    # void all eight. Per-field trust only:
    # cross-field coherence not claimed.
    # Display only; gates/refusal order
    # unchanged.
    def _policy_ok(_v):
        if type(_v) is not str:
            return False
        if _v in ("alarm", "require_current"):
            return True
        return bool(re.fullmatch(
            r"max_seq_lag_(?:0|[1-9][0-9]{0,6})",
            _v)) and int(_v[12:]) <= 1000000
    for _tk, _vk, _ok, _dim in (
            ("stale_policy_trust", "stale_policy",
             _policy_ok(info.get("stale_policy"))
             and _pref is None, "config"),
            ("stale_policy_source_trust",
             "stale_policy_source",
             type(info.get("stale_policy_source"))
             is str and _pref is None and (
                 info["stale_policy_source"] in (
                     "default_alarm", "env_off",
                     "explicit_veto_env")
                 if info.get("stale_policy") == "alarm"
                 else info["stale_policy_source"] in (
                     "env_persistent", "explicit")
                 if info.get("stale_policy")
                 == "require_current"
                 else info["stale_policy_source"] in (
                     "env_persistent", "explicit",
                     "explicit_veto_env")
                 if _policy_ok(
                     info.get("stale_policy"))
                 else False), "config"),
            ("status_generation_verified_trust",
             "status_generation_verified",
             type(info.get(
                 "status_generation_verified"))
             is bool, "status"),
            ("status_generation_keyed_trust",
             "status_generation_keyed",
             type(info.get(
                 "status_generation_keyed"))
             is bool, "status"),
            ("status_generation_gate_trust",
             "status_generation_gate",
             type(info.get("status_generation_gate"))
             is str and info[
                 "status_generation_gate"] in (
                 "junk_require_knob_refuses_"
                 "generation_not_earned",
                 "armed_stale_or_require_gate_"
                 "refuses_unverified_or_unkeyed_"
                 "without_named_opt_in",
                 "alarm_only_named_not_gated_"
                 "verified_exposed"), "status"),
            ("allow_unkeyed_require_gates_trust",
             "allow_unkeyed_require_gates",
             type(info.get(
                 "allow_unkeyed_require_gates"))
             is bool, "config"),
            ("require_external_anchor_trust",
             "require_external_anchor",
             type(info.get("require_external_anchor"))
             is bool, "config"),
            ("require_ancestor_bound_trust",
             "require_ancestor_bound",
             type(info.get("require_ancestor_bound"))
             is bool, "config")):
        if info["current_seq_trust"].startswith(
                "not_earned_junk_knob_or_blocked") \
                or _blocked_raw is not None:
            info[_tk] = (
                "not_earned_junk_knob_or_blocked_"
                "named_not_authenticity")
        elif not _ok:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        elif _dim == "config":
            info[_tk] = (
                "operator_config_named_not_status_"
                "authenticity")
        else:
            info[_tk] = info["current_seq_trust"]
    # Gates read raw status-derived values (refusal
    # specificity/order preserved); downgrade below
    # is info-display only and never earns: every
    # require gate still refuses on generation.
    _raw_gate = {k: info.get(k) for k in (
        "restore_ancestor_placement",
        "ancestor_placement_attestation",
        "append_witness", "append_receipt",
        "restore_scope", "repair_chain",
        "state_auth", "append_witness_domain",
        "append_receipt_domain",
        "ancestor_placement_at_seq",
        "witness_migration_at_seq",
        "append_witness_migration_at_seq",
        "append_witness_domain_at_seq",
        "append_receipt_at_seq",
        "receipt_rollback_window")}
    if not _scope_ok:
        _raw_gate["restore_scope"] = None
    if type(status) is dict and isinstance(
            status.get("append_witness"), str) and \
            str.__eq__(status["append_witness"],
                       "configured_blocked"):
        # Subclass/evil blocked content refuses
        # unconditionally, exact-str or not.
        _raw_gate["append_witness"] = \
            "configured_blocked"
    # Witness31 breaker: any present blocked
    # (falsy junk included) downgrades display;
    # clean late values never land beside void
    # trust. Gates read raw values, unchanged.
    _info_earns = bool(
        _gen_earns and not _gate_junk
        and _blocked_raw is None)
    if not _info_earns:
        # Earning-looking info values are status-
        # asserted; without keyed generation (or
        # named opt-in) a recompute forger could
        # dress them, so they downgrade in info.
        # Raw restore_scope stays diagnostic under
        # status_info_trust naming.
        info["restore_scope_bound"] = (
            "none_parent_restore_unprotected_"
            "ancestor_restore_unprotected_"
            "status_not_keyed_generation")
        info["restore_ancestor_placement"] = (
            "unverified")
        info["ancestor_placement_attestation"] = (
            "none_or_disclosure_only")
        for _k in ("append_witness",
                   "append_receipt"):
            if isinstance(info.get(_k), str) and \
                    info[_k].startswith(
                        "configured_current"):
                info[_k] = (
                    "configured_current_"
                    "unauthenticated_named"
                    + (info[_k][len(
                        "configured_current"):]
                       if info[_k] not in (
                           "configured_current_keyed",
                           "configured_current_"
                           "unauthenticated")
                       else ""))
        # Retained earning-looking status-asserted
        # values name unauthenticated too (breaker
        # witness19): clean scope, hmac state/mode,
        # earned domains, coordinated replay,
        # repair chain, claimed generation auth.
        if info.get("restore_scope") in (
                "operator_configured_external",
                "witness_external",
                "witness_external_post_migration",
                "operator_configured_external_"
                "post_migration"):
            info["restore_scope"] += (
                "_unauthenticated_named")
        if info.get("state_auth") == "hmac-sha256":
            info["state_auth"] = (
                "hmac_sha256_claimed_status_not_"
                "keyed_generation_named")
        if isinstance(info.get(
                "current_anchor_mode"), str) and \
                "hmac-sha256" in info[
                    "current_anchor_mode"]:
            info["current_anchor_mode"] += (
                "_unauthenticated_named")
        for _k in ("append_witness_domain",
                   "append_receipt_domain"):
            if isinstance(info.get(_k), str) and \
                    info[_k].startswith("earned_"):
                info[_k] += "_unauthenticated_named"
        if info.get("coordinated_snapshot_replay") \
                == ("append_witness_configured_"
                    "current_keyed_snapshot_"
                    "replay_refused"):
            info["coordinated_snapshot_replay"] = (
                "append_witness_configured_"
                "unauthenticated_named_not_proof")
        if info.get("repair_chain") == \
                "recomputed_current_epoch":
            info["repair_chain"] = (
                "recomputed_current_epoch_"
                "unauthenticated_named")
        if info.get("status_generation_auth") == \
                "hmac-sha256":
            info["status_generation_auth"] = (
                "hmac_sha256_claimed_generation_"
                "unverified_named")
            info["status_generation_window"] = (
                "claimed_key_holder_window_"
                "generation_unverified_named")
        # Witness20: assuring (clean-direction)
        # status-asserted values are forgeable
        # without earning generation; they read
        # unknown, never clean. Warning-direction
        # values (rotation due, loc unproven,
        # migration window named) stay named.
        # Require gates refuse on generation
        # before marker gates, so specificity
        # and refusal order are preserved.
        if info.get(
                "append_witness_checkpoint_exact") \
                is True:
            info["append_witness_checkpoint_"
                 "exact"] = None
        if info.get("pre7_rotation_due") is False:
            info["pre7_rotation_due"] = None
        if info.get("legacy_loc") == \
                "no_legacy_prefix":
            info["legacy_loc"] = None
        if info.get(
                "append_receipt_migration_window") \
                == ("anchored_or_unconfigured_"
                    "no_migration_window"):
            info["append_receipt_migration_"
                 "window"] = None
        if info.get(
                "append_witness_markers_present"):
            info["append_witness_markers_"
                 "present"] = None
        if info.get(
                "pre7_pruned_tombstone_keys") == \
                "none_or_searchable":
            info["pre7_pruned_tombstone_keys"] = \
                None
        # Breaker: arbitrary clean-looking variants
        # bypass exact lists; suffix any value
        # without a warning token. Numeric/string
        # assuring diagnostics read unknown.
        _warn = ("unprotected", "unverified",
                 "unauthenticated", "disclosure",
                 "weak", "missing", "blocked",
                 "behind", "migration", "legacy",
                 "shared", "writable", "named",
                 "unknown", "unconfigured",
                 "sibling", "in_dir", "default")
        for _k in ("restore_scope",
                   "current_anchor_mode",
                   "state_auth",
                   "append_witness_domain",
                   "append_receipt_domain",
                   "repair_chain"):
            _v = info.get(_k)
            if type(_v) is str and _v and not any(
                    w in _v for w in _warn):
                info[_k] = _v + \
                    "_unauthenticated_named"
        # Witness21: at_seq stamps are assuring
        # diagnostics (post-stamp earning claims);
        # receipt rollback window likewise. Gates
        # below read _raw_gate stamps, so refusal
        # specificity/order is preserved.
        for _k in (
                "ancestor_placement_at_seq",
                "witness_migration_at_seq",
                "append_witness_migration_at_seq",
                "append_witness_domain_at_seq",
                "append_receipt_at_seq",
                "receipt_rollback_window",
                "append_witness_checkpoint_entries",
                "append_witness_log_entries",
                "append_receipt_writes",
                "append_receipt_chain",
                "append_receipt_writes_anchored",
                "append_receipt_head_hash",
                "append_receipt_anchored_lag",
                "legacy_prefix_bound_entries",
                "pruned_bloom_fp_estimate"):
            info[_k] = None
    # Witness22: bound alarm present on every
    # return (early refusals included), never
    # absent-as-clean; bound is final here.
    info["restore_scope_bound_alarm"] = (
        "ancestor_restore_unprotected_bound"
        if "ancestor_restore_unprotected" in
        info["restore_scope_bound"] else None)
    # Witness31: require-append/serial knobs,
    # bound alarm, head ancestry, pruned overlap
    # and explicit disarm read clean beside the
    # witness25-30 trust names (append gates
    # armed, serial attested, alarm absent,
    # ancestry verified, no pruned overlap,
    # disarmed); name their trust on every
    # return. Knobs/disarm are operator config,
    # never status authenticity, never dressed
    # by keyed generation or opt-in. Bound
    # alarm present carries the status
    # dimension; alarm absent means the bound
    # is weaker than dir+parent (or scope junk),
    # named never clean. Ancestry/overlap span
    # record + status (seq-lag dimension, incl.
    # record-authentication suffix); both are
    # finalized late, so trust updates where
    # the value lands and unknown downgrades
    # rename trust. Junk knobs/blocked (incl.
    # falsy junk blocked) void all eight.
    # Display only; gates/refusal order
    # unchanged.
    _void31 = info["current_seq_trust"].startswith(
        "not_earned_junk_knob_or_blocked") \
        or _blocked_raw is not None
    _void31_name = (
        "not_earned_junk_knob_or_blocked_"
        "named_not_authenticity")
    _dim31 = _lag_trust + (
        "_record_unauthenticated_named"
        if authenticated is not True
        and "record_unauthenticated" not in
        _lag_trust else "")
    for _tk, _vk in (
            ("require_append_witness_trust",
             "require_append_witness"),
            ("require_append_domain_trust",
             "require_append_domain"),
            ("require_append_receipt_trust",
             "require_append_receipt"),
            ("placement_serial_unavailable_"
             "attested_trust",
             "placement_serial_unavailable_"
             "attested"),
            ("restore_scope_disarmed_explicit_"
             "trust",
             "restore_scope_disarmed_explicit")):
        if _void31:
            info[_tk] = _void31_name
        elif type(info.get(_vk)) is not bool:
            info[_tk] = (
                _vk + "_missing_or_junk_named_"
                "not_authenticity")
        else:
            info[_tk] = (
                "operator_config_named_not_status_"
                "authenticity")
    if _void31:
        info["restore_scope_bound_alarm_trust"] = \
            _void31_name
    elif not _scope_ok:
        info["restore_scope_bound_alarm_trust"] = (
            "restore_scope_bound_alarm_missing_"
            "or_junk_named_not_authenticity")
    elif info["restore_scope_bound_alarm"] == (
            "ancestor_restore_unprotected_bound"):
        info["restore_scope_bound_alarm_trust"] = \
            info["current_seq_trust"]
    else:
        info["restore_scope_bound_alarm_trust"] = (
            "restore_scope_bound_alarm_absent_"
            "weaker_bound_named_not_clean_"
            + info["current_seq_trust"])
    for _tk, _vk in (
            ("anchor_head_ancestry_trust",
             "anchor_head_ancestry"),
            ("pruned_segment_overlap_trust",
             "pruned_segment_overlap")):
        info[_tk] = _void31_name if _void31 else (
            _vk + "_missing_or_junk_named_"
            "not_authenticity")
    # Witness32: pruned union diagnostics were
    # present-only-when-True without adjacent
    # trust, and per-field trust never claimed
    # cross-field coherence. Resolve union
    # fields on every return and name eight
    # trusts: union undecidable/overlap plus
    # union, lag-basis, stream-lag, bound-alarm,
    # append-gate and generation coherence.
    # Warning True values carry record+status
    # dimension; assuring False union values
    # downgrade unknown when not earning (like
    # pruned overlap False); unevaluated reads
    # missing named; incoherent combinations
    # name incoherent, never coherent-dressed.
    # Junk knobs/blocked (incl. falsy) void all
    # eight. Display only; gates unchanged.
    def _finalize32(_pruned_evaluated=False,
                    _seen_evaluated=False):
        _u = info.get(
            "pruned_segment_union_undecidable")
        _o = info.get(
            "pruned_segment_union_overlap")
        _ov = info.get("pruned_segment_overlap")
        if _seen_evaluated and _u is None \
                and _o is None:
            info["pruned_segment_union_"
                 "undecidable_trust"] = (
                _void31_name if _void31 else
                "pruned_segment_union_undecidable_"
                "not_applicable_named_"
                "not_authenticity")
            info["pruned_segment_union_"
                 "overlap_trust"] = (
                _void31_name if _void31 else
                "pruned_segment_union_overlap_"
                "not_applicable_named_"
                "not_authenticity")
        else:
            for _tk, _vk, _v in (
                    ("pruned_segment_union_"
                     "undecidable_trust",
                     "pruned_segment_union_"
                     "undecidable", _u),
                    ("pruned_segment_union_"
                     "overlap_trust",
                     "pruned_segment_union_"
                     "overlap", _o)):
                if _void31:
                    info[_tk] = _void31_name
                elif _v is True:
                    info[_tk] = _dim31
                elif _v is False and _info_earns:
                    info[_tk] = _dim31
                else:
                    if _v is False:
                        info[_vk] = None
                    info[_tk] = (
                        _vk + "_missing_or_junk_"
                        "named_not_authenticity")
            _u = info.get(
                "pruned_segment_union_"
                "undecidable")
            _o = info.get(
                "pruned_segment_union_overlap")
        def _coh(_tk, _state, _dim):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" + _dim)
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        _union_state = None
        if _u is True and _o is True:
            _union_state = False
        elif _o is True and _ov is not True:
            _union_state = False
        elif _u is True and _ov is True:
            _union_state = False
        elif _pruned_evaluated or _seen_evaluated \
                or _u is True or _o is True \
                or type(_ov) is bool:
            _union_state = True
        _coh("pruned_segment_union_coherence_"
             "trust", _union_state, _dim31)
        _basis = info.get("lag_basis")
        _basis_state = None
        if _pruned_evaluated:
            _basis_state = type(_basis) is str \
                and _basis.startswith(
                    "stream_names_pruned_segment")
        elif _seen_evaluated:
            _basis_state = type(_basis) is str \
                and _basis.startswith(
                    "stream_names") \
                and "pruned_segment" not in _basis
        elif _u is True:
            _basis_state = type(_basis) is str \
                and _basis.startswith(
                    "directory_global")
        _coh("lag_basis_pruned_coherence_trust",
             _basis_state, _dim31)
        _sl = info.get("stream_seq_lag")
        _stream_state = None
        if _u is True:
            _stream_state = _sl is None
        elif _o is True or _ov is True:
            _stream_state = type(_sl) is int \
                and _sl >= 1
        elif _ov is False:
            _stream_state = _sl == 0
        elif _pruned_evaluated or _seen_evaluated:
            _stream_state = type(_sl) is int \
                and _sl >= 0
        _coh("stream_lag_pruned_coherence_trust",
             _stream_state, _dim31)
        _alarm = info.get(
            "restore_scope_bound_alarm")
        _bound = info.get("restore_scope_bound")
        if not _scope_ok or type(_bound) is not str:
            _bound_state = None
        else:
            _bound_state = (
                (_alarm ==
                 "ancestor_restore_unprotected_"
                 "bound") ==
                ("ancestor_restore_unprotected"
                 in _bound))
        _coh("restore_scope_bound_alarm_"
             "coherence_trust", _bound_state,
             info["current_seq_trust"])
        _w = info.get("require_append_witness")
        _d = info.get("require_append_domain")
        _r = info.get("require_append_receipt")
        if type(_w) is bool and type(_d) is bool \
                and type(_r) is bool:
            _app_state = not (_d or _r) or _w
        else:
            _app_state = None
        _coh("append_gate_implication_"
             "coherence_trust", _app_state,
             "operator_config_named_not_status_"
             "authenticity")
        _gv = info.get(
            "status_generation_verified")
        _gk = info.get("status_generation_keyed")
        _ga = info.get("status_generation_auth")
        if type(_gv) is bool and type(_gk) is bool:
            _gen_state = not (
                (_gk and not _gv)
                or (_ga == "hmac-sha256"
                    and not _gk)
                or (type(_ga) is str and _ga.
                    startswith(
                        "hmac_sha256_claimed")
                    and _gk))
        else:
            _gen_state = None
        _coh("status_generation_coherence_trust",
             _gen_state, info["current_seq_trust"])
    # Witness33: coherence covered six relations
    # only; ancestry vs seq/head, disarm vs gate
    # arming, scope vs placement/attestation/bound
    # and require gates vs scope/placement were
    # per-field only. Name eight coherence trusts
    # on every return: ancestry-seq, ancestry-
    # head/earning, disarm-gate, scope-placement,
    # placement-attestation, scope-bound,
    # require-external-scope and require-ancestor-
    # placement. Raw status scope/placement/
    # attestation are the coherence inputs (display
    # downgrades never manufacture incoherence);
    # dimension is status for those, record+status
    # for ancestry, operator-config composite for
    # disarm/require gates, never dressed clean.
    # Unevaluated ancestry/disarm reads missing
    # named; incoherent combinations name
    # incoherent. Junk knobs/blocked (incl. falsy)
    # void all eight. Display only; gates and
    # refusal order unchanged.
    def _finalize33():
        def _coh33(_tk, _state, _dim):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" + _dim)
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        _anc = info.get("anchor_head_ancestry")
        _cur = info.get("current_seq")
        _rec = info.get("record_publish_seq")
        _lag = info.get("seq_lag")
        if _anc is None:
            _anc_seq = None
            _anc_head = None
        elif _anc not in (
                "verified", "unverified",
                "verified_checkpoint_segment",
                "verified_against_status_not_"
                "keyed_generation_named",
                "verified_checkpoint_segment_"
                "against_status_not_keyed_"
                "generation_named"):
            _anc_seq = False
            _anc_head = False
        else:
            _anc_seq = (
                type(_cur) is int
                and type(_rec) is int
                and _cur > _rec >= 1
                and type(_lag) is int
                and _lag == _cur - _rec - 1)
            _head = info.get("current_head")
            _head_ok = (
                type(_head) is str
                and _SHA_RE.fullmatch(_head)
                is not None)
            if _anc in (
                    "verified",
                    "verified_checkpoint_segment"):
                _anc_head = bool(
                    _head_ok and _info_earns)
            elif _anc == "unverified":
                # Seq > publish >= 1 with no head
                # is not a producer combination;
                # missing head never coherent.
                _anc_head = bool(_head_ok)
            else:
                _anc_head = bool(
                    _head_ok and not _info_earns)
        _coh33("anchor_head_ancestry_seq_"
               "coherence_trust", _anc_seq, _dim31)
        _coh33("anchor_head_ancestry_head_"
               "coherence_trust", _anc_head, _dim31)
        _raw_scope = _raw_gate.get("restore_scope")
        _weak33 = type(_raw_scope) is not str \
            or _raw_scope.startswith(
                ("default_sibling_",
                 "configured_sibling_",
                 "in_dir_only_",
                 "witness_unconfigured_",
                 "external_unavailable_")) \
            or _raw_scope.endswith(
                "_weak_unprotected")
        _disarm_cfg = (
            require_external_anchor is False
            or _env_snap[
                "GS_PUBLISH_JOURNAL_REQUIRE_"
                "EXTERNAL_ANCHOR"] == "0")
        _armed33 = bool(_require) or \
            _max_lag is not None
        _dis = info.get(
            "restore_scope_disarmed_explicit")
        if type(_dis) is not bool:
            _dis_state = None
        elif _dis:
            _dis_state = bool(
                _armed33 and _weak33
                and _disarm_cfg)
        else:
            _dis_state = not (
                _armed33 and _weak33
                and _disarm_cfg)
        _coh33(
            "restore_scope_disarm_gate_"
            "coherence_trust", _dis_state,
            "operator_config_disarm_named_"
            + info["current_seq_trust"]
            if _dis is True or (
                _armed33 and _disarm_cfg) else
            "operator_config_named_not_status_"
            "authenticity")
        _place = _raw_gate.get(
            "restore_ancestor_placement")
        # Fallback unverified placement never
        # manufactures coherence from junk/absent
        # status placement (breaker witness33):
        # raw producer value owed in status.
        _place_raw_ok = (
            type(status) is dict
            and type(status.get(
                "restore_ancestor_placement"))
            is str and status.get(
                "restore_ancestor_placement") in (
                "earned_separate_mount_domain",
                "disclosure_only_same_tree",
                "none_weak_scope", "unverified"))
        _clean4 = (
            "operator_configured_external",
            "witness_external",
            "witness_external_post_migration",
            "operator_configured_external_"
            "post_migration")
        if not _scope_ok or not _place_raw_ok:
            _sp_state = None
        elif _raw_scope in _clean4 or \
                _raw_scope == (
                    "configured_sibling_parent_"
                    "restore_unprotected"):
            _sp_state = _place in (
                "earned_separate_mount_domain",
                "disclosure_only_same_tree")
        elif _raw_scope == \
                "unverified_genesis_or_migration":
            _sp_state = _place == "unverified"
        elif _raw_scope == "unknown_unverified":
            _sp_state = _place in (
                "none_weak_scope", "unverified")
        else:
            _sp_state = _place == "none_weak_scope"
        _coh33("restore_scope_placement_"
               "coherence_trust", _sp_state,
               info["current_seq_trust"])
        _att = _raw_gate.get(
            "ancestor_placement_attestation")
        # Fallback unverified/none values never
        # manufacture coherence from junk status:
        # raw producer values owed in status.
        if type(status) is not dict or \
                type(status.get(
                    "restore_ancestor_placement")) \
                is not str or status.get(
                    "restore_ancestor_placement") \
                not in (
                    "earned_separate_mount_domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope", "unverified") \
                or type(status.get(
                    "ancestor_placement_"
                    "attestation")) is not str \
                or status.get(
                    "ancestor_placement_"
                    "attestation") not in (
                    "operator_attested_labels_not_"
                    "restore_domain_proof",
                    "serial_unavailable_attested_"
                    "only_not_restore_domain_proof",
                    "none_or_disclosure_only"):
            _pa_state = None
        elif _place == \
                "earned_separate_mount_domain":
            _pa_state = _att in (
                "operator_attested_labels_not_"
                "restore_domain_proof",
                "serial_unavailable_attested_"
                "only_not_restore_domain_proof")
        else:
            _pa_state = _att == \
                "none_or_disclosure_only"
        _coh33("ancestor_placement_attestation_"
               "coherence_trust", _pa_state,
               info["current_seq_trust"])
        _bound33 = info.get("restore_scope_bound")
        if type(_bound33) is not str or \
                not _scope_ok:
            _sb_state = None
        elif not _info_earns:
            _sb_state = _bound33 == (
                "none_parent_restore_unprotected_"
                "ancestor_restore_unprotected_"
                "status_not_keyed_generation")
        else:
            _sb_state = _bound33 == \
                _restore_scope_bound(_raw_scope)
        _coh33("restore_scope_bound_scope_"
               "coherence_trust", _sb_state,
               info["current_seq_trust"])
        _gate_dim = (
            "operator_config_gate_named_"
            + info["current_seq_trust"])
        _req_ext = info.get(
            "require_external_anchor")
        if type(_req_ext) is not bool or \
                not _scope_ok:
            _re_state = None
        elif _req_ext:
            if _raw_scope in (
                    "operator_configured_external",
                    "witness_external"):
                _re_state = True
            elif _raw_scope in (
                    "witness_external_"
                    "post_migration",
                    "operator_configured_external_"
                    "post_migration"):
                # Gate enforces record past the
                # migration stamp; scope membership
                # alone never coherent (breaker).
                _mig33 = _raw_gate.get(
                    "witness_migration_at_seq")
                _peek33 = post.get("publish_seq") \
                    if type(post) is dict else None
                _re_state = bool(
                    type(_mig33) is int
                    and type(_peek33) is int
                    and _peek33 > _mig33)
            else:
                _re_state = False
        else:
            _re_state = True
        _coh33("require_external_scope_"
               "coherence_trust", _re_state,
               "operator_config_gate_named_"
               + _dim31)
        _req_anc = info.get(
            "require_ancestor_bound")
        if type(_req_anc) is not bool or \
                not _place_raw_ok:
            _ra_state = None
        elif _req_anc:
            _ra_state = _place == \
                "earned_separate_mount_domain"
        else:
            _ra_state = True
        _coh33("require_ancestor_placement_"
               "coherence_trust", _ra_state,
               _gate_dim)

    # Witness34: coherence covered fourteen
    # relations only; append domain/receipt vs
    # stamps, checkpoint vs log/tail, repair
    # epoch vs anchor, pre7/legacy markers and
    # checkpoint-segment ancestry vs segments
    # were per-field only. Name eight coherence
    # trusts on every return. Raw status producer
    # values are inputs (display downgrades never
    # manufacture incoherence, fallback values
    # never manufacture coherence from junk/
    # absent status); dimension is status, plus
    # record for checkpoint ancestry. Junk
    # knobs/blocked (incl. falsy) void all eight.
    # Display only; gates/refusal order unchanged.
    def _finalize34():
        def _coh34(_tk, _state, _dim=None):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" + (
                        _dim or
                        info["current_seq_trust"]))
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _seq = _raw("seq")
        _seq_ok = _int(_seq)
        _wit = _raw("append_witness")
        _wit_ok = type(_wit) is str and \
            _wit in _APPEND_VALUES
        _dom = _raw("append_witness_domain")
        _dstamp = _raw(
            "append_witness_domain_at_seq")
        if not _has("append_witness",
                    "append_witness_domain",
                    "append_witness_domain_at_seq") \
                or not _wit_ok or not _domain_ok(
                    _dom) or not _seq_ok:
            _wd_state = None
        elif _wit.startswith("unconfigured_") or \
                _wit == \
                "configured_genesis_unverified":
            _wd_state = (
                _dom == "unconfigured_named_owed"
                and _dstamp is None
                and (_wit !=
                     "configured_genesis_"
                     "unverified" or _seq == 0))
        else:
            # Read-time geometry overwrite leaves
            # stamp untouched (breaker): earned
            # with stamp None (newly earned) and
            # disclosure with retained stamp
            # (weakened) are producer shapes.
            _wd_state = bool(
                (_dom.startswith(
                    "earned_separate_mount_domain")
                 or _dom.startswith("disclosure_"))
                and (_dstamp is None or (
                    _int(_dstamp)
                    and _dstamp <= _seq)))
        _coh34("append_witness_domain_stamp_"
               "coherence_trust", _wd_state)
        _ckn = _raw(
            "append_witness_checkpoint_entries")
        _logn = _raw("append_witness_log_entries")
        _exact = _raw(
            "append_witness_checkpoint_exact")
        _tail = _raw(
            "append_witness_checkpoint_tail")
        if not _has(
                "append_witness",
                "append_witness_checkpoint_entries",
                "append_witness_log_entries",
                "append_witness_checkpoint_exact",
                "append_witness_checkpoint_tail") \
                or not _wit_ok or not _seq_ok \
                or not _int(_ckn) \
                or type(_exact) is not bool or not (
                    _logn is None or _int(_logn)) \
                or not (_tail is None or (
                    type(_tail) is str and
                    _SHA_RE.fullmatch(_tail))):
            _ck_state = None
        elif _wit == "unconfigured_named_owed" \
                or _wit == \
                "configured_genesis_unverified":
            _ck_state = (
                _ckn == 0 and _logn is None
                and _exact is False
                and _tail is None
                and (_wit !=
                     "configured_genesis_"
                     "unverified" or _seq == 0))
        elif _wit == \
                "unconfigured_after_seen_named":
            # Retained checkpoint survives
            # unconfigure (breaker).
            _ck_state = bool(
                _logn is None and _exact is False
                and (_ckn > 0) ==
                (_tail is not None))
        elif _wit == "configured_blocked":
            _ck_state = bool(
                (_ckn > 0) == (_tail is not None)
                and (_logn is None or _exact ==
                     bool(_ckn > 0
                          and _logn == _ckn)))
        elif _wit.startswith(
                "configured_current"):
            _ck_state = bool(
                _logn is not None and _logn >= 1
                and 1 <= _ckn <= _logn
                and _tail is not None
                and _exact == (_ckn == _logn))
        else:
            _ck_state = bool(
                _logn is not None
                and (_ckn > 0) ==
                (_tail is not None)
                and _ckn <= _logn
                and _exact == bool(
                    _ckn > 0 and _logn == _ckn))
        _coh34("append_witness_checkpoint_"
               "coherence_trust", _ck_state)
        _rec = _raw("append_receipt")
        _rec_ok = type(_rec) is str and \
            _rec in _RECEIPT_VALUES
        _rdom = _raw("append_receipt_domain")
        _rstamp = _raw("append_receipt_at_seq")
        if not _has("append_receipt",
                    "append_receipt_domain",
                    "append_receipt_at_seq") \
                or not _rec_ok or not _domain_ok(
                    _rdom) or not _seq_ok:
            _rd_state = None
        elif _rec == "unconfigured_named_owed":
            _rd_state = (
                _rdom == "unconfigured_named_owed"
                and _rstamp is None)
        elif _rec in (
                "configured_current_keyed",
                "configured_current_keyed_shared_"
                "writable_named",
                "configured_current_"
                "unauthenticated_named",
                "configured_behind_heal_owed"):
            _rd_state = bool(
                not _rdom.startswith(
                    "unconfigured_")
                and _int(_rstamp)
                and _rstamp <= _seq)
        elif _rec == \
                "configured_migration_unverified":
            _rd_state = bool(
                _rstamp is None
                and (_rdom.startswith(
                    "earned_separate_mount_domain")
                     or _rdom.startswith(
                         "disclosure_")))
        else:
            # Blocked: stamp owed only when
            # producer knows it; never future,
            # never unconfigured domain dressed
            # configured (except after-seen).
            _rd_state = bool(
                (_rstamp is None or (
                    _int(_rstamp)
                    and _rstamp <= _seq))
                and _rdom !=
                "unconfigured_named_owed")
        _coh34("append_receipt_domain_stamp_"
               "coherence_trust", _rd_state)
        _wr = _raw("append_receipt_writes")
        _anch = _raw(
            "append_receipt_writes_anchored")
        _lag34 = _raw("append_receipt_anchored_lag")
        _chain = _raw("append_receipt_chain")
        _head34 = _raw("append_receipt_head_hash")
        _migwin = _raw(
            "append_receipt_migration_window")
        if not _has(
                "append_receipt",
                "append_receipt_writes",
                "append_receipt_writes_anchored",
                "append_receipt_anchored_lag",
                "append_receipt_chain",
                "append_receipt_head_hash",
                "append_receipt_migration_window") \
                or not _rec_ok or not _int(_anch) \
                or not (_wr is None or _int(_wr, 1)) \
                or not (_lag34 is None or
                        _int(_lag34)) \
                or type(_chain) is not str \
                or not (_head34 is None or (
                    type(_head34) is str and
                    _SHA_RE.fullmatch(_head34))) \
                or type(_migwin) is not str \
                or _migwin not in (
                    "pre_anchor_migration_receipt_"
                    "rollback_named_until_first_"
                    "anchored_publish_not_closed",
                    "anchored_or_unconfigured_"
                    "no_migration_window"):
            _rw_state = None
        elif _rec == "unconfigured_named_owed":
            # Retained anchored/head survive
            # unconfigure; genesis migwin is
            # pre-anchor (breaker).
            _rw_state = bool(
                _wr is None and _lag34 is None
                and _chain ==
                "unconfigured_named_owed"
                and (_anch > 0) ==
                (_head34 is not None)
                and (_migwin ==
                     "anchored_or_unconfigured_"
                     "no_migration_window"
                     or _anch == 0))
        elif _chain == \
                "unconfigured_named_owed":
            # Migration first-wiring fallback:
            # writes/chain unset in producer.
            _rw_state = bool(
                _rec ==
                "configured_migration_unverified"
                and _wr is None and _anch == 0
                and _lag34 is None
                and _head34 is None
                and _migwin ==
                "pre_anchor_migration_receipt_"
                "rollback_named_until_first_"
                "anchored_publish_not_closed")
        elif _chain == "legacy_v1_migration_named":
            _rw_state = bool(
                _rec in (
                    "configured_current_keyed",
                    "configured_current_keyed_"
                    "shared_writable_named",
                    "configured_current_"
                    "unauthenticated_named",
                    "configured_behind_heal_owed")
                and _wr is None and _anch == 0
                and _lag34 is None
                and _head34 is None
                and _migwin ==
                "pre_anchor_migration_receipt_"
                "rollback_named_until_first_"
                "anchored_publish_not_closed")
        elif type(_chain) is str and \
                _SHA_RE.fullmatch(_chain):
            # Lag is vs persisted anchored;
            # adoption sets anchored=writes
            # leaving lag>0 (breaker).
            _rw_state = bool(
                _rec != "unconfigured_named_owed"
                and _int(_wr, 1)
                and _anch <= _wr
                and _lag34 is not None
                and (_lag34 == _wr - _anch
                     or (_anch == _wr
                         and _lag34 <= _wr))
                and (_anch > 0) ==
                (_head34 is not None)
                and ((_migwin ==
                      "pre_anchor_migration_"
                      "receipt_rollback_named_"
                      "until_first_anchored_"
                      "publish_not_closed")
                     == (_lag34 == _wr)))
        else:
            _rw_state = False
        _coh34("append_receipt_writes_chain_"
               "coherence_trust", _rw_state)
        _epoch = _raw("repair_epoch")
        _eanchor = _raw("repair_epoch_anchor")
        _rchain = _raw("repair_chain")
        _rcount = _raw("repair_count")
        if not _has("repair_epoch",
                    "repair_epoch_anchor",
                    "repair_chain", "repair_count") \
                or not _int(_epoch) \
                or not _int(_rcount) \
                or type(_rchain) is not str \
                or _rchain not in (
                    "legacy_base_unverified_named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base"):
            _re_state = None
        elif _epoch == 0:
            _re_state = _eanchor is None
        else:
            _re_state = bool(
                type(_eanchor) is str
                and _SHA_RE.fullmatch(_eanchor))
        _coh34("repair_chain_epoch_anchor_"
               "coherence_trust", _re_state)
        _pre7 = _raw("pre7_pruned_tombstone_keys")
        _due = _raw("pre7_rotation_due")
        if not _has("pre7_pruned_tombstone_keys",
                    "pre7_rotation_due") \
                or type(_pre7) is not str \
                or _pre7 not in (
                    "underivable_named",
                    "none_or_searchable") \
                or type(_due) is not bool:
            _p7_state = None
        else:
            _p7_state = (
                (_pre7 == "underivable_named")
                == _due)
        _coh34("pre7_marker_rotation_"
               "coherence_trust", _p7_state)
        _legn = _raw("legacy_prefix_bound_entries")
        _legloc = _raw("legacy_loc")
        if not _has("legacy_prefix_bound_entries",
                    "legacy_loc") \
                or not _int(_legn) \
                or type(_legloc) is not str \
                or _legloc not in (
                    "loc_unproven_named_bound_"
                    "prefix_only", "no_legacy_prefix"):
            _leg_state = None
        else:
            _leg_state = (
                (_legn > 0) == (
                    _legloc ==
                    "loc_unproven_named_bound_"
                    "prefix_only"))
        _coh34("legacy_loc_bound_coherence_"
               "trust", _leg_state)
        _anc34 = info.get("anchor_head_ancestry")
        if _anc34 is None:
            _ca_state = None
        elif type(_anc34) is str and \
                _anc34.startswith(
                    "verified_checkpoint_segment"):
            _segs = _raw("pruned_segments")
            _ca_state = bool(
                authenticated is True
                and type(_segs) is list
                and len(_segs) > 0
                and all(type(_s) is dict
                        and _int(_s.get("upto_seq"), 1)
                        and type(_s.get("head"))
                        is str
                        and _SHA_RE.fullmatch(
                            _s["head"])
                        for _s in _segs))
        elif _anc34 in (
                "verified", "unverified",
                "verified_against_status_not_"
                "keyed_generation_named"):
            _ca_state = True
        else:
            _ca_state = False
        _coh34("checkpoint_ancestry_segments_"
               "coherence_trust", _ca_state, _dim31)
    # Witness35: coherence covered twenty-two
    # relations only; append migration stamp vs
    # witness value, witness migration stamp vs
    # scope, repair count/capacity/receipts/head/
    # digest/keys/chain and markers-present vs
    # marker values were per-field only. Name
    # eight coherence trusts on every return.
    # Raw status producer values are inputs;
    # fallback never manufactures coherence from
    # junk/absent; incoherent name incoherent;
    # junk/blocked (incl. falsy) void all eight.
    # Display only; gates/refusal order unchanged.
    def _finalize35():
        def _coh35(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq = _raw("seq")
        _seq_ok = _int(_seq)
        _wit = _raw("append_witness")
        _wit_ok = type(_wit) is str and \
            _wit in _APPEND_VALUES
        _amig = _raw(
            "append_witness_migration_at_seq")
        if not _has(
                "append_witness",
                "append_witness_migration_at_seq") \
                or not _wit_ok or not _seq_ok \
                or not (_amig is None or _int(_amig)):
            _am_state = None
        elif _wit == "unconfigured_named_owed":
            # Never wired: no migration stamp can
            # exist (after-seen is its own value).
            _am_state = _amig is None
        elif _wit == \
                "configured_genesis_unverified":
            _am_state = bool(
                _seq == 0 and _amig is None)
        elif _wit == \
                "configured_migration_unverified":
            # Status read before first wired
            # publish stamps at wiring seq: stamp
            # owed (None) or retained <= seq,
            # never genesis seq, never future.
            _am_state = bool(
                _seq > 0 and (_amig is None or
                              _amig <= _seq))
        else:
            _am_state = bool(
                _amig is None or _amig <= _seq)
        _coh35("append_migration_stamp_witness_"
               "coherence_trust", _am_state)
        _wmig = _raw("witness_migration_at_seq")
        _scope35 = _raw("restore_scope")
        if not _has("witness_migration_at_seq",
                    "restore_scope") \
                or not _seq_ok or not _scope_ok \
                or type(_scope35) is not str \
                or not (_wmig is None or _int(_wmig)):
            _wm_state = None
        elif _scope35 in (
                "witness_external_post_migration",
                "operator_configured_external_"
                "post_migration"):
            # Post-migration scope is earned only
            # with a migration stamp in the past
            # of current seq (mode segment).
            _wm_state = bool(
                _wmig is not None
                and _wmig <= _seq)
        elif _scope35 in (
                "operator_configured_external",
                "witness_external"):
            # Clean external scope carries no
            # witness-migrated segment; a stamp
            # would have downgraded to
            # post-migration.
            _wm_state = _wmig is None
        else:
            _wm_state = bool(
                _wmig is None or _wmig <= _seq)
        _coh35("witness_migration_stamp_scope_"
               "coherence_trust", _wm_state)
        _rcount = _raw("repair_count")
        _rcap = _raw("repair_capacity_remaining")
        _rrec = _raw("bloom_repair_receipts")
        _rchain = _raw("repair_chain")
        _repoch = _raw("repair_epoch")
        if not _has("repair_count", "repair_chain",
                    "repair_capacity_remaining") \
                or not _int(_rcount) \
                or not _int(_rcap):
            _cap_state = None
        else:
            # Capacity is cap minus epoch-local
            # repairs/keys/tombstones, floored:
            # never above cap; full capacity only
            # when no epoch-local repair consumed
            # it, so count 0 in epoch 0 is full,
            # and capacity 0 needs a consumed
            # epoch (count at/over cap or keys).
            # Keys/tombstones invisible in status
            # also consume capacity (breaker:
            # union-overflow cap 0 at count 0 is
            # genuine), so cap 0 names nothing.
            # Legacy base sets base_count=count,
            # so full capacity at epoch 0 with
            # count>0 is genuine under legacy.
            _cap_state = bool(
                _rcap <= _REPAIR_CAP
                and (_rcap < _REPAIR_CAP
                     or _rcount == 0
                     or (_int(_repoch)
                         and _repoch > 0)
                     or (type(_rchain) is str
                         and _rchain ==
                         "legacy_base_unverified_"
                         "named")))
        _coh35("repair_count_capacity_"
               "coherence_trust", _cap_state)
        if not _has("bloom_repair_receipts",
                    "repair_count", "repair_chain",
                    "repair_capacity_remaining") \
                or not _int(_rrec) \
                or not _int(_rcount) \
                or not _int(_rcap):
            _rec_state = None
        else:
            # Receipts retained are capped at 64
            # (older fold to tombstones), each
            # receipt is a repair in this epoch,
            # and retained receipts consumed
            # capacity.
            # Legacy retained receipts need not
            # each consume a distinct key/capacity
            # unit (breaker); schema cap only.
            _rec_state = bool(
                _rrec <= 64
                and ((type(_rchain) is str
                      and _rchain ==
                      "legacy_base_unverified_named")
                     or (_rrec <= _rcount
                         and _rcap <=
                         _REPAIR_CAP - _rrec)))
        _coh35("repair_receipts_count_capacity_"
               "coherence_trust", _rec_state)
        _rhead = _raw("repair_head")
        _rdig = _raw("repair_chain_digest")
        if not _has("repair_head",
                    "repair_chain_digest") \
                or not _seq_ok \
                or not (_rhead is None or _sha(_rhead)) \
                or not (_rdig is None or _sha(_rdig)):
            _hd_state = None
        elif _seq == 0:
            # No state: both owed. Seq-0 state
            # (crash before first publish, breaker)
            # hashes both. Mixed stays incoherent.
            _hd_state = bool(
                (_rhead is None and _rdig is None)
                or (_sha(_rhead) and _sha(_rdig)))
        else:
            _hd_state = bool(
                _sha(_rhead) and _sha(_rdig))
        _coh35("repair_head_digest_coherence_"
               "trust", _hd_state)
        _rkeys = _raw("repair_keys_hash")
        if not _has("repair_keys_hash",
                    "repair_head") \
                or not _seq_ok \
                or not (_rkeys is None or _sha(_rkeys)) \
                or not (_rhead is None or _sha(_rhead)):
            _keys_state = None
        elif _seq == 0:
            _keys_state = bool(
                (_rkeys is None and _rhead is None)
                or (_sha(_rkeys) and _sha(_rhead)))
        else:
            # State with dir_id always hashes its
            # (possibly empty) repair key set.
            _keys_state = bool(
                _sha(_rkeys) and _sha(_rhead))
        _coh35("repair_keys_hash_head_"
               "coherence_trust", _keys_state)
        if not _has("repair_chain", "repair_count",
                    "repair_epoch") \
                or type(_rchain) is not str \
                or _rchain not in (
                    "legacy_base_unverified_named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base") \
                or not _int(_rcount) \
                or not _int(_repoch):
            _chain_state = None
        elif _rchain == "recomputed_current_epoch":
            # Recomputed means chain hashes exist:
            # at least one repair this epoch.
            _chain_state = _rcount >= 1
        elif _rchain == \
                "legacy_base_unverified_named":
            # Legacy base is pre-epoch history:
            # epoch 0 base or legacy-seen marker;
            # after rotation epoch>0 with legacy
            # seen is still named, never genesis.
            _chain_state = True
        else:
            # Genesis/epoch base: no chain hashes;
            # epoch 0 implies no repairs yet
            # (first repair creates hashes), later
            # epochs reset base at rotation.
            _chain_state = bool(
                _repoch > 0 or _rcount == 0)
        _coh35("repair_chain_count_epoch_"
               "coherence_trust", _chain_state)
        # Raw presence, not info: info markers
        # downgrade to None unkeyed (witness20),
        # which must not manufacture missing.
        _markers = type(status) is dict and all(
            _k in status for _k in (
                "append_witness_migration_at_seq",
                "append_witness_checkpoint_entries",
                "append_witness_domain",
                "append_witness_domain_at_seq",
                "append_receipt",
                "append_receipt_at_seq",
                "append_receipt_domain",
                "append_receipt_writes",
                "append_receipt_chain",
                "append_receipt_writes_anchored",
                "append_receipt_head_hash",
                "receipt_rollback_window",
                "append_receipt_anchored_lag",
                "legacy_prefix_bound_entries",
                "legacy_loc",
                "append_witness_log_entries",
                "append_witness_checkpoint_exact",
                "pre7_rotation_due",
                "pre7_pruned_tombstone_keys"))
        _marker_keys = (
            "append_witness_migration_at_seq",
            "append_witness_checkpoint_entries",
            "append_witness_domain",
            "append_witness_domain_at_seq",
            "append_receipt",
            "append_receipt_at_seq",
            "append_receipt_domain",
            "append_receipt_writes",
            "append_receipt_chain",
            "append_receipt_writes_anchored",
            "append_receipt_head_hash",
            "receipt_rollback_window",
            "append_receipt_anchored_lag",
            "legacy_prefix_bound_entries",
            "legacy_loc",
            "append_witness_log_entries",
            "append_witness_checkpoint_exact",
            "pre7_rotation_due",
            "pre7_pruned_tombstone_keys")
        if type(_markers) is not bool or \
                type(status) is not dict:
            _mk_state = None
        elif not _markers:
            # Absent marker keys: missing named,
            # never coherent-dressed.
            _mk_state = None
        else:
            # Present means keys exist; coherence
            # additionally requires producer-typed
            # values, junk values under present
            # keys name incoherent.
            _mk_state = bool(
                all(_k in status
                    for _k in _marker_keys)
                and (_raw(
                    "append_witness_migration_"
                    "at_seq") is None or _int(_raw(
                        "append_witness_migration_"
                        "at_seq")))
                and _int(_raw(
                    "append_witness_checkpoint_"
                    "entries"))
                and _domain_ok(_raw(
                    "append_witness_domain"))
                and (_raw(
                    "append_witness_domain_"
                    "at_seq") is None or _int(_raw(
                        "append_witness_domain_"
                        "at_seq")))
                and type(_raw("append_receipt"))
                    is str
                and _raw("append_receipt")
                    in _RECEIPT_VALUES
                and (_raw("append_receipt_at_seq")
                     is None or _int(_raw(
                         "append_receipt_at_seq")))
                and _domain_ok(_raw(
                    "append_receipt_domain"))
                and (_raw("append_receipt_writes")
                     is None or _int(
                         _raw(
                             "append_receipt_writes"),
                         1))
                and type(_raw("append_receipt_chain"))
                    is str
                and (_raw("append_receipt_chain") in (
                    "unconfigured_named_owed",
                    "legacy_v1_migration_named")
                     or _sha(_raw(
                         "append_receipt_chain")))
                and (_raw(
                    "append_receipt_writes_"
                    "anchored") is not None
                     and _int(_raw(
                         "append_receipt_writes_"
                         "anchored")))
                and (_raw("append_receipt_head_hash")
                     is None or _sha(_raw(
                         "append_receipt_head_"
                         "hash")))
                and type(_raw(
                    "receipt_rollback_window")) is str
                and _raw("receipt_rollback_window")
                    == ("anchored_writes_head_in_"
                        "state_anchor_coordinated_"
                        "restore_incl_receipt_and_"
                        "pre_anchor_migration_"
                        "rollback_named_not_closed")
                and (_raw(
                    "append_receipt_anchored_lag")
                     is None or _int(_raw(
                         "append_receipt_anchored_"
                         "lag")))
                and _int(_raw(
                    "legacy_prefix_bound_entries"))
                and type(_raw("legacy_loc")) is str
                and _raw("legacy_loc") in (
                    "loc_unproven_named_bound_"
                    "prefix_only", "no_legacy_prefix")
                and (_raw(
                    "append_witness_log_entries")
                     is None or _int(_raw(
                         "append_witness_log_"
                         "entries")))
                and type(_raw(
                    "append_witness_checkpoint_"
                    "exact")) is bool
                and type(_raw("pre7_rotation_due"))
                    is bool
                and type(_raw(
                    "pre7_pruned_tombstone_keys"))
                    is str
                and _raw(
                    "pre7_pruned_tombstone_keys")
                    in ("underivable_named",
                        "none_or_searchable"))
        _coh35("markers_present_values_"
               "coherence_trust", _mk_state)

    def _finalize36():
        def _coh36(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        def _names_ok(_v):
            # _valid_name_hashes sorts/sets before
            # element checks; raw nested/mixed
            # junk must name, never crash.
            return type(_v) is list and \
                0 < len(_v) <= 512 and all(
                    _sha(_x) for _x in _v) and \
                _v == sorted(set(_v))
        _seq = _raw("seq")
        _seq_ok = _int(_seq)
        _seen = _raw("seen_txids")
        _seen_ok = type(_seen) is list and all(
            _sha(_x) for _x in _seen)
        if not _has("seq", "seen_txids") \
                or not _seq_ok or not _seen_ok:
            _sc_state = None
        else:
            # Each kept entry is a distinct
            # publish, hard cap 4096. Legacy
            # /1-/2 state loads seq 0 with kept
            # seen and the offset never heals
            # (+1 seq/+1 seen), so seen may
            # exceed seq producer-genuinely;
            # cap/uniqueness are the relation.
            _sc_state = bool(
                len(_seen) <= _SEEN_HARD_CAP
                and len(set(_seen)) == len(_seen))
        _coh36("seen_count_seq_coherence_trust",
               _sc_state)
        _names = _raw("seen_name_hashes")
        if not _has("seen_txids",
                    "seen_name_hashes") \
                or not _seen_ok \
                or type(_names) is not list:
            _sn_state = None
        else:
            _sn_state = bool(
                len(_names) == len(_seen)
                and all(
                    _n is None
                    or _names_ok(_n)
                    for _n in _names))
        _coh36("seen_names_length_coherence_"
               "trust", _sn_state)
        _segs = _raw("pruned_segments")
        _segs_list = type(_segs) is list
        _upto = 0
        _counts_ok = _segs_list and len(_segs) <= 64
        if _counts_ok:
            _prev = 0
            for _seg in _segs:
                if type(_seg) is not dict \
                        or not _int(
                            _seg.get("upto_seq"), 1) \
                        or not _int(
                            _seg.get("count"), 1) \
                        or not _prev < _seg[
                            "upto_seq"] \
                        or _seg["count"] != _seg[
                            "upto_seq"] - _prev:
                    _counts_ok = False
                    break
                _prev = _seg["upto_seq"]
            _upto = _prev
        if not _has("seq", "pruned_segments") \
                or not _seq_ok or not _segs_list:
            _pc_state = None
        else:
            _pc_state = bool(
                _counts_ok and _upto <= _seq)
        _coh36("pruned_counts_seq_coherence_"
               "trust", _pc_state)
        if not _has("seq", "seen_txids",
                    "pruned_segments") \
                or not _seq_ok or not _seen_ok \
                or not _segs_list:
            _pp_state = None
        else:
            # Pruned entries and kept seen
            # partition distinct txids: no
            # overlap, no duplicates within or
            # across segments (legacy offset
            # breaks upto+seen<=seq arithmetic,
            # disjointness does not). Segments
            # without entries name via shape.
            _entry_txids = []
            _entries_ok = True
            for _seg in _segs:
                if type(_seg) is not dict:
                    _entries_ok = False
                    break
                _entries = _seg.get("entries")
                if _entries is None:
                    continue
                if type(_entries) is not list or \
                        not all(
                            type(_e) is dict
                            and _sha(_e.get(
                                "txid_sha256"))
                            for _e in _entries):
                    _entries_ok = False
                    break
                _entry_txids += [
                    _e["txid_sha256"]
                    for _e in _entries]
            _pp_state = bool(
                _counts_ok and _upto <= _seq
                and _entries_ok
                and len(set(_entry_txids))
                == len(_entry_txids)
                and not set(_entry_txids)
                & set(_seen))
        _coh36("pruned_seen_partition_"
               "coherence_trust", _pp_state)
        if not _has("pruned_segments") \
                or not _segs_list:
            _eh_state = None
        else:
            _eh_state = True
            _seg_key_sets = (
                {"upto_seq", "head", "count",
                 "name_hashes", "commit"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "entries"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "entries", "txid_bloom"},
                {"upto_seq", "head", "count",
                 "name_hashes", "commit", "heads",
                 "txid_bloom"})
            for _seg in _segs:
                if type(_seg) is not dict \
                        or not all(
                            type(_k) is str
                            for _k in _seg) \
                        or set(_seg) not in \
                        _seg_key_sets \
                        or not _int(
                            _seg.get("count"), 1) \
                        or not _sha(
                            _seg.get("commit")) \
                        or not (
                            _seg.get("head") is None
                            or _sha(_seg.get(
                                "head"))) \
                        or not (
                            _seg.get("name_hashes")
                            is None
                            or _names_ok(
                                _seg.get(
                                    "name_hashes"))):
                    _eh_state = False
                    break
                _entries = _seg.get("entries")
                if "entries" in _seg and \
                        _entries is None:
                    _eh_state = False
                    break
                if _entries is not None and not (
                        type(_entries) is list
                        and len(_entries)
                        == _seg["count"]
                        and all(
                            type(_e) is dict
                            and all(
                                type(_k) is str
                                for _k in _e)
                            and set(_e) == {
                                "txid_sha256",
                                "name_hashes"}
                            and _sha(_e.get(
                                "txid_sha256"))
                            and (_e.get(
                                "name_hashes") is None
                                or _names_ok(
                                    _e.get(
                                        "name_hashes")))
                            for _e in _entries)):
                    _eh_state = False
                    break
                if type(_entries) is list and \
                        len(set(
                            _e["txid_sha256"]
                            for _e in _entries
                            if type(_e) is dict
                            and _sha(_e.get(
                                "txid_sha256")))) \
                        != len(_entries):
                    _eh_state = False
                    break
                if type(_entries) is list:
                    # Segment union is the sorted
                    # entry-name union, None when
                    # any entry names owed, union
                    # empty, or over 512.
                    _union = set()
                    _union_ok = True
                    for _e in _entries:
                        if not _names_ok(
                                _e.get("name_hashes")):
                            _union_ok = False
                            break
                        _union |= set(
                            _e["name_hashes"])
                        if len(_union) > 512:
                            _union_ok = False
                            break
                    _expected = sorted(_union) \
                        if _union_ok and _union \
                        else None
                    if _seg.get("name_hashes") \
                            != _expected:
                        _eh_state = False
                        break
                _heads = _seg.get("heads")
                if _heads is not None and not (
                        type(_heads) is list
                        and len(_heads)
                        == _seg["count"]
                        and all(_sha(_h)
                                for _h in _heads)
                        and len(set(_heads))
                        == len(_heads)
                        and (_seg.get("head")
                             is None
                             or _heads[-1]
                             == _seg["head"])):
                    _eh_state = False
                    break
                _bloom = _seg.get("txid_bloom")
                if "txid_bloom" in _seg and \
                        _bloom is None:
                    _eh_state = False
                    break
                if _bloom is not None and not (
                        type(_bloom) is str
                        and len(_bloom)
                        == _BLOOM_BITS // 4
                        and all(
                            _c in "0123456789abcdef"
                            for _c in _bloom)):
                    _eh_state = False
                    break
        _coh36("pruned_segment_entries_heads_"
               "coherence_trust", _eh_state)
        _est = _raw("pruned_bloom_fp_estimate")
        if not _has("pruned_segments",
                    "pruned_bloom_fp_estimate") \
                or not _segs_list \
                or not (_est is None
                        or type(_est) is float):
            _be_state = None
        else:
            # Recompute producer estimate from
            # raw segment popcounts, bloom-only
            # segments only (entries-complete
            # answer exact, excluded).
            _survive = 1.0
            _any = False
            for _seg in _segs:
                if type(_seg) is not dict:
                    continue
                _bloom = _seg.get("txid_bloom")
                if type(_bloom) is not str:
                    continue
                _entries = _seg.get("entries")
                if type(_entries) is list \
                        and _int(_seg.get("count")) \
                        and len(_entries) >= _seg[
                            "count"]:
                    continue
                if len(_bloom) != _BLOOM_BITS // 4 \
                        or not all(
                            _c in "0123456789abcdef"
                            for _c in _bloom):
                    continue
                _bits = bin(int(
                    _bloom, 16)).count("1")
                _any = True
                _survive *= 1.0 - (
                    _bits / _BLOOM_BITS) ** _BLOOM_K
            if not _any:
                _be_state = _est is None
            else:
                _be_state = bool(
                    type(_est) is float
                    and 0.0 <= _est <= 1.0
                    and abs(_est - (1.0 - _survive))
                    <= 1e-12)
        _coh36("bloom_estimate_segments_"
               "coherence_trust", _be_state)
        _head = _raw("head")
        _auth = _raw("state_auth")
        _auth_ok = type(_auth) is str and _auth in (
            "hmac-sha256",
            "hmac-sha256+legacy_fields_"
            "unauthenticated",
            "authenticated_unverified_override",
            "unauthenticated_downgrade_override",
            "unauthenticated_no_key",
            "hmac-sha256+state-transplant-"
            "override",
            "hmac-sha256+legacy_fields_"
            "unauthenticated+state-transplant-"
            "override",
            "authenticated_unverified_override"
            "+state-transplant-override",
            "unauthenticated_downgrade_override"
            "+state-transplant-override",
            "unauthenticated_no_key"
            "+state-transplant-override")
        if not _has("seq", "head", "state_auth") \
                or not _seq_ok \
                or not (_head is None
                        or type(_head) is str) \
                or not (_auth is None
                        or type(_auth) is str):
            _sh_state = None
        elif _seq == 0:
            # No state: both owed. Seq-0 state:
            # genesis head + auth both present.
            _sh_state = bool(
                (_head is None and _auth is None)
                or (_sha(_head) and _auth_ok))
        else:
            _sh_state = bool(
                _sha(_head) and _auth_ok)
        _coh36("seq_head_auth_coherence_trust",
               _sh_state)
        _alarms = _raw("alarms")
        _blocked = _raw("blocked")
        if not _has("alarms", "blocked") \
                or type(_alarms) is not list:
            _ab_state = None
        else:
            # Blocked non-None voids above; a
            # coherent unblocked status carries
            # producer alarm tokens only
            # (anchor_alarms + extra alarms).
            _alarm_ok = _ALARM_TOKENS + (
                "anchor_mode_missing",
                "anchor_mode_unknown",
                "journal_present", "anchor_refused",
                "anchor_unreadable",
                "reader_lock_missing",
                "unauthenticated_anchor_fork_named",
                "pre_rotation_predecessor_verified",
                "repair_epoch_blocked")
            # Duplicates only where an extra
            # alarm can repeat a mode token.
            _dup_ok = (
                "append_witness_unconfigured_"
                "after_seen",
                "append_witness_migration_"
                "unverified",
                "append_witness_behind_heal_owed",
                "append_witness_unauthenticated")
            _ab_state = bool(
                _blocked is None
                and len(_alarms) <= 40
                and all(type(_a) is str
                        and _a in _alarm_ok
                        and _alarms.count(_a) <= (
                            2 if _a in _dup_ok
                            else 1)
                        for _a in _alarms))
        _coh36("alarms_blocked_coherence_trust",
               _ab_state)

    # Witness37: coherence covered thirty-eight
    # relations only; anchor mode vs scope/alarms,
    # generation auth vs window, coordinated
    # replay vs append witness, placement stamps
    # vs seq, witness migration segment vs stamp,
    # receipt vs witness pairing and status shape
    # vs generation keys were per-field only.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent (producer-
    # invalid inputs name missing_or_junk,
    # producer-valid but mismatched inputs name
    # incoherent); junk/blocked (incl. falsy)
    # void all eight. Display only; gates,
    # refusal order and alarms unchanged.
    def _finalize37():
        def _coh37(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _mode = _raw("anchor_mode")
        _mode_ok37 = _mode_ok(_mode)
        _scope37 = _raw("restore_scope")
        if not _has("anchor_mode",
                    "restore_scope") \
                or not _mode_ok37 \
                or type(_scope37) is not str \
                or _scope37 not in _scope_values:
            _ms_state = None
        else:
            # Producer scope is _restore_scope
            # (mode), except the read-time
            # configured-sibling geometry
            # downgrade of a clean operator
            # external scope (anchor_status).
            # That downgrade requires no witness
            # dir resolved in the same call, so
            # it never fires beside a witness
            # segment (a retained migrated-at
            # stamp alone proves no current
            # witness dir). Mode None is
            # producer shape only in blocked
            # docs (void above), so grammar-
            # valid mode is owed here.
            _expected_scope = _restore_scope(
                _mode)
            _wit_segs37 = [
                _s for _s in _mode.split("+")
                if _s.startswith("witness_")
                and not _s.startswith(
                    "witness_migrated_at_seq_")]
            _ms_state = bool(
                _scope37 == _expected_scope
                or (_scope37 == (
                    "configured_sibling_parent_"
                    "restore_unprotected")
                    and not _wit_segs37
                    and _expected_scope in (
                        "operator_configured_"
                        "external",
                        "operator_configured_"
                        "external_post_migration")))
        _coh37("anchor_mode_scope_coherence_"
               "trust", _ms_state)
        _alarms37 = _raw("alarms")
        _wit37a = _raw("append_witness")
        if not _has("anchor_mode", "alarms",
                    "append_witness") \
                or not _mode_ok37 \
                or type(_alarms37) is not list \
                or type(_wit37a) is not str \
                or _wit37a not in _APPEND_VALUES:
            _ma_state = None
        elif not all(type(_a) is str
                     for _a in _alarms37):
            _ma_state = False
        else:
            # Producer alarms are anchor_alarms
            # (mode) in token order, then extras
            # (anchor_status): per-anchor epoch
            # extras (fork/pre-rotation, at most
            # one per anchor, four anchors max,
            # any interleave), then at most one
            # append extra, last, exactly the
            # token the append witness value
            # maps to. Blocked/repair extras
            # ride only blocked docs (void
            # above), never an unblocked status.
            _base37 = anchor_alarms(_mode)
            _extras37 = _alarms37[len(_base37):]
            _epoch37 = (
                "unauthenticated_anchor_fork_"
                "named",
                "pre_rotation_predecessor_"
                "verified")
            _append_alarm37 = {
                "unconfigured_after_seen_named":
                    "append_witness_unconfigured_"
                    "after_seen",
                "configured_migration_"
                "unverified":
                    "append_witness_migration_"
                    "unverified",
                "configured_behind_heal_owed":
                    "append_witness_behind_heal_"
                    "owed",
                "configured_current_"
                "unauthenticated_named":
                    "append_witness_"
                    "unauthenticated"}.get(_wit37a)
            _epoch_extras37 = [
                _a for _a in _extras37
                if _a in _epoch37]
            _append_extras37 = [
                _a for _a in _extras37
                if _a not in _epoch37]
            _ma_state = bool(
                _alarms37[:len(_base37)]
                == _base37
                and _wit37a != "configured_blocked"
                and len(_epoch_extras37) <= 4
                and _append_extras37 == (
                    [_append_alarm37]
                    if _append_alarm37 else [])
                and _extras37 == (
                    _epoch_extras37
                    + _append_extras37))
        _coh37("anchor_mode_alarms_coherence_"
               "trust", _ma_state)
        _gauth = _raw("status_generation_auth")
        _gwin = _raw("status_generation_window")
        _gen_pairs = (
            ("hmac-sha256",
             "hmac_key_holder_authenticity_"
             "unkeyed_recompute_forgery_named"),
            ("junk_key_refused_generation_"
             "never_verifies",
             "junk_key_blocked_generation_"
             "named_never_verifies"),
            ("unkeyed_consistency_named_not_"
             "authenticity",
             "field_binding_consistency_"
             "recompute_forgery_named_not_"
             "authenticity"))
        if not _has("status_generation_auth",
                    "status_generation_window") \
                or type(_gauth) is not str \
                or type(_gwin) is not str \
                or _gauth not in tuple(
                    _p[0] for _p in _gen_pairs) \
                or _gwin not in tuple(
                    _p[1] for _p in _gen_pairs):
            _gw_state = None
        else:
            # _status_doc emits exactly one of
            # the keyed/junk/unkeyed pairs; a
            # crossed pair never verifies and
            # names incoherent, never coherent.
            _gw_state = (_gauth, _gwin) in \
                _gen_pairs
        _coh37("status_generation_auth_window_"
               "coherence_trust", _gw_state)
        _wit37 = _raw("append_witness")
        _coord = _raw(
            "coordinated_snapshot_replay")
        _coord_values = (
            "append_witness_configured_current_"
            "keyed_snapshot_replay_refused",
            "append_witness_configured_"
            "unauthenticated_named_not_proof",
            "named_not_closed_external_append_"
            "only_witness_owed")
        if not _has("append_witness",
                    "coordinated_snapshot_replay",
                    "blocked") \
                or type(_wit37) is not str \
                or _wit37 not in _APPEND_VALUES \
                or type(_coord) is not str \
                or _coord not in _coord_values:
            _cs_state = None
        else:
            # Exact _status_doc formula: only
            # exact keyed-current (unblocked;
            # blocked voids above) refuses
            # replay and only exact
            # unauthenticated-current names
            # unauthenticated; shared-writable
            # keyed falls to named_not_closed.
            # A blocked witness always blocks
            # the status (anchor_status sets
            # the epoch refusal), so it never
            # rides an unblocked doc.
            if _wit37 == "configured_blocked":
                _want_coord = None
            elif _wit37 == \
                    "configured_current_keyed" \
                    and _raw("blocked") is None:
                _want_coord = _coord_values[0]
            elif _wit37 == (
                    "configured_current_"
                    "unauthenticated_named"):
                _want_coord = _coord_values[1]
            else:
                _want_coord = _coord_values[2]
            _cs_state = _coord == _want_coord
        _coh37("coordinated_snapshot_append_"
               "coherence_trust", _cs_state)
        _place37 = _raw(
            "restore_ancestor_placement")
        _pstamp = _raw(
            "ancestor_placement_at_seq")
        _pweak = _raw(
            "ancestor_placement_weakened_at_seq")
        _seq37 = _raw("seq")
        if not _has(
                "restore_ancestor_placement",
                "ancestor_placement_at_seq",
                "ancestor_placement_weakened_"
                "at_seq", "seq") \
                or type(_place37) is not str \
                or _place37 not in (
                    "earned_separate_mount_"
                    "domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope",
                    "unverified") \
                or not _int(_seq37) \
                or not (_pstamp is None
                        or _int(_pstamp)) \
                or not (_pweak is None
                        or _int(_pweak)):
            _ps_state = None
        elif _place37 == \
                "earned_separate_mount_domain":
            # Earned placement is produced only
            # with a stamp at-or-before seq
            # not weakened at-or-after it
            # (_ancestor_placement_detail).
            _ps_state = bool(
                _int(_pstamp)
                and _pstamp <= _seq37
                and (_pweak is None
                     or _pweak < _pstamp))
        else:
            # Status stamps are the state
            # stamps (_status_doc); state and
            # anchor validation both require
            # 0 <= stamp/weakened <= seq, and
            # anchor_status never adopts an
            # anchor stamp, so a stamp ahead
            # of seq blocks on load (void
            # above), never rides unblocked.
            _ps_state = bool(
                (_pstamp is None
                 or _pstamp <= _seq37)
                and (_pweak is None
                     or _pweak <= _seq37))
        _coh37("ancestor_placement_stamp_seq_"
               "coherence_trust", _ps_state)
        _wmig37 = _raw(
            "witness_migration_at_seq")
        if not _has("anchor_mode",
                    "witness_migration_at_seq") \
                or not _mode_ok37 \
                or not (_wmig37 is None
                        or _int(_wmig37)):
            _wm37_state = None
        else:
            # Mode segment number is the max
            # of state/anchor migration stamps
            # (anchor stamp may exceed the
            # status stamp, and may exist with
            # state absent), omitted only when
            # witness_migration_unverified is
            # a segment. A stamp with neither
            # segment names incoherent. The
            # segment is a canonical f-string
            # int (no leading zeros) and each
            # migration segment rides at most
            # once.
            _segs37 = _mode.split("+")
            _mig_segs = [
                _s for _s in _segs37
                if _s.startswith(
                    "witness_migrated_at_seq_")]
            if len(_mig_segs) > 1 or _segs37.count(
                    "witness_migration_"
                    "unverified") > 1:
                _wm37_state = False
            elif _mig_segs:
                _mig_digits = _mig_segs[0][len(
                    "witness_migrated_at_seq_"):]
                _mig_n = int(_mig_digits) \
                    if _mig_digits == "0" or not \
                    _mig_digits.startswith("0") \
                    else -1
                _wm37_state = bool(
                    _mig_n >= 0
                    and "witness_migration_"
                    "unverified" not in _segs37
                    and (_wmig37 is None
                         or _wmig37 <= _mig_n))
            else:
                _wm37_state = bool(
                    _wmig37 is None
                    or "witness_migration_"
                    "unverified" in _segs37)
        _coh37("witness_migration_mode_stamp_"
               "coherence_trust", _wm37_state)
        _rec37 = _raw("append_receipt")
        if not _has("append_receipt",
                    "append_witness") \
                or type(_rec37) is not str \
                or _rec37 not in _RECEIPT_VALUES \
                or type(_wit37) is not str \
                or _wit37 not in _APPEND_VALUES:
            _rw37_state = None
        else:
            # Exact _append_witness_value
            # matrix. Unconfigured log: the
            # receipt check never runs, owed
            # only. Receipt refusal forces a
            # blocked witness (and a blocked
            # status, void above), so blocked
            # on either side never rides
            # unblocked. The receipt check
            # runs before the tail check, so
            # genesis/migration/behind witness
            # (state-present seq0 genesis
            # included) pair with any
            # non-blocked receipt. A current
            # tail forces witness behind/
            # migration when the receipt is
            # behind/migration, so current
            # witness pairs only with owed or
            # same-auth current receipt
            # (keyed/shared cross by path
            # geometry; keyed/unauthenticated
            # never cross, same derived key).
            _owed37 = ("unconfigured_named_owed",)
            _keyed37 = (
                "configured_current_keyed",
                "configured_current_keyed_"
                "shared_writable_named")
            _unauth37 = (
                "configured_current_"
                "unauthenticated_named",)
            _nonblocked37 = tuple(
                _v for _v in _RECEIPT_VALUES
                if _v != "configured_blocked")
            _rw37_state = _rec37 in {
                "unconfigured_named_owed":
                    _owed37,
                "unconfigured_after_seen_named":
                    _owed37,
                "configured_genesis_"
                "unverified": _nonblocked37,
                "configured_migration_"
                "unverified": _nonblocked37,
                "configured_behind_heal_owed":
                    _nonblocked37,
                "configured_current_keyed":
                    _owed37 + _keyed37,
                "configured_current_keyed_"
                "shared_writable_named":
                    _owed37 + _keyed37,
                "configured_current_"
                "unauthenticated_named":
                    _owed37 + _unauth37,
                "configured_blocked": (),
            }[_wit37]
        _coh37("append_receipt_witness_"
               "coherence_trust", _rw37_state)
        if type(status) is not dict:
            _shape_state = None
        elif not all(type(_k) is str
                     for _k in status):
            _shape_state = False
        else:
            # _status_doc emits exactly the
            # generation key set plus the
            # generation itself; absent keys
            # name missing, extra injected
            # keys name incoherent.
            _want_keys = set(
                _STATUS_GENERATION_KEYS) | {
                    "status_generation"}
            if not _want_keys <= set(status):
                _shape_state = None
            else:
                _shape_state = \
                    set(status) == _want_keys
        _coh37("status_shape_generation_keys_"
               "coherence_trust", _shape_state)

    # Witness38: coherence covered forty-six
    # relations only; window conjunction,
    # receipt migration window vs anchored,
    # append/receipt domain geometry, state
    # auth vs generation, and pre7/repair-
    # legacy/segment-replay/legacy-schema mode
    # segments vs their fields were per-field
    # only. Name eight coherence trusts on
    # every return. Raw status producer values
    # are inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize38():
        def _coh38(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _win = (
            ("identical_copy_window",
             "same_inode_same_tick_identical_"
             "content_named_not_closed"),
            ("post_final_window",
             "swap_after_final_recheck_named_"
             "caller_window_not_closed"),
            ("receipt_rollback_window",
             "anchored_writes_head_in_state_"
             "anchor_coordinated_restore_incl_"
             "receipt_and_pre_anchor_migration_"
             "rollback_named_not_closed"))
        if not _has(*[_k for _k, _v in _win]) \
                or not all(type(_raw(_k)) is str
                           for _k, _v in _win):
            _win_state = None
        else:
            # _status_doc emits all three window
            # constants unconditionally; any
            # crossed/softened window naming
            # is forged, never coherent.
            _win_state = all(
                _raw(_k) == _v for _k, _v in _win)
        _coh38("window_conjunction_coherence_"
               "trust", _win_state)
        _rec38 = _raw("append_receipt")
        _anch38 = _raw(
            "append_receipt_writes_anchored")
        _migwin38 = _raw(
            "append_receipt_migration_window")
        _seq38 = _raw("seq")
        _auth38 = _raw("state_auth")
        _migwin_values = (
            "pre_anchor_migration_receipt_"
            "rollback_named_until_first_"
            "anchored_publish_not_closed",
            "anchored_or_unconfigured_"
            "no_migration_window")
        if not _has(
                "append_receipt",
                "append_receipt_writes_anchored",
                "append_receipt_migration_window",
                "seq", "state_auth") \
                or type(_rec38) is not str \
                or _rec38 not in _RECEIPT_VALUES \
                or not _int(_anch38) \
                or type(_migwin38) is not str \
                or _migwin38 not in _migwin_values \
                or not _int(_seq38) \
                or not (_auth38 is None or (
                    type(_auth38) is str and
                    _auth38 in _state_auth_values)):
            _mw_state = None
        else:
            # _status_doc formula, adoption-
            # aware (breaker): pre-anchor
            # window owed at anchored zero
            # with configured receipt or state-
            # absent genesis; unconfigured
            # receipt on present state names
            # no window.
            _genesis38 = (
                _seq38 == 0 and _auth38 is None)
            if _rec38 == "unconfigured_named_owed":
                _mw_state = _migwin38 == (
                    _migwin_values[0] if (
                        _genesis38 and _anch38 == 0)
                    else _migwin_values[1])
            elif _anch38 == 0:
                _mw_state = _migwin38 == \
                    _migwin_values[0]
            else:
                # Receipt adoption: window reads
                # pre-adoption persisted writes,
                # anchored field post-adoption,
                # so pre-anchor window beside
                # anchored>=1 is producer shape.
                _mw_state = True
        _coh38("receipt_migration_window_anchor_"
               "coherence_trust", _mw_state)
        _wit38 = _raw("append_witness")
        _wdom38 = _raw("append_witness_domain")
        _rdom38 = _raw("append_receipt_domain")
        if not _has("append_witness",
                    "append_witness_domain",
                    "append_receipt",
                    "append_receipt_domain",
                    "seq", "state_auth") \
                or type(_wit38) is not str \
                or _wit38 not in _APPEND_VALUES \
                or type(_rec38) is not str \
                or _rec38 not in _RECEIPT_VALUES \
                or not _domain_ok(_wdom38) \
                or not _domain_ok(_rdom38) \
                or not _int(_seq38) \
                or not (_auth38 is None or (
                    type(_auth38) is str and
                    _auth38 in _state_auth_values)):
            _dg_state = None
        elif _wit38 in (
                "unconfigured_named_owed",
                "unconfigured_after_seen_named") or (
                _wit38 in (
                    "configured_genesis_"
                    "unverified",
                    "configured_migration_"
                    "unverified")
                and _auth38 is None):
            # Receipt check runs only inside a
            # configured witness on present
            # state; unconfigured and state-
            # absent genesis/migration (legacy
            # log) read receipt and both
            # domains owed. Present-state
            # genesis/migration runs the
            # receipt check and geometry.
            _dg_state = bool(
                _rec38 == "unconfigured_named_owed"
                and _wdom38 ==
                "unconfigured_named_owed"
                and _rdom38 ==
                "unconfigured_named_owed"
                and (_auth38 is not None
                     or _seq38 == 0))
        elif _wit38 == "configured_blocked" \
                or _rec38 == "configured_blocked":
            # Blocked on either side blocks the
            # status (void above); never rides
            # an unblocked doc.
            _dg_state = False
        else:
            # Configured witness domain is read-
            # time geometry (earned/disclosure,
            # never same-as-log/junk/unconfig-
            # ured); receipt domain likewise,
            # plus same-domain-as-log only
            # beside a configured log, and owed
            # exactly when receipt is owed.
            _geo38 = lambda _d: bool(
                _d.startswith(
                    "earned_separate_mount_domain")
                or (_d.startswith("disclosure_")
                    and _d not in (
                        "disclosure_junk_path_"
                        "named",
                        "disclosure_junk_path_"
                        "named_not_proof")))
            _dg_state = bool(
                _geo38(_wdom38)
                and _wdom38 != (
                    "disclosure_same_domain_as_"
                    "log_named_not_proof")
                and ((_rec38 ==
                      "unconfigured_named_owed")
                     == (_rdom38 ==
                         "unconfigured_named_"
                         "owed"))
                and (_rec38 ==
                     "unconfigured_named_owed"
                     or _geo38(_rdom38)))
        _coh38("append_receipt_domain_geometry_"
               "coherence_trust", _dg_state)
        _gen38 = _raw("status_generation_auth")
        _gen_values38 = (
            "hmac-sha256",
            "junk_key_refused_generation_"
            "never_verifies",
            "unkeyed_consistency_named_not_"
            "authenticity")
        if not _has("status_generation_auth",
                    "seq", "state_auth") \
                or type(_gen38) is not str \
                or _gen38 not in _gen_values38 \
                or not _int(_seq38) \
                or not (_auth38 is None or (
                    type(_auth38) is str and
                    _auth38 in _state_auth_values)):
            _sa_state = None
        elif _auth38 is None:
            # State-absent genesis only.
            _sa_state = _seq38 == 0
        elif _gen38 == "hmac-sha256":
            # Key present: unauthenticated state
            # loads only as downgrade override,
            # never no_key.
            _sa_state = not _auth38.startswith(
                "unauthenticated_no_key")
        elif _gen38 == _gen_values38[2]:
            # No key: downgrade override (key-
            # present shape) never rides; hmac
            # state loads only unverified
            # override.
            _sa_state = bool(
                _auth38.startswith(
                    "unauthenticated_no_key")
                or _auth38.startswith(
                    "authenticated_unverified_"
                    "override"))
        else:
            # Junk key generation rides only
            # blocked docs (void above);
            # unblocked junk-gen is forged.
            _sa_state = False
        _coh38("state_auth_generation_coherence_"
               "trust", _sa_state)
        _mode38 = _raw("anchor_mode")
        _mode_ok38 = _mode_ok(_mode38)
        _segs38 = _mode38.split("+") \
            if _mode_ok38 else []
        _due38 = _raw("pre7_rotation_due")
        if not _has("anchor_mode",
                    "pre7_rotation_due") \
                or not _mode_ok38 \
                or type(_due38) is not bool:
            _p7_state = None
        else:
            # Segment from state/anchor marker;
            # anchor-only marker on unkeyed
            # anchors never unions into state
            # (breaker), so segment beside
            # due False is producer shape, and
            # due beside no segment is anchor
            # union after mode. Only duplicate
            # segments name incoherent.
            _p7_segs = _segs38.count(
                "pre7_pruned_keys_underivable_"
                "named")
            _p7_state = _p7_segs <= 1
        _coh38("pre7_mode_segment_due_coherence_"
               "trust", _p7_state)
        _chain38 = _raw("repair_chain")
        _chain_values38 = (
            "legacy_base_unverified_named",
            "recomputed_current_epoch",
            "genesis_or_epoch_base")
        if not _has("anchor_mode",
                    "repair_chain") \
                or not _mode_ok38 \
                or type(_chain38) is not str \
                or _chain38 not in _chain_values38:
            _rl_state = None
        else:
            # Anchor-only marker on unkeyed
            # anchors never unions into state
            # (breaker), so segment beside
            # non-legacy chain is producer
            # shape; legacy chain alone may be
            # epoch0 base count. Only duplicate
            # segments name incoherent.
            _rl_segs = _segs38.count(
                "repair_legacy_base_unverified_"
                "named")
            _rl_state = _rl_segs <= 1
        _coh38("repair_legacy_mode_segment_chain_"
               "coherence_trust", _rl_state)
        _pruned38 = _raw("pruned_segments")
        if not _has("anchor_mode",
                    "pruned_segments") \
                or not _mode_ok38 \
                or type(_pruned38) is not list \
                or not all(type(_s) is dict
                           for _s in _pruned38):
            _sr_state = None
        else:
            # Exact _check_anchor condition on
            # present state; absent state has
            # no segments and no segment.
            _missing38 = any(
                type(_s.get("entries")) is not list
                and type(_s.get("txid_bloom"))
                is not str for _s in _pruned38)
            _sr_segs = _segs38.count(
                "segment_replay_proof_missing")
            _sr_state = bool(
                _sr_segs <= 1
                and (_sr_segs == 1) == _missing38)
        _coh38("segment_replay_mode_segments_"
               "coherence_trust", _sr_state)
        if not _has("anchor_mode", "seq",
                    "state_auth") \
                or not _mode_ok38 \
                or not _int(_seq38) \
                or not (_auth38 is None or (
                    type(_auth38) is str and
                    _auth38 in _state_auth_values)):
            _ls_state = None
        else:
            # Legacy-schema segment only on
            # present state past seq0; hmac
            # legacy state names legacy-fields
            # unauthenticated, never plain
            # hmac-sha256.
            _ls_segs = _segs38.count(
                "legacy_schema_migration_"
                "unverified")
            _ls_state = bool(
                _ls_segs <= 1
                and (_ls_segs == 0 or (
                    _seq38 > 0
                    and _auth38 is not None
                    and _auth38 not in (
                        "hmac-sha256",
                        "hmac-sha256+state-"
                        "transplant-override")))
                and not (
                    _ls_segs == 0 and _seq38 > 0
                    and _auth38 is not None
                    and _auth38.startswith(
                        "hmac-sha256+legacy_fields_"
                        "unauthenticated")))
        _coh38("legacy_schema_mode_seq_auth_"
               "coherence_trust", _ls_state)

    # Witness39: coherence covered fifty-four
    # relations only; raw scope bound vs scope,
    # mode segment multiplicity/configuration,
    # receipt head vs chain/writes, append log
    # and receipt writes vs seq, and pruned head
    # vs seq boundary were per-field only. Name
    # eight coherence trusts on every return.
    # Raw status producer values are inputs;
    # fallback never manufactures coherence
    # from junk/absent; incoherent named;
    # evil-eq never crashes. Junk knobs/blocked
    # (incl. falsy) void all eight. Display
    # only; gates/refusal order unchanged.
    def _finalize39():
        def _coh39(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _scope39 = _raw("restore_scope")
        _bound39 = _raw("restore_scope_bound")
        if not _has("restore_scope",
                    "restore_scope_bound") \
                or type(_scope39) is not str \
                or _scope39 not in _scope_values \
                or type(_bound39) is not str:
            _sb39_state = None
        else:
            # _status_doc derives the raw bound
            # from the raw scope exactly; the
            # sibling downgrade scope maps to
            # the none bound by the same formula.
            _sb39_state = _bound39 == \
                _restore_scope_bound(_scope39)
        _coh39("scope_bound_raw_scope_coherence_"
               "trust", _sb39_state)
        _mode39 = _raw("anchor_mode")
        _mode_ok39 = _mode_ok(_mode39)
        _segs39 = _mode39.split("+") \
            if _mode_ok39 else []
        if not _has("anchor_mode") \
                or not _mode_ok39:
            _dup_state = None
        else:
            # Producer appends each where/source/
            # marker segment at most once (one
            # anchor per where, one source
            # suffix, one witness source, fixed
            # markers once); an exact repeat is
            # forged, never producer shape.
            _dup_state = len(set(_segs39)) == \
                len(_segs39)
        _coh39("mode_segment_duplicate_coherence_"
               "trust", _dup_state)
        if not _has("anchor_mode") \
                or not _mode_ok39:
            _wseg_state = None
        else:
            # A witness anchor segment is read
            # only from a configured witness
            # dir, whose source segment rides
            # the same mode; at most one of
            # each. Witness missing/genesis/
            # migration segments may ride with
            # or without the source segment
            # (genesis-unknown geometry), so
            # only anchored/heal witness
            # segments owe it.
            _wcfg = [_s for _s in _segs39
                     if _s.startswith(
                         "witness_configured_")]
            _wanch = [_s for _s in _segs39
                      if _s.startswith(
                          "witness_anchored[")
                      or _s.startswith(
                          "witness_heal_forward_")]
            _wseg_state = bool(
                len(_wcfg) <= 1
                and len(_wanch) <= 1
                and (not _wanch or _wcfg))
        _coh39("witness_segment_configuration_"
               "coherence_trust", _wseg_state)
        if not _has("anchor_mode") \
                or not _mode_ok39:
            _eseg_state = None
        else:
            # External anchor segments ride
            # only beside their source suffix
            # (configured or default sibling);
            # source suffix families are
            # mutually exclusive, at most one
            # segment each. The surviving
            # default-sibling-present anchor
            # is its own where segment.
            _ecfg = [_s for _s in _segs39
                     if _s.startswith(
                         "external_configured_")
                     and not _s.startswith(
                         "external_configured_"
                         "migration_")]
            _edef = [_s for _s in _segs39
                     if _s == (
                         "external_default_sibling")
                     or _s.startswith(
                         "external_default_"
                         "sibling_")
                     and not _s.startswith(
                         "external_default_"
                         "sibling_present")
                     and not _s.startswith(
                         "external_default_"
                         "sibling_migration_")]
            _eopt = [_s for _s in _segs39
                     if _s.startswith(
                         "external_optout_")
                     or _s.startswith(
                         "external_default_"
                         "unavailable_")]
            _eanch = [_s for _s in _segs39
                      if _s.startswith(
                          "external_anchored[")
                      or _s.startswith(
                          "external_heal_forward_")]
            _eseg_state = bool(
                len(_ecfg) <= 1
                and len(_edef) <= 1
                and len(_eopt) <= 1
                and len(_eanch) <= 1
                and sum(bool(_x) for _x in (
                    _ecfg, _edef, _eopt)) <= 1
                and (not _eanch
                     or _ecfg or _edef))
        _coh39("external_segment_configuration_"
               "coherence_trust", _eseg_state)
        _rec39 = _raw("append_receipt")
        _chain39 = _raw("append_receipt_chain")
        _rhead39 = _raw("append_receipt_head_hash")
        _rwrites39 = _raw("append_receipt_writes")
        _ranch39 = _raw(
            "append_receipt_writes_anchored")
        if not _has("append_receipt",
                    "append_receipt_chain",
                    "append_receipt_head_hash",
                    "append_receipt_writes",
                    "append_receipt_writes_"
                    "anchored") \
                or type(_rec39) is not str \
                or _rec39 not in _RECEIPT_VALUES \
                or type(_chain39) is not str \
                or not (_rhead39 is None
                        or _sha(_rhead39)) \
                or not (_rwrites39 is None
                        or _int(_rwrites39, 1)) \
                or not _int(_ranch39):
            _rh_state = None
        elif _sha(_chain39):
            # Chain is the current receipt hash;
            # head is the anchored receipt hash.
            # Anchored at the current writes
            # means head is that same receipt;
            # anchored behind it means an
            # earlier, different receipt;
            # anchored zero means no head yet.
            _rh_state = bool(
                _rwrites39 is not None
                and _ranch39 <= _rwrites39
                and ((_ranch39 == _rwrites39
                      and _rhead39 == _chain39)
                     or (0 < _ranch39
                         < _rwrites39
                         and _sha(_rhead39)
                         and _rhead39 != _chain39)
                     or (_ranch39 == 0
                         and _rhead39 is None)))
        elif _chain39 in (
                "unconfigured_named_owed",
                "legacy_v1_migration_named"):
            # No current chain hash: head is
            # retained anchored history only,
            # present exactly when anchored
            # writes exist (legacy migration
            # has anchored zero, head owed).
            _rh_state = bool(
                (_ranch39 > 0) == _sha(_rhead39)
                and (_chain39 !=
                     "legacy_v1_migration_named"
                     or _ranch39 == 0))
        else:
            _rh_state = False
        _coh39("receipt_head_chain_writes_"
               "coherence_trust", _rh_state)
        _wit39 = _raw("append_witness")
        _logn39 = _raw("append_witness_log_entries")
        _seq39 = _raw("seq")
        _legn39 = _raw(
            "legacy_prefix_bound_entries")
        if not _has("append_witness",
                    "append_witness_log_entries",
                    "seq",
                    "legacy_prefix_bound_"
                    "entries") \
                or type(_wit39) is not str \
                or _wit39 not in _APPEND_VALUES \
                or not (_logn39 is None
                        or _int(_logn39)) \
                or not _int(_seq39) \
                or not _int(_legn39):
            _log_state = None
        elif _wit39 in (
                "unconfigured_named_owed",
                "unconfigured_after_seen_named"):
            # No log read on these paths (the
            # checkpoint may be retained, the
            # log count is owed). Genesis
            # reads the log (empty or legacy
            # prefix) and falls to the bound.
            _log_state = _logn39 is None
        elif _wit39 == "configured_blocked":
            # Blocked witness blocks the status
            # (void above); never unblocked.
            _log_state = False
        elif _wit39 in (
                "configured_genesis_unverified",
                "configured_migration_unverified"):
            # State-absent genesis/migration
            # never sets the log count (breaker);
            # present-state genesis reads it.
            # Either way a read count covers
            # any bound legacy prefix.
            _log_state = bool(
                _logn39 is None
                or _logn39 >= _legn39)
        else:
            # No upper bound vs seq (breaker):
            # a shared append log counts every
            # dir's entries and repair-epoch
            # rotation appends without a
            # publish. A read count still
            # covers any bound legacy prefix.
            _log_state = bool(
                _logn39 is not None
                and _logn39 >= _legn39)
        _coh39("append_log_entries_seq_coherence_"
               "trust", _log_state)
        _epoch39 = _raw("repair_epoch")
        if not _has("append_receipt",
                    "append_receipt_writes",
                    "seq", "repair_epoch") \
                or type(_rec39) is not str \
                or _rec39 not in _RECEIPT_VALUES \
                or not (_rwrites39 is None
                        or _int(_rwrites39, 1)) \
                or not _int(_seq39) \
                or not _int(_epoch39):
            _rw39_state = None
        elif _rwrites39 is None:
            # Writes owed only on owed/migration/
            # legacy receipt paths.
            _rw39_state = _rec39 in (
                "unconfigured_named_owed",
                "configured_migration_unverified",
                "configured_current_keyed",
                "configured_current_keyed_"
                "shared_writable_named",
                "configured_current_"
                "unauthenticated_named",
                "configured_behind_heal_owed")
        elif _rec39 == "configured_blocked":
            _rw39_state = False
        else:
            # One receipt write per publish
            # plus genesis plus one per
            # repair-epoch rotation (breaker:
            # rotation rewrites the receipt
            # with no publish); adoption jumps
            # at most one past anchored, and
            # anchored writes are themselves
            # bounded likewise, so writes
            # never exceed seq+1+epoch on an
            # unblocked doc.
            _rw39_state = bool(
                _rec39 != "unconfigured_named_owed"
                and _rwrites39 <= _seq39 + 1
                + _epoch39)
        _coh39("receipt_writes_seq_coherence_"
               "trust", _rw39_state)
        _segs_p39 = _raw("pruned_segments")
        _head39 = _raw("head")
        _seen39 = _raw("seen_txids")
        if not _has("pruned_segments", "seq",
                    "head", "seen_txids") \
                or type(_segs_p39) is not list \
                or not _int(_seq39) \
                or not (_head39 is None
                        or _sha(_head39)) \
                or type(_seen39) is not list \
                or not all(_sha(_x)
                           for _x in _seen39):
            _pb_state = None
        elif not _segs_p39:
            _pb_state = True
        elif not all(
                type(_s) is dict
                and _int(_s.get("upto_seq"), 1)
                and (_s.get("head") is None
                     or _sha(_s.get("head")))
                for _s in _segs_p39):
            _pb_state = False
        else:
            # At the pruned boundary the state
            # head is the last segment head;
            # past it, later publishes are
            # kept seen (never all pruned
            # without a later segment).
            _last39 = _segs_p39[-1]
            _upto39 = _last39["upto_seq"]
            _pb_state = bool(
                _upto39 <= _seq39
                and (_seq39 != _upto39
                     or _last39.get("head")
                     is None
                     or _head39 == _last39["head"])
                and (_seq39 <= _upto39
                     or len(_seen39) > 0))
        _coh39("pruned_head_seq_boundary_"
               "coherence_trust", _pb_state)
    # Witness40: coherence covered sixty-two
    # relations only; checkpoint entries vs
    # seq/legacy/migration, repair keys vs
    # capacity, epoch anchor vs heads, head vs
    # seen/pruned, mode segment order, segment
    # and seen head chains, and bloom vs
    # segment entries were per-field only.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize40():
        def _coh40(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq40 = _raw("seq")
        _head40 = _raw("head")
        _wit40 = _raw("append_witness")
        _ck40 = _raw(
            "append_witness_checkpoint_entries")
        _mig40 = _raw(
            "append_witness_migration_at_seq")
        _leg40 = _raw("legacy_prefix_bound_entries")
        if not _has(
                "append_witness",
                "append_witness_checkpoint_entries",
                "append_witness_migration_at_seq",
                "legacy_prefix_bound_entries",
                "seq") \
                or type(_wit40) is not str \
                or _wit40 not in _APPEND_VALUES \
                or not _int(_ck40) \
                or not (_mig40 is None
                        or _int(_mig40)) \
                or not _int(_leg40) \
                or not _int(_seq40):
            _ck40_state = None
        elif _wit40 == "configured_blocked":
            _ck40_state = False
        elif _wit40.startswith(
                "configured_current"):
            # Whole-log checkpoint at the last
            # wired append covers the bound
            # legacy prefix plus at least the
            # genesis/migration tuple. No seq
            # bound (breaker): an unwired gap
            # (unconfigure, publish, same-log
            # rewire heal) advances seq with
            # no log entries and never
            # re-stamps migration, so wired
            # entries lag seq by the gap.
            _ck40_state = bool(
                _seq40 >= 1
                and _ck40 >= _leg40 + 1)
        elif _wit40 == \
                "configured_behind_heal_owed":
            # Retained checkpoint already
            # covered the legacy prefix when
            # it was written.
            _ck40_state = bool(
                _ck40 > 0 and _ck40 >= _leg40)
        elif _wit40 == \
                "configured_migration_unverified":
            # First wiring: checkpoint owed
            # (0) beside a bound legacy
            # prefix; rewiring retains a
            # checkpoint covering it.
            _ck40_state = bool(
                _ck40 == 0 or _ck40 >= _leg40)
        elif _wit40 == \
                "configured_genesis_unverified":
            _ck40_state = bool(
                _seq40 == 0 and _ck40 == 0
                and _leg40 == 0)
        elif _wit40 == \
                "unconfigured_after_seen_named":
            _ck40_state = bool(
                _ck40 > 0 and _ck40 >= _leg40)
        else:
            _ck40_state = bool(
                _ck40 == 0 and _leg40 == 0)
        _coh40("checkpoint_entries_seq_coherence_"
               "trust", _ck40_state)
        _keys40 = _raw("repair_keys_hash")
        _cap40 = _raw("repair_capacity_remaining")
        # sha256 of json [[], [], []]: the
        # producer keys hash of an empty key/
        # hash/tombstone set.
        _empty_keys40 = (
            "5ae1625b488b3935122d8dd627fe575"
            "b388a5aa360378fa4407aad08baaed1e2")
        if not _has("repair_keys_hash",
                    "repair_capacity_remaining",
                    "seq", "head") \
                or not (_keys40 is None
                        or _sha(_keys40)) \
                or not _int(_cap40) \
                or not _int(_seq40) \
                or not (_head40 is None
                        or _sha(_head40)):
            _kc_state = None
        elif _head40 is None:
            # State-absent genesis: keys owed,
            # capacity untouched.
            _kc_state = bool(
                _seq40 == 0 and _keys40 is None
                and _cap40 == _REPAIR_CAP)
        else:
            # Capacity is cap minus epoch-local
            # repairs/keys/tombstones (anchor
            # union included in both fields);
            # full capacity exactly when the
            # hashed key/hash/tombstone set
            # is empty.
            _kc_state = bool(
                _cap40 <= _REPAIR_CAP
                and _sha(_keys40)
                and ((_cap40 == _REPAIR_CAP)
                     == (_keys40
                         == _empty_keys40)))
        _coh40("repair_keys_capacity_coherence_"
               "trust", _kc_state)
        _epoch40 = _raw("repair_epoch")
        _eanch40 = _raw("repair_epoch_anchor")
        _rhead40 = _raw("repair_head")
        _rdig40 = _raw("repair_chain_digest")
        if not _has("repair_epoch",
                    "repair_epoch_anchor",
                    "repair_head",
                    "repair_chain_digest",
                    "repair_keys_hash", "head") \
                or not _int(_epoch40) \
                or not (_eanch40 is None
                        or _sha(_eanch40)) \
                or not (_rhead40 is None
                        or _sha(_rhead40)) \
                or not (_rdig40 is None
                        or _sha(_rdig40)) \
                or not (_keys40 is None
                        or _sha(_keys40)) \
                or not (_head40 is None
                        or _sha(_head40)):
            _ea_state = None
        elif _epoch40 == 0:
            _ea_state = _eanch40 is None
        else:
            # Epoch anchor is a digest over
            # predecessor head/keys/count/seq;
            # it is never itself the journal
            # head, repair head, chain digest
            # or keys hash it binds.
            _ea_state = bool(
                _sha(_eanch40)
                and _eanch40 not in (
                    _head40, _rhead40, _rdig40,
                    _keys40))
        _coh40("repair_epoch_anchor_distinct_"
               "coherence_trust", _ea_state)
        _seen40 = _raw("seen_txids")
        _segs40 = _raw("pruned_segments")
        _segs40_list = type(_segs40) is list
        _seg_shape40 = _segs40_list and all(
            type(_s) is dict
            and _int(_s.get("upto_seq"), 1)
            and _int(_s.get("count"), 1)
            and (_s.get("head") is None
                 or _sha(_s.get("head")))
            for _s in _segs40)
        if not _has("seq", "head", "seen_txids",
                    "pruned_segments") \
                or not _int(_seq40) \
                or not (_head40 is None
                        or _sha(_head40)) \
                or type(_seen40) is not list \
                or not all(_sha(_x)
                           for _x in _seen40) \
                or not _segs40_list:
            _hd40_state = None
        elif not _seg_shape40:
            _hd40_state = False
        elif _head40 is None:
            _hd40_state = bool(
                _seq40 == 0 and not _seen40
                and not _segs40)
        else:
            # Journal head is a chain hash,
            # never a seen/pruned txid; it
            # equals a segment head only at
            # the last pruned boundary.
            _entry_tx40 = []
            _seg_heads40 = []
            _entries_bad40 = False
            for _s in _segs40:
                _e40 = _s.get("entries")
                if _e40 is not None:
                    if type(_e40) is list and all(
                            type(_x) is dict
                            and _sha(_x.get(
                                "txid_sha256"))
                            for _x in _e40):
                        _entry_tx40 += [
                            _x["txid_sha256"]
                            for _x in _e40]
                    else:
                        _entries_bad40 = True
                _h40 = _s.get("heads")
                if _h40 is not None:
                    if type(_h40) is list and all(
                            _sha(_x) for _x in _h40):
                        _seg_heads40.append(_h40)
                    else:
                        _entries_bad40 = True
                else:
                    _seg_heads40.append(None)
            _last_heads40 = _seg_heads40[-1] \
                if _seg_heads40 else None
            _boundary40 = bool(
                _segs40
                and _seq40
                == _segs40[-1]["upto_seq"]
                and (_head40
                     == _segs40[-1].get("head")
                     or (_segs40[-1].get("head")
                         is None
                         and _last_heads40
                         and _last_heads40[-1]
                         == _head40)))
            _hd40_state = bool(
                not _entries_bad40
                and _head40 not in _seen40
                and _head40 not in _entry_tx40
                and all(
                    _s.get("head") != _head40
                    or (_boundary40
                        and _s is _segs40[-1])
                    for _s in _segs40)
                and all(
                    _head40 not in (_h40 or [])
                    or (_boundary40
                        and _h40 is _seg_heads40[-1]
                        and _h40[-1] == _head40
                        and _h40.count(_head40)
                        == 1)
                    for _h40 in _seg_heads40))
        _coh40("head_seen_pruned_distinct_"
               "coherence_trust", _hd40_state)
        _mode40 = _raw("anchor_mode")
        if not _has("anchor_mode") \
                or not _mode_ok(_mode40):
            _mo_state = None
        else:
            # Producer mode order (_check_
            # anchor): where segments in
            # in-dir/external/surviving-
            # sibling/witness order (binding
            # mismatch before its where
            # outcome, one outcome per
            # where), source suffix, witness
            # repair/relocation, witness
            # source, legacy schema, migrated
            # stamp, restore-unprotected,
            # repair/pre7/segment markers,
            # rollback-armed last. Genesis
            # segment first, suffix only.
            def _rank40(_s):
                if _s == \
                        "anchor_genesis_unverified":
                    return (-1, 0)
                if _s.startswith(
                        "allow_rollback_env_"):
                    return (13, 0)
                if _s == \
                        "segment_replay_proof_" \
                        "missing":
                    return (12, 0)
                if _s == (
                        "pre7_pruned_keys_"
                        "underivable_named"):
                    return (11, 0)
                if _s == (
                        "repair_legacy_base_"
                        "unverified_named"):
                    return (10, 0)
                if _s in (
                        "default_sibling_parent_"
                        "restore_unprotected",
                        "configured_sibling_"
                        "parent_restore_"
                        "unprotected"):
                    return (9, 0)
                if _s.startswith(
                        "witness_migrated_at_seq_"):
                    return (8, 0)
                if _s == (
                        "legacy_schema_migration_"
                        "unverified"):
                    return (7, 0)
                if _s.startswith(
                        "witness_configured_"):
                    return (6, 0)
                if _s.startswith(
                        "witness_home_repair_") \
                        or _s.startswith(
                            "witness_relocated_"):
                    return (5, 0)
                if _s.startswith(
                        "external_configured_"
                        "migration_") or _s.startswith(
                        "external_default_sibling_"
                        "migration_"):
                    return (1, 1)
                if _s.startswith(
                        "external_default_sibling_"
                        "present"):
                    return (2, 0 if (
                        "_binding_mismatch_"
                        in _s) else 1)
                if _s.startswith(
                        "external_configured_") \
                        or _s.startswith(
                            "external_default_"
                            "sibling") \
                        or _s.startswith(
                            "external_optout_") \
                        or _s.startswith(
                            "external_default_"
                            "unavailable_"):
                    return (4, 0)
                for _w40, _r40 in (
                        ("in_dir", 0),
                        ("external_default_"
                         "sibling_present", 2),
                        ("external", 1),
                        ("witness", 3)):
                    if _s == _w40 or _s.startswith(
                            _w40 + "_"):
                        return (_r40, 0 if (
                            "_binding_mismatch_"
                            in _s) else 1)
                return (99, 0)
            _segs_m40 = _mode40.split("+")
            _ranks40 = [_rank40(_s)
                        for _s in _segs_m40]
            _where_out40 = {}
            _where_ok40 = True
            for _s, (_r40, _sub40) in zip(
                    _segs_m40, _ranks40):
                if _r40 in (0, 1, 2, 3):
                    _where_out40.setdefault(
                        _r40, []).append(_sub40)
            for _subs40 in _where_out40.values():
                if _subs40.count(1) > 1 or \
                        _subs40.count(0) > 1:
                    _where_ok40 = False
            _mo_state = bool(
                _ranks40 == sorted(_ranks40)
                and _where_ok40
                and all(_r40 != 99
                        for _r40, _sub40
                        in _ranks40))
        _coh40("mode_segment_order_coherence_"
               "trust", _mo_state)
        def _seg_entries40(_s):
            _e40 = _s.get("entries")
            if _e40 is None:
                return None
            if type(_e40) is not list or \
                    len(_e40) != _s.get("count") \
                    or not all(
                        type(_x) is dict
                        and _sha(_x.get(
                            "txid_sha256"))
                        for _x in _e40):
                return False
            return _e40
        def _seg_heads_list40(_s):
            _h40 = _s.get("heads")
            if _h40 is None:
                return None
            if type(_h40) is not list or \
                    len(_h40) != _s.get("count") \
                    or not all(_sha(_x)
                               for _x in _h40):
                return False
            return _h40
        if not _has("pruned_segments") \
                or not _segs40_list:
            _sh40_state = None
        elif not _seg_shape40:
            _sh40_state = False
        else:
            # Entries+heads segments chain:
            # each head is head_chain_next of
            # the previous head, entry txid
            # and seq, across segment joins
            # when the previous segment head
            # is known. Entries or heads
            # alone (merged/legacy proof
            # dropped) name elsewhere.
            _sh40_state = True
            _prev_head40 = None
            for _s in _segs40:
                _e40 = _seg_entries40(_s)
                _h40 = _seg_heads_list40(_s)
                if _e40 is False or _h40 is False:
                    _sh40_state = False
                    break
                if _e40 is not None \
                        and _h40 is not None:
                    _base40 = _s["upto_seq"] \
                        - _s["count"]
                    if _prev_head40 is not None \
                            and head_chain_next(
                                _prev_head40,
                                _e40[0][
                                    "txid_sha256"],
                                _base40 + 1) \
                            != _h40[0]:
                        _sh40_state = False
                        break
                    for _i40 in range(
                            1, len(_e40)):
                        if head_chain_next(
                                _h40[_i40 - 1],
                                _e40[_i40][
                                    "txid_sha256"],
                                _base40 + _i40 + 1) \
                                != _h40[_i40]:
                            _sh40_state = False
                            break
                    if not _sh40_state:
                        break
                    if _s.get("head") is not None \
                            and _h40[-1] != _s["head"]:
                        _sh40_state = False
                        break
                _prev_head40 = _s.get("head") \
                    or (_h40[-1]
                        if type(_h40) is list
                        and _h40 else None)
        _coh40("pruned_segment_head_chain_"
               "coherence_trust", _sh40_state)
        if not _has("seq", "head", "seen_txids",
                    "pruned_segments") \
                or not _int(_seq40) \
                or not (_head40 is None
                        or _sha(_head40)) \
                or type(_seen40) is not list \
                or not all(_sha(_x)
                           for _x in _seen40) \
                or not _segs40_list:
            _sc40_state = None
        elif not _seg_shape40:
            _sc40_state = False
        elif not _segs40 or (
                _segs40[-1].get("head") is None
                and not (
                    type(_segs40[-1].get("heads"))
                    is list
                    and _segs40[-1]["heads"]
                    and all(_sha(_x) for _x in
                            _segs40[-1]["heads"]))):
            # No boundary head to chain from
            # (genesis head is dir-bound,
            # not in status); named elsewhere.
            _sc40_state = True
        else:
            # Kept seen after the pruned
            # boundary chain the boundary
            # head to the current head, one
            # head_chain_next per publish.
            # Legacy seen offset only adds
            # kept entries before the delta.
            _upto40 = _segs40[-1]["upto_seq"]
            _delta40 = _seq40 - _upto40
            if _delta40 < 0 or _delta40 > len(
                    _seen40) or _head40 is None:
                _sc40_state = False
            else:
                _chain40 = _segs40[-1].get(
                    "head") or _segs40[-1][
                        "heads"][-1]
                for _i40, _tx40 in enumerate(
                        _seen40[-_delta40:]
                        if _delta40 else []):
                    _chain40 = head_chain_next(
                        _chain40, _tx40,
                        _upto40 + _i40 + 1)
                _sc40_state = _chain40 == _head40
        _coh40("seen_head_chain_coherence_trust",
               _sc40_state)
        if not _has("pruned_segments") \
                or not _segs40_list:
            _bl40_state = None
        elif not _seg_shape40:
            _bl40_state = False
        else:
            # A segment bloom never false-
            # negatives its own entries:
            # every entry txid hashes into
            # the bloom. Bloom or entries
            # alone (merged proof dropped)
            # name elsewhere; extra bits
            # from a merged wider bloom are
            # producer shape.
            _bl40_state = True
            for _s in _segs40:
                _e40 = _seg_entries40(_s)
                _b40 = _s.get("txid_bloom")
                if _e40 is False or not (
                        _b40 is None or (
                            type(_b40) is str
                            and len(_b40)
                            == _BLOOM_BITS // 4
                            and all(
                                _c40 in
                                "0123456789abcdef"
                                for _c40 in _b40))):
                    _bl40_state = False
                    break
                if _e40 is not None \
                        and _b40 is not None \
                        and not all(
                            _bloom_has(
                                _b40,
                                _x["txid_sha256"])
                            for _x in _e40):
                    _bl40_state = False
                    break
        _coh40("pruned_bloom_entries_coherence_"
               "trust", _bl40_state)

    # Witness41: coherence covered seventy
    # relations only; domain stamp vs scope,
    # repair epoch anchor vs chain base,
    # seen/pruned vs repair markers, receipt
    # stamp vs writes, checkpoint tail
    # distinctness, weakened vs placement
    # stamp order, pruned segment commit
    # chain, and head vs repair head were
    # per-field only. Name eight coherence
    # trusts on every return. Raw status
    # producer values are inputs; fallback
    # never manufactures coherence from
    # junk/absent; incoherent named; evil-eq
    # never crashes. Junk knobs/blocked
    # (incl. falsy) void all eight. Display
    # only; gates/refusal order unchanged.
    def _finalize41():
        def _coh41(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq41 = _raw("seq")
        _head41 = _raw("head")
        _wit41 = _raw("append_witness")
        _dom41 = _raw("append_witness_domain")
        _dst41 = _raw(
            "append_witness_domain_at_seq")
        _scope41 = _raw("restore_scope")
        if not _has(
                "seq", "append_witness",
                "append_witness_domain",
                "append_witness_domain_at_seq",
                "restore_scope") \
                or not _int(_seq41) \
                or type(_wit41) is not str \
                or _wit41 not in _APPEND_VALUES \
                or not _domain_ok(_dom41) \
                or not (_dst41 is None
                        or _int(_dst41)) \
                or type(_scope41) is not str \
                or _scope41 not in _scope_values:
            _ds_state = None
        elif _dst41 is not None:
            # A retained domain stamp is earned
            # only on a configured witness at
            # or before seq (read-time geometry
            # may since weaken to disclosure,
            # breaker w34); it never rides an
            # unconfigured witness, a genesis
            # scope past seq0, or unknown scope.
            _ds_state = bool(
                _dst41 <= _seq41
                and not _wit41.startswith(
                    "unconfigured_")
                and _dom41 !=
                "unconfigured_named_owed"
                and _scope41 != "unknown_unverified")
        else:
            # No stamp: genesis/migration scope
            # rides seq>0 while migration or
            # relocation is pending (breaker);
            # earned domain may be newly earned
            # at read time (stamp owed at next
            # write). Unknown scope never rides
            # an unblocked producer doc.
            _ds_state = (
                _scope41 != "unknown_unverified")
        _coh41("domain_stamp_scope_coherence_"
               "trust", _ds_state)
        _epoch41 = _raw("repair_epoch")
        _eanch41 = _raw("repair_epoch_anchor")
        _chain41 = _raw("repair_chain")
        _rcount41 = _raw("repair_count")
        _rhead41 = _raw("repair_head")
        _rdig41 = _raw("repair_chain_digest")
        if not _has(
                "repair_epoch",
                "repair_epoch_anchor",
                "repair_chain", "repair_count",
                "repair_head",
                "repair_chain_digest", "seq") \
                or not _int(_seq41) \
                or not _int(_epoch41) \
                or not (_eanch41 is None
                        or _sha(_eanch41)) \
                or type(_chain41) is not str \
                or _chain41 not in (
                    "legacy_base_unverified_named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base") \
                or not _int(_rcount41) \
                or not (_rhead41 is None
                        or _sha(_rhead41)) \
                or not (_rdig41 is None
                        or _sha(_rdig41)):
            _cb_state = None
        elif _epoch41 == 0:
            # Epoch 0 has no epoch anchor and
            # its chain base is genesis: a
            # genesis-base chain beside repairs
            # or a recomputed chain beside no
            # repairs never rides (legacy base
            # is the named exception).
            _cb_state = bool(
                _eanch41 is None
                and (_chain41 ==
                     "legacy_base_unverified_"
                     "named"
                     or (_chain41 ==
                         "genesis_or_epoch_base")
                     == (_rcount41 == 0)))
        else:
            # Rotation stamps the epoch anchor
            # and resets the chain base at the
            # then repair head/count (count 0
            # when no repair yet, breaker):
            # anchor owed, head/digest present.
            _cb_state = bool(
                _sha(_eanch41)
                and _sha(_rhead41)
                and _sha(_rdig41))
        _coh41("repair_epoch_anchor_chain_base_"
               "coherence_trust", _cb_state)
        _seen41 = _raw("seen_txids")
        _segs41 = _raw("pruned_segments")
        _due41 = _raw("pre7_rotation_due")
        _pre741 = _raw(
            "pre7_pruned_tombstone_keys")
        _brec41 = _raw("bloom_repair_receipts")
        if not _has(
                "seen_txids", "pruned_segments",
                "pre7_rotation_due",
                "pre7_pruned_tombstone_keys",
                "bloom_repair_receipts", "seq") \
                or not _int(_seq41) \
                or type(_seen41) is not list \
                or not all(_sha(_x)
                           for _x in _seen41) \
                or type(_segs41) is not list \
                or type(_due41) is not bool \
                or type(_pre741) is not str \
                or _pre741 not in (
                    "underivable_named",
                    "none_or_searchable") \
                or not _int(_brec41):
            _mk_state = None
        else:
            # _status_doc derives due and the
            # pre7 key naming from the same
            # marker, so they agree exactly;
            # retained bloom repair receipts
            # are capped at 64 (home-repair
            # receipts ride without segments,
            # breaker), and an underivable
            # marker never rides genesis seq0.
            _mk_state = bool(
                _due41 == (_pre741 ==
                           "underivable_named")
                and _brec41 <= 64
                and (not _due41 or _seq41 >= 1))
        _coh41("seen_pruned_repair_markers_"
               "coherence_trust", _mk_state)
        _rec41 = _raw("append_receipt")
        _rst41 = _raw("append_receipt_at_seq")
        _wr41 = _raw("append_receipt_writes")
        _anch41 = _raw(
            "append_receipt_writes_anchored")
        _lag41 = _raw(
            "append_receipt_anchored_lag")
        if not _has(
                "append_receipt",
                "append_receipt_at_seq",
                "append_receipt_writes",
                "append_receipt_writes_anchored",
                "append_receipt_anchored_lag",
                "seq") \
                or not _int(_seq41) \
                or type(_rec41) is not str \
                or _rec41 not in _RECEIPT_VALUES \
                or not (_rst41 is None
                        or _int(_rst41)) \
                or not (_wr41 is None
                        or _int(_wr41)) \
                or not _int(_anch41) \
                or not (_lag41 is None
                        or _int(_lag41)):
            _rw_state = None
        elif _rec41 == "unconfigured_named_owed":
            # Receipt check never ran: stamp,
            # writes and lag owed, however
            # many anchored writes a retained
            # head remembers after unconfigure.
            _rw_state = bool(
                _rst41 is None and _wr41 is None
                and _lag41 is None)
        elif _rec41 == \
                "configured_migration_unverified":
            _rw_state = bool(
                _rst41 is None and _wr41 is None
                and _lag41 is None)
        elif _rec41 == "configured_blocked":
            _rw_state = False
        else:
            # Current/behind receipt: stamp at
            # first wiring at-or-before seq,
            # at least one write anchored, lag
            # never past writes. Shared receipt
            # writes may exceed anchored.
            # Legacy v1 adoption is current
            # with stamp only (writes/lag owed,
            # anchored 0) until next publish
            # (breaker).
            _rw_state = bool(
                _int(_rst41)
                and _rst41 <= _seq41
                and ((_wr41 is None
                      and _anch41 == 0
                      and _lag41 is None)
                     or (_int(_wr41, 1)
                         and _anch41 >= 1
                         and _int(_lag41)
                         and _lag41 <= _wr41)))
        _coh41("receipt_stamp_writes_coherence_"
               "trust", _rw_state)
        _ck41 = _raw(
            "append_witness_checkpoint_entries")
        _tail41 = _raw(
            "append_witness_checkpoint_tail")
        _rchain41 = _raw("append_receipt_chain")
        if not _has(
                "append_witness_checkpoint_"
                "entries",
                "append_witness_checkpoint_tail",
                "head", "seen_txids",
                "repair_head",
                "append_receipt_chain",
                "append_receipt_head_hash") \
                or not _int(_ck41) \
                or not (_tail41 is None
                        or _sha(_tail41)) \
                or not (_head41 is None
                        or _sha(_head41)) \
                or type(_seen41) is not list \
                or not all(_sha(_x)
                           for _x in _seen41) \
                or not (_rhead41 is None
                        or _sha(_rhead41)) \
                or type(_rchain41) is not str \
                or not (_raw(
                    "append_receipt_head_hash")
                    is None or _sha(_raw(
                        "append_receipt_head_"
                        "hash"))):
            _ct_state = None
        else:
            # Checkpoint tail is the sha of a
            # whole log line, never itself the
            # journal/repair head, a seen txid,
            # or the receipt chain/head hash
            # it indirectly binds; owed exactly
            # when checkpoint entries exist.
            _ct_state = bool(
                (_ck41 > 0) == (_tail41 is not None)
                and (_tail41 is None or (
                    _tail41 != _head41
                    and _tail41 != _rhead41
                    and _tail41 not in _seen41
                    and _tail41 != _rchain41
                    and _tail41 != _raw(
                        "append_receipt_head_"
                        "hash"))))
        _coh41("checkpoint_tail_distinct_"
               "coherence_trust", _ct_state)
        _pst41 = _raw("ancestor_placement_at_seq")
        _pwk41 = _raw(
            "ancestor_placement_weakened_at_seq")
        _place41 = _raw(
            "restore_ancestor_placement")
        if not _has(
                "ancestor_placement_at_seq",
                "ancestor_placement_weakened_"
                "at_seq",
                "restore_ancestor_placement",
                "seq") \
                or not _int(_seq41) \
                or not (_pst41 is None
                        or _int(_pst41)) \
                or not (_pwk41 is None
                        or _int(_pwk41)) \
                or type(_place41) is not str \
                or _place41 not in (
                    "earned_separate_mount_domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope",
                    "unverified"):
            _wk_state = None
        else:
            # Weakening stamps only a prior
            # placement stamp, at-or-after it
            # and at-or-before seq; re-earning
            # clears weakened. Earned placement
            # never rides weakened at-or-after
            # its stamp (w37), and weakened
            # alone never earns.
            _wk_state = bool(
                (_pst41 is None
                 or _pst41 <= _seq41)
                and (_pwk41 is None or (
                    _int(_pst41)
                    and _pst41 <= _pwk41
                    <= _seq41
                    and _place41 !=
                    "earned_separate_mount_"
                    "domain")))
        _coh41("ancestor_weakened_stamp_order_"
               "coherence_trust", _wk_state)
        if not _has("pruned_segments", "seq") \
                or not _int(_seq41) \
                or type(_segs41) is not list:
            _sc_state = None
        else:
            # Producer segments validate exact
            # shape and each commit recomputes
            # over the previous segment commit
            # (genesis for the first); a forged
            # segment/commit/head/count never
            # keeps the chain. Evil-eq keys or
            # values name incoherent, never
            # crash.
            try:
                _sc_state = bool(
                    _valid_pruned_segments(
                        _segs41, _seq41))
                if _sc_state:
                    _prev41 = None
                    for _s41 in _segs41:
                        if _s41["commit"] != \
                                _segment_commit(
                                    _prev41, _s41):
                            _sc_state = False
                            break
                        _prev41 = _s41["commit"]
            except Exception:
                _sc_state = False
        _coh41("pruned_segment_commit_chain_"
               "coherence_trust", _sc_state)
        if not _has(
                "seq", "head", "repair_head",
                "seen_txids", "pruned_segments") \
                or not _int(_seq41) \
                or not (_head41 is None
                        or _sha(_head41)) \
                or not (_rhead41 is None
                        or _sha(_rhead41)) \
                or type(_seen41) is not list \
                or not all(_sha(_x)
                           for _x in _seen41) \
                or type(_segs41) is not list:
            _hr_state = None
        elif _head41 is None:
            _hr_state = bool(
                _seq41 == 0
                and (_rhead41 is None
                     or _sha(_rhead41)))
        else:
            # Past genesis the journal head
            # chain and repair head chain are
            # distinct hashes; repair head is
            # never a seen/pruned txid either.
            # Seq0 state may share the genesis
            # head on both chains.
            _entry41 = []
            _entry_bad41 = False
            for _s41 in _segs41:
                if type(_s41) is not dict:
                    _entry_bad41 = True
                    break
                _e41 = _s41.get("entries")
                if _e41 is None:
                    continue
                if type(_e41) is list and all(
                        type(_x) is dict
                        and _sha(_x.get(
                            "txid_sha256"))
                        for _x in _e41):
                    _entry41 += [
                        _x["txid_sha256"]
                        for _x in _e41]
                else:
                    _entry_bad41 = True
                    break
            _hr_state = bool(
                not _entry_bad41
                and (_seq41 == 0
                     or _head41 != _rhead41)
                and _rhead41 not in _seen41
                and _rhead41 not in _entry41)
        _coh41("head_repair_head_distinct_"
               "coherence_trust", _hr_state)
    _finalize32()
    _finalize33()
    _finalize34()
    _finalize35()
    _finalize36()
    _finalize37()
    _finalize38()
    _finalize39()
    _finalize40()

    # Witness42: coherence covered seventy-
    # eight relations only; epoch>0 chain
    # value, receipt domain vs stamp order,
    # witness migration vs domain stamp
    # order, segment name_hashes union vs
    # entries, seen name-hash shape, segment
    # bloom popcount vs count, log entries
    # vs witness value, and attestation vs
    # weakened stamp were per-field only.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize42():
        def _coh42(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq42 = _raw("seq")
        _epoch42 = _raw("repair_epoch")
        _chain42 = _raw("repair_chain")
        _rcount42 = _raw("repair_count")
        _rcap42 = _raw("repair_capacity_remaining")
        _brec42 = _raw("bloom_repair_receipts")
        if not _has(
                "seq", "repair_epoch",
                "repair_chain", "repair_count",
                "repair_capacity_remaining",
                "bloom_repair_receipts") \
                or not _int(_seq42) \
                or not _int(_epoch42) \
                or type(_chain42) is not str \
                or _chain42 not in (
                    "legacy_base_unverified_named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base") \
                or not _int(_rcount42) \
                or not _int(_rcap42) \
                or not _int(_brec42):
            _ec_state = None
        elif _chain42 == "genesis_or_epoch_base":
            # No chain hashes this epoch: no
            # retained repair receipts ride a
            # genesis/epoch base (rotation and
            # epoch adoption clear receipts;
            # a repair creates hashes). Epoch
            # >0 base still remembers count>=1
            # unless rotation was at count 0.
            _ec_state = bool(
                _brec42 == 0
                and (_epoch42 > 0
                     or _rcount42 == 0))
        elif _chain42 == \
                "recomputed_current_epoch":
            # Hashes exist: epoch-local repairs
            # consumed capacity, in epoch 0
            # and after rotation alike.
            _ec_state = bool(
                _rcount42 >= 1
                and _rcap42 < _REPAIR_CAP)
        else:
            # Legacy base: marker may ride an
            # adopted epoch>0 anchor-only, so
            # no count/capacity bound names it.
            _ec_state = True
        _coh42("repair_epoch_chain_value_"
               "coherence_trust", _ec_state)
        _rec42 = _raw("append_receipt")
        _rdom42 = _raw("append_receipt_domain")
        _rst42 = _raw("append_receipt_at_seq")
        if not _has(
                "seq", "append_receipt",
                "append_receipt_domain",
                "append_receipt_at_seq") \
                or not _int(_seq42) \
                or type(_rec42) is not str \
                or _rec42 not in _RECEIPT_VALUES \
                or not _domain_ok(_rdom42) \
                or not (_rst42 is None
                        or _int(_rst42)):
            _rd_state = None
        else:
            # Receipt stamp is earned only at
            # a wired seq>0 (genesis wiring
            # leaves it owed, never 0); an
            # after-seen domain rides only a
            # blocked receipt, and a retained
            # stamp never rides the owed
            # unconfigured domain.
            _rd_state = bool(
                (_rst42 is None or (
                    _rst42 <= _seq42))
                and (_rec42 not in (
                    "configured_current_keyed",
                    "configured_current_keyed_"
                    "shared_writable_named",
                    "configured_current_"
                    "unauthenticated_named",
                    "configured_behind_heal_owed")
                    or (_rst42 is not None
                        and not _rdom42.startswith(
                            "unconfigured_")))
                and (_rec42 !=
                     "configured_migration_"
                     "unverified"
                     or not _rdom42.startswith(
                         "unconfigured_"))
                and (_rdom42 !=
                     "unconfigured_after_seen_"
                     "named"
                     or _rec42 ==
                     "configured_blocked")
                and (_rst42 is None
                     or _rdom42 !=
                     "unconfigured_named_owed")
                and (_rec42 !=
                     "unconfigured_named_owed"
                     or (_rdom42 ==
                         "unconfigured_named_owed"
                         and _rst42 is None)))
        _coh42("receipt_domain_stamp_order_"
               "coherence_trust", _rd_state)
        _wit42 = _raw("append_witness")
        _amig42 = _raw(
            "append_witness_migration_at_seq")
        _dst42 = _raw(
            "append_witness_domain_at_seq")
        _dom42 = _raw("append_witness_domain")
        if not _has(
                "seq", "append_witness",
                "append_witness_migration_at_seq",
                "append_witness_domain_at_seq",
                "append_witness_domain") \
                or not _int(_seq42) \
                or type(_wit42) is not str \
                or _wit42 not in _APPEND_VALUES \
                or not (_amig42 is None
                        or _int(_amig42)) \
                or not (_dst42 is None
                        or _int(_dst42)) \
                or not _domain_ok(_dom42):
            _md_state = None
        else:
            # Append migration stamps only a
            # wired seq>0, never genesis 0 or
            # future; it never rides genesis
            # or owed-unconfigured witness
            # (after-seen retains it). Domain
            # stamp may be genesis 0 and may
            # precede a later rewire migration
            # stamp or follow an earlier one:
            # order itself names nothing, the
            # bounds do.
            _md_state = bool(
                (_amig42 is None or (
                    _amig42 <= _seq42
                    and _wit42 !=
                    "unconfigured_named_owed"))
                and (_dst42 is None
                     or _dst42 <= _seq42))
        _coh42("witness_migration_domain_stamp_"
               "order_coherence_trust", _md_state)
        _segs42 = _raw("pruned_segments")
        if not _has("seq", "pruned_segments") \
                or not _int(_seq42) \
                or type(_segs42) is not list:
            _un_state = None
        else:
            # A retained segment union is the
            # exact sorted union of its entry
            # name hashes (merge unions both
            # sides); union owed (None) when
            # any entry names are owed, the
            # union overflows, or chain proof
            # failed. Evil-eq names incoherent.
            try:
                _un_state = bool(
                    _valid_pruned_segments(
                        _segs42, _seq42))
                for _s42 in _segs42:
                    if type(_s42) is not dict:
                        _un_state = False
                        break
                    _u42 = _s42.get("name_hashes")
                    _e42 = _s42.get("entries")
                    if _u42 is not None and not \
                            _valid_name_hashes(_u42):
                        _un_state = False
                        break
                    if _u42 is None or \
                            _e42 is None:
                        continue
                    if type(_e42) is not list:
                        _un_state = False
                        break
                    _union42 = set()
                    for _x42 in _e42:
                        if type(_x42) is not dict \
                                or not \
                                _valid_name_hashes(
                                    _x42.get(
                                        "name_hashes")):
                            _union42 = None
                            break
                        _union42 |= set(
                            _x42["name_hashes"])
                    if _union42 is None or \
                            sorted(_union42) != _u42:
                        _un_state = False
                        break
            except Exception:
                _un_state = False
        _coh42("segment_name_hashes_union_"
               "entries_coherence_trust",
               _un_state)
        _seen42 = _raw("seen_txids")
        _names42 = _raw("seen_name_hashes")
        if not _has(
                "seq", "seen_txids",
                "seen_name_hashes") \
                or not _int(_seq42) \
                or type(_seen42) is not list \
                or not all(_sha(_x)
                           for _x in _seen42) \
                or type(_names42) is not list:
            _sn_state = None
        else:
            # Seen names parallel seen txids:
            # each owed (None, legacy) or an
            # exact sorted-unique name-hash
            # list; genesis seen is empty.
            try:
                _sn_state = bool(
                    len(_names42) == len(_seen42)
                    and len(set(_seen42)) ==
                    len(_seen42)
                    and all(
                        _n42 is None
                        or _valid_name_hashes(_n42)
                        for _n42 in _names42))
            except Exception:
                _sn_state = False
        _coh42("seen_name_hashes_shape_"
               "coherence_trust", _sn_state)
        if not _has("seq", "pruned_segments") \
                or not _int(_seq42) \
                or type(_segs42) is not list:
            _bp_state = None
        else:
            # Segment bloom popcount is at
            # most _BLOOM_K bits per pruned
            # entry (merged OR keeps the
            # bound over the summed count)
            # and at least one bit when a
            # bloom rides entries.
            try:
                _bp_state = bool(
                    _valid_pruned_segments(
                        _segs42, _seq42))
                for _s42 in _segs42:
                    if type(_s42) is not dict:
                        _bp_state = False
                        break
                    _b42 = _s42.get("txid_bloom")
                    if _b42 is None:
                        continue
                    _c42 = _s42.get("count")
                    if type(_b42) is not str \
                            or len(_b42) != \
                            _BLOOM_BITS // 4 \
                            or not all(
                                _ch42 in
                                "0123456789abcdef"
                                for _ch42 in _b42) \
                            or not _int(_c42, 1):
                        _bp_state = False
                        break
                    _pop42 = bin(int(
                        _b42, 16)).count("1")
                    if not 1 <= _pop42 <= \
                            _BLOOM_K * _c42:
                        _bp_state = False
                        break
            except Exception:
                _bp_state = False
        _coh42("segment_bloom_popcount_count_"
               "coherence_trust", _bp_state)
        _logn42 = _raw(
            "append_witness_log_entries")
        _ckn42 = _raw(
            "append_witness_checkpoint_entries")
        if not _has(
                "seq", "append_witness",
                "append_witness_log_entries",
                "append_witness_checkpoint_"
                "entries") \
                or not _int(_seq42) \
                or type(_wit42) is not str \
                or _wit42 not in _APPEND_VALUES \
                or not (_logn42 is None
                        or _int(_logn42)) \
                or not _int(_ckn42):
            _lg_state = None
        elif _logn42 is None:
            # No log read: owed/genesis/
            # after-seen/blocked only, never
            # a current/behind/migration
            # value earned from the log.
            _lg_state = _wit42 in (
                "unconfigured_named_owed",
                "unconfigured_after_seen_named",
                "configured_genesis_unverified",
                "configured_migration_unverified",
                "configured_blocked")
        else:
            # Log read beside a configured
            # witness; current/behind/
            # migration checkpoint never
            # exceeds the log it bound
            # (blocked truncation may).
            _lg_state = bool(
                _wit42.startswith("configured_")
                and (_wit42 in (
                    "configured_blocked",
                    "configured_migration_"
                    "unverified",
                    "configured_genesis_"
                    "unverified")
                    or _ckn42 <= _logn42)
                and (not _wit42.startswith(
                    "configured_current")
                    or (_logn42 >= 1
                        and _ckn42 >= 1)))
        _coh42("append_log_entries_witness_"
               "value_coherence_trust", _lg_state)
        _att42 = _raw(
            "ancestor_placement_attestation")
        _place42 = _raw(
            "restore_ancestor_placement")
        _pwk42 = _raw(
            "ancestor_placement_weakened_at_seq")
        _pst42 = _raw("ancestor_placement_at_seq")
        if not _has(
                "seq",
                "ancestor_placement_attestation",
                "restore_ancestor_placement",
                "ancestor_placement_weakened_"
                "at_seq",
                "ancestor_placement_at_seq") \
                or not _int(_seq42) \
                or type(_att42) is not str \
                or _att42 not in (
                    "operator_attested_labels_not_"
                    "restore_domain_proof",
                    "serial_unavailable_attested_"
                    "only_not_restore_domain_proof",
                    "none_or_disclosure_only") \
                or type(_place42) is not str \
                or _place42 not in (
                    "earned_separate_mount_domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope",
                    "unverified") \
                or not (_pwk42 is None
                        or _int(_pwk42)) \
                or not (_pst42 is None
                        or _int(_pst42)):
            _aw_state = None
        else:
            # Attested earned placement never
            # rides a weakened stamp (weakening
            # downgrades placement itself);
            # unattested names nothing here.
            _aw_state = bool(
                _att42 == "none_or_disclosure_only"
                or (_place42 ==
                    "earned_separate_mount_domain"
                    and (_pwk42 is None
                         or (_pst42 is not None
                             and _pwk42 < _pst42))))
        _coh42("ancestor_attestation_weakened_"
               "coherence_trust", _aw_state)

    # Witness43: coherence covered eighty-
    # six relations only; seen+pruned vs seq
    # magnitude, segment bloom vs entries
    # exactness, receipt writes vs log
    # magnitude, legacy prefix vs current
    # log, attestation vs generation key,
    # repair hash distinctness, checkpoint
    # tail vs segments, and witness alarms
    # vs witness value were per-field only.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize43():
        def _coh43(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq43 = _raw("seq")
        _seen43 = _raw("seen_txids")
        _segs43 = _raw("pruned_segments")
        if not _has(
                "seq", "seen_txids",
                "pruned_segments") \
                or not _int(_seq43) \
                or type(_seen43) is not list \
                or not all(_sha(_x)
                           for _x in _seen43) \
                or type(_segs43) is not list:
            _sm_state = None
        else:
            # Pruned segments are cut by exact
            # seq math: kept seen plus the
            # last pruned upto never exceeds
            # seq (expiry drops only shrink
            # the sum). No segments: legacy
            # seen may exceed seq, bounded
            # only by the hard cap.
            try:
                if not _segs43:
                    _sm_state = bool(
                        len(_seen43)
                        <= _SEEN_HARD_CAP)
                elif all(
                        type(_s) is dict
                        and _int(
                            _s.get("upto_seq"), 1)
                        for _s in _segs43):
                    _sm_state = bool(
                        len(_seen43)
                        + _segs43[-1]["upto_seq"]
                        <= _seq43)
                else:
                    _sm_state = False
            except Exception:
                _sm_state = False
        _coh43("seen_pruned_seq_magnitude_"
               "coherence_trust", _sm_state)
        if not _has("pruned_segments") \
                or type(_segs43) is not list:
            _bx_state = None
        else:
            # A segment carrying both complete
            # entries and a bloom was cut (or
            # merged) by the producer from
            # exactly those entries: the
            # bloom recomputes exactly, no
            # extra bits. Bloom or entries
            # alone name elsewhere.
            try:
                _bx_state = True
                for _s43 in _segs43:
                    if type(_s43) is not dict:
                        _bx_state = False
                        break
                    _e43 = _s43.get("entries")
                    _b43 = _s43.get("txid_bloom")
                    if _e43 is None or \
                            _b43 is None:
                        continue
                    if type(_e43) is not list \
                            or not _int(
                                _s43.get("count"), 1) \
                            or len(_e43) != \
                            _s43["count"] \
                            or not all(
                                type(_x) is dict
                                and _sha(_x.get(
                                    "txid_sha256"))
                                for _x in _e43) \
                            or type(_b43) is not str \
                            or _b43 != _bloom_of(
                                _e43):
                        _bx_state = False
                        break
            except Exception:
                _bx_state = False
        _coh43("segment_bloom_entries_exact_"
               "coherence_trust", _bx_state)
        _wit43 = _raw("append_witness")
        _rec43 = _raw("append_receipt")
        _wr43 = _raw("append_receipt_writes")
        _log43 = _raw(
            "append_witness_log_entries")
        _epoch43 = _raw("repair_epoch")
        if not _has(
                "append_witness",
                "append_receipt",
                "append_receipt_writes",
                "append_witness_log_entries",
                "repair_epoch", "seq") \
                or not _int(_seq43) \
                or type(_wit43) is not str \
                or _wit43 not in _APPEND_VALUES \
                or type(_rec43) is not str \
                or _rec43 not in _RECEIPT_VALUES \
                or not (_wr43 is None
                        or _int(_wr43, 1)) \
                or not (_log43 is None
                        or _int(_log43)) \
                or not _int(_epoch43):
            _rl_state = None
        elif _wr43 is None:
            # Writes owed: receipt owed,
            # migration, or legacy v1 only.
            _rl_state = _rec43 in (
                "unconfigured_named_owed",
                "configured_migration_unverified",
                "configured_current_keyed",
                "configured_current_keyed_"
                "shared_writable_named",
                "configured_current_"
                "unauthenticated_named",
                "configured_behind_heal_owed")
        elif _wit43.startswith(
                "configured_current"):
            # Current tail: every receipt
            # write rode a wired append (plus
            # genesis and one per rotation);
            # a shared log only inflates the
            # log side. Writes never outrun
            # the log by more than that.
            _rl_state = bool(
                _log43 is not None
                and _wr43 <= _log43 + 1
                + _epoch43)
        else:
            # Migration/behind/genesis log
            # geometry may retain writes past
            # a switched log; only a read log
            # beside retained writes names.
            _rl_state = _log43 is not None
        _coh43("receipt_writes_log_magnitude_"
               "coherence_trust", _rl_state)
        _leg43 = _raw(
            "legacy_prefix_bound_entries")
        if not _has(
                "append_witness",
                "append_witness_log_entries",
                "legacy_prefix_bound_entries",
                "seq") \
                or not _int(_seq43) \
                or type(_wit43) is not str \
                or _wit43 not in _APPEND_VALUES \
                or not (_log43 is None
                        or _int(_log43)) \
                or not _int(_leg43):
            _lc_state = None
        elif _wit43.startswith(
                "configured_current"):
            # Current tail is a modern entry
            # past any bound legacy prefix:
            # the log strictly exceeds the
            # bound. Genesis/migration/behind
            # may sit on an all-legacy log.
            _lc_state = bool(
                _log43 is not None
                and _log43 > _leg43)
        elif _wit43 in (
                "unconfigured_named_owed",
                "unconfigured_after_seen_named"):
            _lc_state = _log43 is None
        elif _wit43 == "configured_blocked":
            _lc_state = False
        else:
            _lc_state = bool(
                _log43 is None
                or _log43 >= _leg43)
        _coh43("legacy_prefix_current_log_"
               "coherence_trust", _lc_state)
        _att43 = _raw(
            "ancestor_placement_attestation")
        _place43 = _raw(
            "restore_ancestor_placement")
        _gen43 = _raw("status_generation_auth")
        if not _has(
                "ancestor_placement_attestation",
                "restore_ancestor_placement",
                "status_generation_auth") \
                or type(_att43) is not str \
                or _att43 not in (
                    "operator_attested_labels_not_"
                    "restore_domain_proof",
                    "serial_unavailable_attested_"
                    "only_not_restore_domain_proof",
                    "none_or_disclosure_only") \
                or type(_place43) is not str \
                or _place43 not in (
                    "earned_separate_mount_domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope",
                    "unverified") \
                or type(_gen43) is not str \
                or _gen43 not in (
                    "hmac-sha256",
                    "junk_key_refused_generation_"
                    "never_verifies",
                    "unkeyed_consistency_named_"
                    "not_authenticity"):
            _ag_state = None
        else:
            # Earned/attested placement needs
            # an agreeing HMAC anchor, which
            # needs the key: attested beside
            # an unkeyed generation, or earned
            # beside none attestation, is
            # forged. None beside weakened or
            # disclosure names nothing here.
            _ag_state = bool(
                (_att43 ==
                 "none_or_disclosure_only")
                == (_place43 !=
                    "earned_separate_mount_"
                    "domain")
                and (_att43 ==
                     "none_or_disclosure_only"
                     or _gen43 == "hmac-sha256"))
        _coh43("attestation_generation_keyed_"
               "coherence_trust", _ag_state)
        _head43 = _raw("head")
        _rhead43 = _raw("repair_head")
        _rdig43 = _raw("repair_chain_digest")
        _keys43 = _raw("repair_keys_hash")
        if not _has(
                "seq", "head", "repair_head",
                "repair_chain_digest",
                "repair_keys_hash") \
                or not _int(_seq43) \
                or not (_head43 is None
                        or _sha(_head43)) \
                or not (_rhead43 is None
                        or _sha(_rhead43)) \
                or not (_rdig43 is None
                        or _sha(_rdig43)) \
                or not (_keys43 is None
                        or _sha(_keys43)):
            _rh_state = None
        elif _head43 is None:
            _rh_state = bool(
                _seq43 == 0
                and _rhead43 is None
                and _rdig43 is None
                and _keys43 is None)
        else:
            # Journal head, repair head, chain
            # digest and keys hash are four
            # distinct hash chains; only the
            # seq0 genesis head is shared by
            # the journal and repair chains.
            _rh_state = bool(
                _sha(_rhead43)
                and _sha(_rdig43)
                and _sha(_keys43)
                and _rdig43 not in (
                    _head43, _rhead43, _keys43)
                and _keys43 not in (
                    _head43, _rhead43)
                and (_seq43 == 0
                     or _head43 != _rhead43))
        _coh43("repair_hashes_distinct_"
               "coherence_trust", _rh_state)
        _tail43 = _raw(
            "append_witness_checkpoint_tail")
        _names43 = _raw("seen_name_hashes")
        if not _has(
                "append_witness_checkpoint_tail",
                "pruned_segments",
                "seen_name_hashes") \
                or not (_tail43 is None
                        or _sha(_tail43)) \
                or type(_segs43) is not list \
                or type(_names43) is not list:
            _ts_state = None
        elif _tail43 is None:
            _ts_state = True
        else:
            # Checkpoint tail is the sha of a
            # whole log line, never a segment
            # head/commit/entry txid/head or
            # a name hash it indirectly binds.
            try:
                _ts_state = True
                for _n43 in _names43:
                    if type(_n43) is list and \
                            _tail43 in _n43:
                        _ts_state = False
                        break
                if _ts_state:
                    for _s43 in _segs43:
                        if type(_s43) is not dict:
                            _ts_state = False
                            break
                        _vals43 = [
                            _s43.get("head"),
                            _s43.get("commit")]
                        _u43 = _s43.get(
                            "name_hashes")
                        if type(_u43) is list:
                            _vals43 += _u43
                        _h43 = _s43.get("heads")
                        if type(_h43) is list:
                            _vals43 += _h43
                        _e43 = _s43.get("entries")
                        if type(_e43) is list:
                            for _x43 in _e43:
                                if type(_x43) \
                                        is dict:
                                    _vals43.append(
                                        _x43.get(
                                            "txid_"
                                            "sha256"))
                                    _xn43 = _x43.get(
                                        "name_hashes")
                                    if type(_xn43) \
                                            is list:
                                        _vals43 += _xn43
                        if _tail43 in _vals43:
                            _ts_state = False
                            break
            except Exception:
                _ts_state = False
        _coh43("checkpoint_tail_segment_"
               "coherence_trust", _ts_state)
        _alarms43 = _raw("alarms")
        _mode43 = _raw("anchor_mode")
        if not _has(
                "alarms", "anchor_mode",
                "append_witness") \
                or type(_alarms43) is not list \
                or not all(
                    type(_a) is str
                    for _a in _alarms43) \
                or not _mode_ok(_mode43) \
                or type(_wit43) is not str \
                or _wit43 not in _APPEND_VALUES:
            _aw43_state = None
        else:
            # Unblocked producer alarms are
            # mode tokens plus exactly one
            # witness extra alarm for the
            # after-seen/migration/behind/
            # unauthenticated values, none
            # otherwise; blocked never rides
            # unblocked (void above).
            _extra43 = {
                "unconfigured_after_seen_named":
                    "append_witness_unconfigured_"
                    "after_seen",
                "configured_migration_"
                    "unverified":
                    "append_witness_migration_"
                    "unverified",
                "configured_behind_heal_owed":
                    "append_witness_behind_"
                    "heal_owed",
                "configured_current_"
                    "unauthenticated_named":
                    "append_witness_"
                    "unauthenticated",
            }.get(_wit43)
            _aw43_state = bool(
                _wit43 != "configured_blocked"
                and all(
                    _alarms43.count(_t43) == (
                        1 if _t43 == _extra43
                        else 0)
                    for _t43 in (
                        "append_witness_"
                        "unconfigured_after_seen",
                        "append_witness_migration_"
                        "unverified",
                        "append_witness_behind_"
                        "heal_owed",
                        "append_witness_"
                        "unauthenticated",
                        "append_witness_shared_"
                        "writable_named",
                        "append_witness_blocked")))
        _coh43("alarms_witness_value_"
               "coherence_trust", _aw43_state)

    # Witness44: coherence covered ninety-
    # four relations only; head vs name
    # hashes, segment
    # heads/commit distinctness, checkpoint
    # exact vs log/tail, behind/genesis
    # receipt writes vs log, legacy bound
    # magnitude vs checkpoint/log/witness,
    # generation and epoch-anchor hash
    # distinctness, and alarm duplicate
    # multiplicity were per-field only.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize44():
        def _coh44(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        def _hash_sets():
            # (seen, names, seg_heads, commits,
            # entries, seg_names, ok)
            _seen = _raw("seen_txids")
            _names = _raw("seen_name_hashes")
            _segs = _raw("pruned_segments")
            if type(_seen) is not list or not all(
                    _sha(_x) for _x in _seen) \
                    or type(_names) is not list \
                    or type(_segs) is not list:
                return None
            try:
                _name_set = set()
                for _n in _names:
                    if _n is None:
                        continue
                    if type(_n) is not list or \
                            not all(_sha(_x)
                                    for _x in _n):
                        return None
                    _name_set |= set(_n)
                _heads = []
                _heads_list = []
                _seg_heads = []
                _commits = []
                _entries = []
                _seg_names = set()
                for _s in _segs:
                    if type(_s) is not dict:
                        return None
                    _h = _s.get("heads")
                    if _h is not None:
                        if type(_h) is not list or \
                                not all(_sha(_x)
                                        for _x in _h):
                            return None
                        _heads += _h
                        _heads_list += _h
                    if _sha(_s.get("head")):
                        _heads.append(_s["head"])
                        _seg_heads.append(_s["head"])
                    elif _s.get("head") is not None:
                        return None
                    if not _sha(_s.get("commit")):
                        return None
                    _commits.append(_s["commit"])
                    _e = _s.get("entries")
                    if _e is not None:
                        if type(_e) is not list:
                            return None
                        for _x in _e:
                            if type(_x) is not dict \
                                    or not _sha(_x.get(
                                        "txid_sha256")):
                                return None
                            _entries.append(
                                _x["txid_sha256"])
                            _xn = _x.get("name_hashes")
                            if _xn is not None:
                                if type(_xn) is not list \
                                        or not all(
                                            _sha(_y)
                                            for _y in _xn):
                                    return None
                                _seg_names |= set(_xn)
                    _u = _s.get("name_hashes")
                    if _u is not None:
                        if type(_u) is not list or \
                                not all(_sha(_x)
                                        for _x in _u):
                            return None
                        _seg_names |= set(_u)
                return (set(_seen), _name_set,
                        _heads, _commits,
                        set(_entries), _seg_names,
                        _segs, _heads_list,
                        _seg_heads)
            except Exception:
                return None
        _seq44 = _raw("seq")
        _sets44 = _hash_sets() if _has(
            "seen_txids", "seen_name_hashes",
            "pruned_segments", "head",
            "repair_head", "seq") else None
        _head44 = _raw("head")
        _rhead44 = _raw("repair_head")
        if _sets44 is None or not _int(_seq44) \
                or not (_head44 is None
                        or _sha(_head44)) \
                or not (_rhead44 is None
                        or _sha(_rhead44)):
            _hn_state = None
        else:
            # Journal/repair heads are chain
            # hashes, never a seen/segment
            # name hash they indirectly bind
            # (named legacy seen excess is
            # producer shape, breaker w44).
            try:
                _hn_state = bool(
                    _head44 not in _sets44[1]
                    and _head44 not in _sets44[5]
                    and _rhead44 not in _sets44[1]
                    and _rhead44 not in _sets44[5])
            except Exception:
                _hn_state = False
        _coh44("head_name_hashes_distinct_"
               "coherence_trust", _hn_state)
        if _sets44 is None or not _int(_seq44) \
                or not (_head44 is None
                        or _sha(_head44)) \
                or not (_rhead44 is None
                        or _sha(_rhead44)):
            _sd_state = None
        else:
            # Segment heads chain distinct
            # seqs and commits hash segment
            # fields: heads/commits are each
            # distinct and disjoint from seen/
            # entry txids and name hashes;
            # journal head rides segment heads
            # only at the last boundary, repair
            # head never rides either.
            try:
                (_seen_set, _name_set, _heads,
                 _commits, _entries, _seg_names,
                 _segs44, _heads_list,
                 _seg_heads) = _sets44
                _head_set = set(_heads)
                _commit_set = set(_commits)
                _boundary = bool(
                    _segs44 and _head44 is not None
                    and _int(
                        _segs44[-1].get("upto_seq"), 1)
                    and _seq44 == _segs44[-1][
                        "upto_seq"]
                    and _head44 in _head_set)
                _allowed_pairs = sum(
                    1 for _s in _segs44
                    if type(_s.get("heads")) is list
                    and _s["heads"]
                    and _s.get("head")
                    == _s["heads"][-1])
                _sd_state = bool(
                    len(_heads_list) + len(_seg_heads)
                    - _allowed_pairs
                    == len(set(_heads_list)
                           | set(_seg_heads))
                    and len(_commit_set) == len(_commits)
                    and not _head_set & _commit_set
                    and not _head_set & _seen_set
                    and not _head_set & _entries
                    and not _head_set & _name_set
                    and not _head_set & _seg_names
                    and not _commit_set & _seen_set
                    and not _commit_set & _entries
                    and not _commit_set & _name_set
                    and not _commit_set & _seg_names
                    and (_head44 not in _head_set
                         or _boundary)
                    and _head44 not in _commit_set
                    and _rhead44 not in _head_set
                    and _rhead44 not in _commit_set)
            except Exception:
                _sd_state = False
        _coh44("segment_heads_commit_distinct_"
               "coherence_trust", _sd_state)
        _wit44 = _raw("append_witness")
        _ck44 = _raw(
            "append_witness_checkpoint_entries")
        _log44 = _raw(
            "append_witness_log_entries")
        _exact44 = _raw(
            "append_witness_checkpoint_exact")
        _tail44 = _raw(
            "append_witness_checkpoint_tail")
        if not _has(
                "append_witness",
                "append_witness_checkpoint_entries",
                "append_witness_log_entries",
                "append_witness_checkpoint_exact",
                "append_witness_checkpoint_tail") \
                or type(_wit44) is not str \
                or _wit44 not in _APPEND_VALUES \
                or not _int(_ck44) \
                or not (_log44 is None
                        or _int(_log44)) \
                or type(_exact44) is not bool \
                or not (_tail44 is None
                        or _sha(_tail44)):
            _ce_state = None
        elif _wit44 == "configured_blocked":
            _ce_state = False
        elif _wit44.startswith(
                "configured_current") or \
                _wit44 == \
                "configured_behind_heal_owed":
            # Append check ran at this loc:
            # exact is exactly checkpoint
            # covering the whole read log.
            _ce_state = bool(
                _exact44 == (
                    _ck44 > 0 and _log44 == _ck44)
                and (not _exact44
                     or _sha(_tail44)))
        elif _exact44:
            # Migration may earn exact at the
            # same loc; loc-switch migration
            # and unconfigured/genesis never do.
            _ce_state = bool(
                _wit44 ==
                "configured_migration_unverified"
                and _ck44 > 0
                and _log44 == _ck44
                and _sha(_tail44))
        else:
            _ce_state = True
        _coh44("checkpoint_exact_log_tail_"
               "coherence_trust", _ce_state)
        _wr44 = _raw("append_receipt_writes")
        _epoch44 = _raw("repair_epoch")
        if not _has(
                "append_witness",
                "append_receipt_writes",
                "append_witness_log_entries",
                "repair_epoch") \
                or type(_wit44) is not str \
                or _wit44 not in _APPEND_VALUES \
                or not (_wr44 is None
                        or _int(_wr44, 1)) \
                or not (_log44 is None
                        or _int(_log44)) \
                or not _int(_epoch44):
            _rb_state = None
        elif _wr44 is None:
            _rb_state = True
        elif _wit44 in (
                "configured_behind_heal_owed",
                "configured_genesis_unverified"):
            # Behind/genesis at this loc:
            # every receipt write rode a wired
            # append (plus genesis/rotations),
            # as current does. Migration past
            # a switched log is the named
            # exception, current names in w43.
            _rb_state = bool(
                _log44 is not None
                and _wr44 <= _log44 + 1
                + _epoch44)
        elif _wit44.startswith(
                "configured_current") or \
                _wit44 == \
                "configured_migration_unverified":
            _rb_state = True
        else:
            _rb_state = False
        _coh44("receipt_writes_behind_genesis_"
               "log_coherence_trust", _rb_state)
        _leg44 = _raw(
            "legacy_prefix_bound_entries")
        if not _has(
                "append_witness",
                "legacy_prefix_bound_entries",
                "append_witness_checkpoint_entries",
                "append_witness_log_entries") \
                or type(_wit44) is not str \
                or _wit44 not in _APPEND_VALUES \
                or not _int(_leg44) \
                or not _int(_ck44) \
                or not (_log44 is None
                        or _int(_log44)):
            _lb_state = None
        elif _leg44 == 0:
            _lb_state = True
        else:
            # A bound legacy prefix was read
            # in a configured log and bound
            # into the checkpoint at the next
            # wired append; only first-wiring
            # migration may still owe the
            # checkpoint. Retained bound rides
            # after-seen, never owed/genesis.
            _lb_state = bool(
                _wit44 in (
                    "unconfigured_after_seen_named",
                    "configured_migration_unverified",
                    "configured_behind_heal_owed")
                or _wit44.startswith(
                    "configured_current")
                ) and bool(
                _ck44 >= _leg44
                or (_wit44 ==
                    "configured_migration_"
                    "unverified" and _ck44 == 0)
                ) and bool(
                _log44 is None or _log44 >= _leg44)
        _coh44("legacy_bound_checkpoint_witness_"
               "coherence_trust", _lb_state)
        _gen44 = _raw("status_generation")
        _core44 = [
            _head44, _rhead44,
            _raw("repair_chain_digest"),
            _raw("repair_keys_hash"),
            _raw("repair_epoch_anchor"),
            _raw("append_receipt_head_hash"),
            _raw("append_receipt_chain"),
            _tail44]
        if not _has(
                "status_generation", "head",
                "repair_head",
                "repair_chain_digest",
                "repair_keys_hash",
                "repair_epoch_anchor",
                "append_receipt_head_hash",
                "append_receipt_chain",
                "append_witness_checkpoint_tail",
                "seen_txids", "seen_name_hashes",
                "pruned_segments") \
                or not _sha(_gen44) \
                or _sets44 is None or any(
                    not (_v is None or _sha(_v)
                         or (type(_v) is str and _v in (
                             "unconfigured_named_owed",
                             "legacy_v1_migration_"
                             "named")))
                    for _v in _core44):
            _gd_state = None
        else:
            # Generation hashes the whole doc;
            # it is never itself a head, seen/
            # pruned txid, segment head/commit,
            # name hash, receipt/checkpoint/
            # repair hash it binds.
            try:
                (_seen_set, _name_set, _heads,
                 _commits, _entries, _seg_names,
                 _segs44, _heads_list,
                 _seg_heads) = _sets44
                _gd_state = bool(
                    _gen44 not in _core44
                    and _gen44 not in _seen_set
                    and _gen44 not in _name_set
                    and _gen44 not in set(_heads)
                    and _gen44 not in set(_commits)
                    and _gen44 not in _entries
                    and _gen44 not in _seg_names)
            except Exception:
                _gd_state = False
        _coh44("generation_hash_distinct_"
               "coherence_trust", _gd_state)
        _eanch44 = _raw("repair_epoch_anchor")
        if not _has(
                "repair_epoch",
                "repair_epoch_anchor",
                "status_generation",
                "append_receipt_head_hash",
                "append_receipt_chain",
                "append_witness_checkpoint_tail",
                "seen_txids", "seen_name_hashes",
                "pruned_segments") \
                or not _int(_epoch44) \
                or not (_eanch44 is None
                        or _sha(_eanch44)) \
                or not _sha(_gen44) \
                or _sets44 is None:
            _ed_state = None
        elif _epoch44 == 0:
            _ed_state = _eanch44 is None
        else:
            # Epoch anchor digests predecessor
            # state; never itself generation,
            # receipt/checkpoint hash, seen/
            # pruned txid, segment head/commit
            # or name hash (core heads in w40).
            try:
                (_seen_set, _name_set, _heads,
                 _commits, _entries, _seg_names,
                 _segs44, _heads_list,
                 _seg_heads) = _sets44
                _ed_state = bool(
                    _sha(_eanch44)
                    and _eanch44 != _gen44
                    and _eanch44 != _raw(
                        "append_receipt_head_hash")
                    and _eanch44 != _raw(
                        "append_receipt_chain")
                    and _eanch44 != _tail44
                    and _eanch44 not in _seen_set
                    and _eanch44 not in _name_set
                    and _eanch44 not in set(_heads)
                    and _eanch44 not in set(_commits)
                    and _eanch44 not in _entries
                    and _eanch44 not in _seg_names)
            except Exception:
                _ed_state = False
        _coh44("epoch_anchor_hash_distinct_"
               "coherence_trust", _ed_state)
        _alarms44 = _raw("alarms")
        if not _has("alarms") \
                or type(_alarms44) is not list \
                or not all(
                    type(_a) is str
                    for _a in _alarms44):
            _ad_state = None
        else:
            # Producer alarms: mode tokens
            # once each, per-anchor epoch
            # extras (the only repeats, at
            # most one per anchor, four
            # anchors), one append extra last
            # (order in w37). Any other
            # duplicate alarm is forged.
            _epoch_alarms = (
                "unauthenticated_anchor_fork_"
                "named",
                "pre_rotation_predecessor_"
                "verified")
            try:
                _ad_state = bool(
                    sum(_alarms44.count(_t)
                        for _t in _epoch_alarms) <= 4
                    and all(
                        _alarms44.count(_a) == 1
                        or _a in _epoch_alarms
                        for _a in set(_alarms44)))
            except Exception:
                _ad_state = False
        _coh44("alarms_duplicate_epoch_"
               "coherence_trust", _ad_state)

    # Witness45: coherence covered one
    # hundred two relations only; receipt
    # hashes vs segment hashes, checkpoint
    # tail vs repair/segment hashes, repair
    # keys/digest vs cross hashes, seen and
    # segment name hashes vs txids, epoch
    # anchor vs repair hashes, name hashes
    # vs core hashes, and segment commit/
    # entry hashes vs core hashes were
    # per-field only. Candidates assessed:
    # bloom entries-absent exactness has no
    # deterministic bound beyond popcount/
    # estimate (w42/w36); domain vs receipt
    # stamp order is producer-variable by
    # wiring order; checkpoint tail vs
    # generation/epoch-anchor already exact
    # (w44); repair capacity vs receipts
    # already exact (w35/w42) -- originated
    # cross-hash equivalents built instead.
    # Name eight coherence trusts on every
    # return. Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent; incoherent
    # named; evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize45():
        def _coh45(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        def _hash_sets():
            _seen = _raw("seen_txids")
            _names = _raw("seen_name_hashes")
            _segs = _raw("pruned_segments")
            if type(_seen) is not list or not all(
                    _sha(_x) for _x in _seen) \
                    or type(_names) is not list \
                    or type(_segs) is not list:
                return None
            try:
                _name_set = set()
                for _n in _names:
                    if _n is None:
                        continue
                    if type(_n) is not list or \
                            not all(_sha(_x)
                                    for _x in _n):
                        return None
                    _name_set |= set(_n)
                _heads = []
                _commits = []
                _entries = []
                _seg_names = set()
                for _s in _segs:
                    if type(_s) is not dict:
                        return None
                    _h = _s.get("heads")
                    if _h is not None:
                        if type(_h) is not list or \
                                not all(_sha(_x)
                                        for _x in _h):
                            return None
                        _heads += _h
                    if _sha(_s.get("head")):
                        _heads.append(_s["head"])
                    elif _s.get("head") is not None:
                        return None
                    if not _sha(_s.get("commit")):
                        return None
                    _commits.append(_s["commit"])
                    _e = _s.get("entries")
                    if _e is not None:
                        if type(_e) is not list:
                            return None
                        for _x in _e:
                            if type(_x) is not dict \
                                    or not _sha(_x.get(
                                        "txid_sha256")):
                                return None
                            _entries.append(
                                _x["txid_sha256"])
                            _xn = _x.get("name_hashes")
                            if _xn is not None:
                                if type(_xn) is not list \
                                        or not all(
                                            _sha(_y)
                                            for _y in _xn):
                                    return None
                                _seg_names |= set(_xn)
                    _u = _s.get("name_hashes")
                    if _u is not None:
                        if type(_u) is not list or \
                                not all(_sha(_x)
                                        for _x in _u):
                            return None
                        _seg_names |= set(_u)
                return (set(_seen), _name_set,
                        set(_heads), set(_commits),
                        set(_entries), _seg_names)
            except Exception:
                return None
        _sets45 = _hash_sets() if _has(
            "seen_txids", "seen_name_hashes",
            "pruned_segments") else None
        _core45 = {
            "head": _raw("head"),
            "repair_head": _raw("repair_head"),
            "repair_chain_digest": _raw(
                "repair_chain_digest"),
            "repair_keys_hash": _raw(
                "repair_keys_hash"),
            "repair_epoch_anchor": _raw(
                "repair_epoch_anchor"),
            "append_receipt_chain": _raw(
                "append_receipt_chain"),
            "append_receipt_head_hash": _raw(
                "append_receipt_head_hash"),
            "append_witness_checkpoint_tail":
                _raw(
                    "append_witness_checkpoint_"
                    "tail"),
            "status_generation": _raw(
                "status_generation")}
        _core_ok = _has(*_core45) and all(
            _v is None or _sha(_v) or (
                type(_v) is str and _v in (
                    "unconfigured_named_owed",
                    "legacy_v1_migration_named"))
            for _v in _core45.values())
        def _vals(*_ks):
            return [_core45[_k] for _k in _ks
                    if _sha(_core45[_k])]
        def _disjoint(_vals_list, *_sets):
            try:
                return bool(all(
                    _v not in _s
                    for _v in _vals_list
                    for _s in _sets))
            except Exception:
                return False
        if _sets45 is None or not _core_ok:
            _states45 = [None] * 8
        else:
            (_seen45, _names45, _heads45,
             _commits45, _entries45,
             _segnames45) = _sets45
            _seg_all = (_heads45 | _commits45
                        | _entries45 | _segnames45)
            _receipt45 = _vals(
                "append_receipt_chain",
                "append_receipt_head_hash")
            _tail45 = _vals(
                "append_witness_checkpoint_tail")
            _repair45 = _vals(
                "repair_chain_digest",
                "repair_keys_hash")
            _states45 = [
                # Receipt chain/head hash whole
                # receipt docs, never a segment
                # head/commit/entry/name hash or
                # seen txid/name they bind.
                _disjoint(
                    _receipt45, _seg_all,
                    _seen45, _names45),
                # Checkpoint tail hashes a log
                # line, never repair digest/
                # keys/epoch anchor or segment
                # head/commit/entry/name hash.
                _disjoint(
                    _tail45,
                    set(_repair45)
                    | set(_vals(
                        "repair_epoch_anchor")),
                    _seg_all),
                # Repair keys/digest hash repair
                # state, never segment/seen/name
                # hashes or receipt/tail hashes.
                _disjoint(
                    _repair45, _seg_all, _seen45,
                    _names45,
                    set(_receipt45) | set(_tail45)),
                # Seen name hashes hash names,
                # never a seen or pruned-entry
                # txid.
                _disjoint(
                    list(_names45), _seen45,
                    _entries45),
                # Segment name hashes hash
                # names, never an entry/seen
                # txid or segment head/commit.
                _disjoint(
                    list(_segnames45), _entries45,
                    _seen45, _heads45,
                    _commits45),
                # Epoch anchor digests
                # predecessor state, never the
                # repair keys/digest/head or
                # journal head it anchors.
                _disjoint(
                    _vals("repair_epoch_anchor"),
                    set(_repair45) | set(_vals(
                        "repair_head", "head"))),
                # Name hashes (seen+segment)
                # hash names, never a core
                # chain hash: repair digest/
                # keys/epoch anchor, receipt,
                # tail or generation.
                _disjoint(
                    list(_names45 | _segnames45),
                    set(_repair45)
                    | set(_receipt45)
                    | set(_tail45)
                    | set(_vals(
                        "repair_epoch_anchor",
                        "status_generation"))),
                # Segment commits/entries hash
                # segment state/txids, never a
                # receipt, tail, repair keys/
                # digest hash.
                _disjoint(
                    list(_commits45 | _entries45),
                    set(_receipt45) | set(_tail45)
                    | set(_repair45))]
        for _tk45, _st45 in zip((
                "receipt_hashes_segment_distinct_"
                "coherence_trust",
                "checkpoint_tail_repair_segment_"
                "distinct_coherence_trust",
                "repair_keys_digest_cross_"
                "distinct_coherence_trust",
                "seen_name_hashes_txid_disjoint_"
                "coherence_trust",
                "segment_name_hashes_txid_"
                "disjoint_coherence_trust",
                "epoch_anchor_repair_hashes_"
                "distinct_coherence_trust",
                "name_hashes_core_hashes_"
                "distinct_coherence_trust",
                "segment_commit_entry_core_"
                "distinct_coherence_trust"),
                _states45):
            _coh45(_tk45, _st45)
    _finalize41()
    _finalize42()
    _finalize43()
    _finalize44()

    # Witness46: coherence covered one
    # hundred ten relations only; journal/
    # repair head vs receipt chain/head
    # hash, core-hash marker placement,
    # genesis no-state conjunctions and
    # epoch-positive seq conjunction were
    # per-field only. Candidates assessed:
    # seen magnitude beyond cap/legacy
    # offset, attested vs weakened beyond
    # stamp and name-hash None order
    # (seen sorts by at, so clock skew
    # puts present modern entries before
    # owed legacy entries, breaker) are
    # producer-genuine in named shapes;
    # bloom entries-absent has no
    # deterministic bound beyond popcount/
    # estimate; domain vs receipt stamp
    # order is producer-variable by wiring
    # order -- originated equivalents
    # built instead. Name eight coherence
    # trusts on every return. Raw status
    # producer values are inputs; fallback
    # never manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk knobs/
    # blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize46():
        def _coh46(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _markers46 = (
            "unconfigured_named_owed",
            "legacy_v1_migration_named")
        def _pair46(_a, _b):
            # Distinct hash domains; a marker
            # or owed None on either side is
            # producer shape, never equality.
            # Junk/absent names missing.
            if not _has(_a, _b):
                return None
            _va, _vb = _raw(_a), _raw(_b)
            if not all(
                    _v is None or _sha(_v) or (
                        type(_v) is str
                        and _v in _markers46)
                    for _v in (_va, _vb)):
                return None
            try:
                return bool(
                    not (_sha(_va) and _sha(_vb))
                    or _va != _vb)
            except Exception:
                return False
        _core46 = (
            "head", "repair_head",
            "repair_chain_digest",
            "repair_keys_hash",
            "repair_epoch_anchor",
            "append_receipt_chain",
            "append_receipt_head_hash",
            "append_witness_checkpoint_tail",
            "status_generation")
        if not _has(*_core46):
            _marker_state = None
        elif any(
                type(_raw(_k)) is not str
                and _raw(_k) is not None
                for _k in _core46):
            _marker_state = None
        else:
            # Markers ride only the receipt
            # chain; every other core hash is
            # a sha or owed None, and the
            # generation is always a sha.
            # A marker/junk string elsewhere
            # is forged placement.
            try:
                _marker_state = bool(
                    _sha(_raw("status_generation"))
                    and all(
                        _raw(_k) is None
                        or _sha(_raw(_k))
                        for _k in _core46
                        if _k not in (
                            "append_receipt_chain",
                            "status_generation"))
                    and (_sha(_raw(
                        "append_receipt_chain"))
                        or _raw(
                            "append_receipt_chain")
                        in _markers46))
            except Exception:
                _marker_state = False
        def _int46(_v):
            return type(_v) is int and _v >= 0
        _seq46 = _raw("seq")
        _head46 = _raw("head")
        _genesis46 = bool(
            _int46(_seq46) and _seq46 == 0
            and _head46 is None)
        def _genesis_seen46():
            _seen = _raw("seen_txids")
            _names = _raw("seen_name_hashes")
            _segs = _raw("pruned_segments")
            if not _has(
                    "seq", "head", "seen_txids",
                    "seen_name_hashes",
                    "pruned_segments") \
                    or not _int46(_seq46) \
                    or not (_head46 is None
                            or _sha(_head46)) \
                    or type(_seen) is not list \
                    or not all(
                        _sha(_x) for _x in _seen) \
                    or type(_names) is not list \
                    or type(_segs) is not list:
                return None
            if not _genesis46:
                return True
            # No-state genesis doc: no seen
            # entries, name hashes or pruned
            # segments have ever existed.
            return bool(
                not _seen and not _names
                and not _segs)
        def _genesis_repair_append46():
            _keys = (
                "seq", "head", "repair_count",
                "repair_epoch", "repair_chain",
                "repair_head",
                "repair_epoch_anchor",
                "repair_chain_digest",
                "repair_keys_hash",
                "repair_capacity_remaining",
                "bloom_repair_receipts",
                "pre7_rotation_due",
                "append_witness",
                "append_witness_checkpoint_"
                "entries",
                "append_witness_checkpoint_tail",
                "append_witness_log_entries",
                "append_witness_checkpoint_exact",
                "append_receipt",
                "append_receipt_writes",
                "append_receipt_writes_anchored",
                "append_receipt_head_hash",
                "append_receipt_chain",
                "legacy_prefix_bound_entries",
                "legacy_loc")
            if not _has(*_keys) \
                    or not _int46(_seq46) \
                    or not (_head46 is None
                            or _sha(_head46)) \
                    or not all(
                        _int46(_raw(_k))
                        for _k in (
                            "repair_count",
                            "repair_epoch",
                            "repair_capacity_"
                            "remaining",
                            "bloom_repair_receipts",
                            "append_witness_"
                            "checkpoint_entries",
                            "append_receipt_writes_"
                            "anchored",
                            "legacy_prefix_bound_"
                            "entries")) \
                    or type(_raw(
                        "pre7_rotation_due")) \
                    is not bool \
                    or type(_raw(
                        "append_witness_checkpoint_"
                        "exact")) is not bool:
                return None
            if not _genesis46:
                return True
            # No-state genesis doc: repair,
            # append witness/receipt, legacy
            # prefix and pre7 state are all
            # untouched/owed, capacity full.
            try:
                return bool(
                    _raw("repair_count") == 0
                    and _raw("repair_epoch") == 0
                    and _raw("repair_chain") == (
                        "genesis_or_epoch_base")
                    and _raw("repair_head") is None
                    and _raw(
                        "repair_epoch_anchor")
                    is None
                    and _raw(
                        "repair_chain_digest")
                    is None
                    and _raw("repair_keys_hash")
                    is None
                    and _raw(
                        "repair_capacity_"
                        "remaining") == _REPAIR_CAP
                    and _raw(
                        "bloom_repair_receipts")
                    == 0
                    and _raw("pre7_rotation_due")
                    is False
                    and _raw("append_witness") in (
                        "unconfigured_named_owed",
                        "configured_genesis_"
                        "unverified",
                        # Legacy-log no-state is
                        # migration, breaker.
                        "configured_migration_"
                        "unverified")
                    and _raw(
                        "append_witness_"
                        "checkpoint_entries") == 0
                    and _raw(
                        "append_witness_"
                        "checkpoint_tail") is None
                    and _raw(
                        "append_witness_log_"
                        "entries") is None
                    and _raw(
                        "append_witness_"
                        "checkpoint_exact") is False
                    and _raw("append_receipt") in (
                        "unconfigured_named_owed",
                        "configured_migration_"
                        "unverified")
                    and _raw(
                        "append_receipt_writes")
                    is None
                    and _raw(
                        "append_receipt_writes_"
                        "anchored") == 0
                    and _raw(
                        "append_receipt_head_hash")
                    is None
                    and _raw(
                        "append_receipt_chain") == (
                        "unconfigured_named_owed")
                    and _raw(
                        "legacy_prefix_bound_"
                        "entries") == 0
                    and _raw("legacy_loc") == (
                        "no_legacy_prefix"))
            except Exception:
                return False
        def _epoch_positive46():
            _epoch = _raw("repair_epoch")
            if not _has(
                    "seq", "head", "repair_epoch",
                    "repair_epoch_anchor",
                    "repair_head",
                    "repair_chain_digest",
                    "repair_keys_hash") \
                    or not _int46(_seq46) \
                    or not _int46(_epoch) \
                    or not all(
                        _raw(_k) is None
                        or _sha(_raw(_k))
                        for _k in (
                            "head", "repair_head",
                            "repair_epoch_anchor",
                            "repair_chain_digest",
                            "repair_keys_hash")):
                return None
            if _epoch == 0:
                return True
            # Rotation is producer-allowed
            # at seq0 state (breaker), so
            # epoch-positive names only hash
            # presence: head and every
            # repair hash present.
            return bool(
                _sha(_head46)
                and _sha(_raw(
                    "repair_epoch_anchor"))
                and _sha(_raw("repair_head"))
                and _sha(_raw(
                    "repair_chain_digest"))
                and _sha(_raw(
                    "repair_keys_hash")))
        for _tk46, _st46 in zip((
                "head_receipt_chain_distinct_"
                "coherence_trust",
                "head_receipt_head_hash_"
                "distinct_coherence_trust",
                "repair_head_receipt_chain_"
                "distinct_coherence_trust",
                "repair_head_receipt_head_hash_"
                "distinct_coherence_trust",
                "core_hash_marker_placement_"
                "coherence_trust",
                "genesis_no_state_seen_segments_"
                "coherence_trust",
                "genesis_no_state_repair_append_"
                "coherence_trust",
                "epoch_positive_hash_presence_"
                "coherence_trust"), (
                _pair46(
                    "head", "append_receipt_chain"),
                _pair46(
                    "head",
                    "append_receipt_head_hash"),
                _pair46(
                    "repair_head",
                    "append_receipt_chain"),
                _pair46(
                    "repair_head",
                    "append_receipt_head_hash"),
                _marker_state,
                _genesis_seen46(),
                _genesis_repair_append46(),
                _epoch_positive46())):
            _coh46(_tk46, _st46)
    _finalize45()

    # Witness47: coherence covered one
    # hundred eighteen relations only.
    # Candidates assessed: fabricated-
    # distinct hashes are undetectable
    # beyond the distinctness matrix
    # (repair head vs seen/entry txids
    # was its last unnamed cell); count/
    # alarm inflation bounds (seen cap,
    # segment/receipt caps, capacity,
    # alarm exactness) and name-hash
    # None order under clock skew are
    # already exact or producer-genuine
    # in named shapes -- originated
    # finer conjunctions built instead:
    # current-witness log/checkpoint
    # positivity, append migration stamp
    # bound (legacy-log genesis wiring
    # stamps 0, breaker),
    # behind-witness log/checkpoint
    # positivity, receipt behind/
    # migration witness pairing, earned
    # domain configured pairing, earned
    # placement conjunction, post-
    # migration scope conjunction and
    # genesis witness conjunction. Name
    # eight coherence trusts on every
    # return. Raw status producer values
    # are inputs; fallback never
    # manufactures coherence from junk/
    # absent; incoherent named; evil-eq
    # never crashes. Junk knobs/blocked
    # (incl. falsy) void all eight.
    # Display only; gates/refusal order
    # unchanged.
    def _finalize47():
        def _coh47(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int47(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq47 = _raw("seq")
        _wit47 = _raw("append_witness")
        _rec47 = _raw("append_receipt")
        def _current47():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _exact = _raw(
                "append_witness_checkpoint_exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit47) is not str \
                    or _wit47 not in _APPEND_VALUES \
                    or not (_log is None
                            or _int47(_log)) \
                    or not _int47(_ck) \
                    or type(_exact) is not bool:
                return None
            if not _wit47.startswith(
                    "configured_current"):
                return True
            # Current rides a read log with a
            # retained checkpoint inside it;
            # exact exactly at full cover.
            # (Repair-head vs seen/entry txid
            # equality is crafted-legacy
            # accepted, breaker, so that
            # distinctness cell stays named
            # residual, not a trust.)
            return bool(
                _int47(_log, 1)
                and 1 <= _ck <= _log
                and _exact == (_ck == _log))
        def _mig_stamp47():
            _stamp = _raw(
                "append_witness_migration_at_seq")
            if not _has(
                    "seq",
                    "append_witness_migration_"
                    "at_seq") \
                    or not _int47(_seq47) \
                    or not (_stamp is None
                            or _int47(_stamp)):
                return None
            # Migration stamp bound: legacy-
            # log genesis wiring stamps 0
            # (breaker), retained after
            # publish; never future.
            return bool(
                _stamp is None
                or _stamp <= _seq47)
        def _behind47():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries") \
                    or type(_wit47) is not str \
                    or _wit47 not in _APPEND_VALUES \
                    or not (_log is None
                            or _int47(_log)) \
                    or not _int47(_ck):
                return None
            if _wit47 != \
                    "configured_behind_heal_owed":
                return True
            # Behind rides a read log with a
            # retained checkpoint inside it.
            return bool(
                _int47(_log, 1)
                and 1 <= _ck <= _log)
        def _receipt_pair47():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit47) is not str \
                    or _wit47 not in _APPEND_VALUES \
                    or type(_rec47) is not str \
                    or _rec47 not in _RECEIPT_VALUES:
                return None
            if _rec47 not in (
                    "configured_behind_heal_owed",
                    "configured_migration_"
                    "unverified"):
                return True
            # Behind/migration receipt forces
            # the witness behind/migration/
            # genesis, never current or
            # unconfigured (receipt check
            # runs only inside a configured
            # witness on present state).
            return _wit47 in (
                "configured_genesis_unverified",
                "configured_migration_"
                "unverified",
                "configured_behind_heal_owed")
        def _earned_domain47():
            _wdom = _raw("append_witness_domain")
            _rdom = _raw("append_receipt_domain")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_witness_domain",
                    "append_receipt_domain") \
                    or type(_wit47) is not str \
                    or _wit47 not in _APPEND_VALUES \
                    or type(_rec47) is not str \
                    or _rec47 not in _RECEIPT_VALUES \
                    or not _domain_ok(_wdom) \
                    or not _domain_ok(_rdom):
                return None
            try:
                # Earned geometry is read only
                # for a configured witness
                # (state-present genesis on
                # earned geometry included,
                # breaker) and a configured
                # receipt; unconfigured/owed
                # domains are never earned.
                return bool(
                    (not _wdom.startswith(
                        "earned_separate_mount_"
                        "domain")
                     or _wit47 in (
                         "configured_genesis_"
                         "unverified",
                         "configured_migration_"
                         "unverified",
                         "configured_behind_"
                         "heal_owed",
                         "configured_current_keyed",
                         "configured_current_keyed_"
                         "shared_writable_named",
                         "configured_current_"
                         "unauthenticated_named"))
                    and (not _rdom.startswith(
                        "earned_separate_mount_"
                        "domain")
                        or _rec47 not in (
                            "unconfigured_named_"
                            "owed",
                            "configured_blocked")))
            except Exception:
                return False
        def _earned_place47():
            _place = _raw(
                "restore_ancestor_placement")
            _scope = _raw("restore_scope")
            _att = _raw(
                "ancestor_placement_attestation")
            _stamp = _raw(
                "ancestor_placement_at_seq")
            _weak = _raw(
                "ancestor_placement_weakened_"
                "at_seq")
            _gen = _raw("status_generation_auth")
            if not _has(
                    "seq", "restore_scope",
                    "restore_ancestor_placement",
                    "ancestor_placement_"
                    "attestation",
                    "ancestor_placement_at_seq",
                    "ancestor_placement_weakened_"
                    "at_seq",
                    "status_generation_auth") \
                    or not _int47(_seq47) \
                    or type(_place) is not str \
                    or _place not in (
                        "earned_separate_mount_"
                        "domain",
                        "disclosure_only_same_tree",
                        "none_weak_scope",
                        "unverified") \
                    or type(_scope) is not str \
                    or type(_att) is not str \
                    or not (_stamp is None
                            or _int47(_stamp)) \
                    or not (_weak is None
                            or _int47(_weak)) \
                    or type(_gen) is not str:
                return None
            if _place != \
                    "earned_separate_mount_domain":
                return True
            # Earned placement conjunction:
            # clean scope, attested, stamped
            # at-or-before seq unweakened,
            # keyed generation.
            return bool(
                _scope in (
                    "operator_configured_external",
                    "witness_external",
                    "witness_external_"
                    "post_migration",
                    "operator_configured_"
                    "external_post_migration")
                and _att in (
                    "operator_attested_labels_"
                    "not_restore_domain_proof",
                    "serial_unavailable_"
                    "attested_only_not_restore_"
                    "domain_proof")
                and _int47(_stamp)
                and _stamp <= _seq47
                and (_weak is None
                     or _weak < _stamp)
                and _gen == "hmac-sha256")
        def _post_mig47():
            _scope = _raw("restore_scope")
            _stamp = _raw(
                "witness_migration_at_seq")
            _mode = _raw("anchor_mode")
            _place = _raw(
                "restore_ancestor_placement")
            if not _has(
                    "seq", "restore_scope",
                    "witness_migration_at_seq",
                    "anchor_mode",
                    "restore_ancestor_placement") \
                    or not _int47(_seq47) \
                    or type(_scope) is not str \
                    or not (_stamp is None
                            or _int47(_stamp)) \
                    or type(_mode) is not str \
                    or type(_place) is not str:
                return None
            if _scope not in (
                    "witness_external_"
                    "post_migration",
                    "operator_configured_"
                    "external_post_migration"):
                return True
            try:
                _segs = [
                    _s for _s in _mode.split("+")
                    if _s.startswith(
                        "witness_migrated_at_seq_")]
                if len(_segs) != 1:
                    return False
                _digits = _segs[0][len(
                    "witness_migrated_at_seq_"):]
                if not _digits.isdigit() or (
                        len(_digits) > 1
                        and _digits.startswith("0")):
                    return False
                # Post-migration scope rides a
                # stamp at-or-before seq, the
                # mode segment naming it (anchor
                # stamp may exceed state stamp),
                # placement earned/disclosure.
                return bool(
                    _int47(_stamp)
                    and _stamp <= _seq47
                    and _stamp <= int(_digits)
                    and _place in (
                        "earned_separate_mount_"
                        "domain",
                        "disclosure_only_"
                        "same_tree"))
            except Exception:
                return False
        def _genesis_wit47():
            _dom = _raw("append_witness_domain")
            _dstamp = _raw(
                "append_witness_domain_at_seq")
            _mig = _raw(
                "append_witness_migration_at_seq")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_exact")
            _leg = _raw(
                "legacy_prefix_bound_entries")
            if not _has(
                    "seq", "append_witness",
                    "append_receipt",
                    "append_witness_domain",
                    "append_witness_domain_at_seq",
                    "append_witness_migration_"
                    "at_seq",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact",
                    "legacy_prefix_bound_"
                    "entries") \
                    or not _int47(_seq47) \
                    or type(_wit47) is not str \
                    or _wit47 not in _APPEND_VALUES \
                    or type(_rec47) is not str \
                    or _rec47 not in _RECEIPT_VALUES \
                    or not _domain_ok(_dom) \
                    or not (_dstamp is None
                            or _int47(_dstamp)) \
                    or not (_mig is None
                            or _int47(_mig)) \
                    or not _int47(_ck) \
                    or not (_tail is None
                            or _sha(_tail)) \
                    or type(_exact) is not bool \
                    or not _int47(_leg):
                return None
            if _wit47 != \
                    "configured_genesis_unverified":
                return True
            # Genesis witness conjunction:
            # seq0, owed/disclosure/earned
            # domain (state-present genesis
            # reads geometry, breaker), owed
            # domain stamp, retained migration
            # stamp names nothing, no
            # checkpoint/legacy bound, and a
            # non-blocked receipt pairing.
            return bool(
                _seq47 == 0
                and (_dom
                     == "unconfigured_named_owed"
                     or _dom.startswith(
                         "disclosure_")
                     or _dom.startswith(
                         "earned_separate_mount_"
                         "domain"))
                and _dstamp is None
                and _ck == 0
                and _tail is None
                and _exact is False
                and _leg == 0
                and _rec47 != "configured_blocked")
        for _tk47, _st47 in zip((
                "witness_current_log_checkpoint_"
                "positive_coherence_trust",
                "append_migration_stamp_bound_"
                "coherence_trust",
                "witness_behind_log_checkpoint_"
                "positive_coherence_trust",
                "receipt_behind_migration_"
                "witness_pairing_coherence_trust",
                "earned_domain_configured_"
                "pairing_coherence_trust",
                "placement_earned_conjunction_"
                "coherence_trust",
                "scope_post_migration_"
                "conjunction_coherence_trust",
                "genesis_witness_conjunction_"
                "coherence_trust"), (
                _current47(),
                _mig_stamp47(),
                _behind47(),
                _receipt_pair47(),
                _earned_domain47(),
                _earned_place47(),
                _post_mig47(),
                _genesis_wit47())):
            _coh47(_tk47, _st47)

    # Witness48: coherence covered one
    # hundred twenty-six relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals (breaker witness47);
    # fabricated-distinct hashes remain
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: receipt current and receipt
    # unconfigured conjunctions, witness
    # unconfigured conjunction, anchored
    # lag arithmetic, genesis alarm/mode
    # conjunction, bloom fp segment
    # conjunction, domain stamp earned
    # conjunction and receipt migration
    # window conjunction. Name eight
    # coherence trusts on every return.
    # Raw status producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent;
    # incoherent named; evil-eq never
    # crashes. Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize48():
        def _coh48(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int48(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq48 = _raw("seq")
        _wit48 = _raw("append_witness")
        _rec48 = _raw("append_receipt")
        _WIN48 = (
            "pre_anchor_migration_receipt_"
            "rollback_named_until_first_"
            "anchored_publish_not_closed",
            "anchored_or_unconfigured_"
            "no_migration_window")
        def _receipt_fields48():
            _writes = _raw(
                "append_receipt_writes")
            _anch = _raw(
                "append_receipt_writes_anchored")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _at = _raw("append_receipt_at_seq")
            _chain = _raw("append_receipt_chain")
            _rhead = _raw(
                "append_receipt_head_hash")
            if not _has(
                    "append_receipt",
                    "append_receipt_writes",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_anchored_lag",
                    "append_receipt_at_seq",
                    "append_receipt_chain",
                    "append_receipt_head_hash") \
                    or type(_rec48) is not str \
                    or _rec48 not in \
                    _RECEIPT_VALUES \
                    or not (_writes is None
                            or _int48(_writes)) \
                    or not _int48(_anch) \
                    or not (_lag is None
                            or _int48(_lag)) \
                    or not (_at is None
                            or _int48(_at)) \
                    or type(_chain) is not str \
                    or not (_rhead is None
                            or _sha(_rhead)):
                return None
            return (_writes, _anch, _lag, _at,
                    _chain, _rhead)
        def _receipt_current48():
            _f = _receipt_fields48()
            _win = _raw(
                "append_receipt_migration_window")
            if _f is None or not _has(
                    "append_receipt_migration_"
                    "window") \
                    or type(_win) is not str \
                    or _win not in _WIN48:
                return None
            if not _rec48.startswith(
                    "configured_current"):
                return True
            _writes, _anch, _lag, _at, \
                _chain, _rhead = _f
            if _chain == \
                    "legacy_v1_migration_named":
                # Legacy v1 receipt current
                # cell (breaker): no writes/
                # lag/anchored counters yet.
                return bool(
                    _writes is None
                    and _lag is None
                    and _anch == 0)
            # Current receipt conjunction:
            # anchored writes at zero lag on
            # a sha chain/head, no migration
            # window.
            return bool(
                _int48(_writes, 1)
                and _int48(_anch, 1)
                and _lag == 0
                and _int48(_at)
                and _sha(_chain)
                and _sha(_rhead)
                and _win == _WIN48[1])
        def _receipt_unconf48():
            _f = _receipt_fields48()
            if _f is None or not _has(
                    "append_witness") \
                    or type(_wit48) is not str \
                    or _wit48 not in \
                    _APPEND_VALUES:
                return None
            if _rec48 != \
                    "unconfigured_named_owed":
                return True
            _writes, _anch, _lag, _at, \
                _chain, _rhead = _f
            if _wit48 == (
                    "unconfigured_after_seen_"
                    "named"):
                # Receipt has no after-seen
                # value (breaker): owed beside
                # after-seen witness retains
                # anchored/head/stamp; only
                # writes/lag stay absent.
                return bool(
                    _writes is None
                    and _lag is None)
            # Unconfigured receipt writes
            # nothing: owed chain, no head,
            # writes, stamp or lag.
            return bool(
                _chain
                == "unconfigured_named_owed"
                and _rhead is None
                and _writes is None
                and _at is None
                and _lag is None
                and _anch == 0)
        def _witness_unconf48():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_exact")
            _dstamp = _raw(
                "append_witness_domain_at_seq")
            _mig = _raw(
                "append_witness_migration_at_seq")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact",
                    "append_witness_domain_at_seq",
                    "append_witness_migration_"
                    "at_seq") \
                    or type(_wit48) is not str \
                    or _wit48 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int48(_log)) \
                    or not _int48(_ck) \
                    or not (_tail is None
                            or _sha(_tail)) \
                    or type(_exact) is not bool \
                    or not (_dstamp is None
                            or _int48(_dstamp)) \
                    or not (_mig is None
                            or _int48(_mig)):
                return None
            if _wit48 != \
                    "unconfigured_named_owed":
                return True
            # Never-configured witness reads
            # no log and retains no
            # checkpoint, domain or
            # migration stamp (after-seen
            # removal names its own value).
            return bool(
                _log is None
                and _ck == 0
                and _tail is None
                and _exact is False
                and _dstamp is None
                and _mig is None)
        def _lag48():
            _f = _receipt_fields48()
            if _f is None:
                return None
            _writes, _anch, _lag = _f[0], _f[1], _f[2]
            # Lag arithmetic: no writes, no
            # lag; else lag and anchored
            # both inside writes.
            if _writes is None:
                return _lag is None
            return bool(
                _int48(_lag)
                and _lag <= _writes
                and _anch <= _writes)
        def _genesis_alarm48():
            _alarms = _raw("alarms")
            _mode = _raw("anchor_mode")
            _head = _raw("head")
            if not _has(
                    "seq", "alarms", "anchor_mode",
                    "head") \
                    or not _int48(_seq48) \
                    or type(_alarms) is not list \
                    or not all(
                        type(_a) is str
                        for _a in _alarms) \
                    or type(_mode) is not str \
                    or not (_head is None
                            or _sha(_head)):
                return None
            _gen = any(
                _a == "genesis_unverified"
                for _a in _alarms)
            # Genesis alarm rides seq0 with
            # a genesis mode segment; no-
            # state seq0 always alarms it.
            return bool(
                (not _gen
                 or (_seq48 == 0
                     and "genesis_unverified"
                     in _mode))
                and (not (_seq48 == 0
                          and _head is None)
                     or _gen))
        def _bloom_fp48():
            _fp = _raw("pruned_bloom_fp_estimate")
            _segs = _raw("pruned_segments")
            if not _has(
                    "pruned_bloom_fp_estimate",
                    "pruned_segments") \
                    or not (_fp is None
                            or type(_fp) is float) \
                    or type(_segs) is not list:
                return None
            _any = False
            for _s in _segs:
                if type(_s) is not dict:
                    return None
                _bloom = _s.get("txid_bloom")
                if type(_bloom) is not str:
                    continue
                _entries = _s.get("entries")
                _count = _s.get("count")
                if type(_entries) is list \
                        and type(_count) is int \
                        and len(_entries) >= _count:
                    continue
                try:
                    int(_bloom, 16)
                except ValueError:
                    continue
                _any = True
            # Fp estimate exists exactly
            # beside a bloom-only segment
            # (entries-complete segments
            # answer exact, excluded).
            if not _any:
                return _fp is None
            return bool(
                type(_fp) is float
                and 0.0 <= _fp <= 1.0)
        def _domain_stamp48():
            _dom = _raw("append_witness_domain")
            _dstamp = _raw(
                "append_witness_domain_at_seq")
            if not _has(
                    "seq", "append_witness",
                    "append_witness_domain",
                    "append_witness_domain_at_seq") \
                    or not _int48(_seq48) \
                    or type(_wit48) is not str \
                    or _wit48 not in \
                    _APPEND_VALUES \
                    or not _domain_ok(_dom) \
                    or not (_dstamp is None
                            or _int48(_dstamp)):
                return None
            if _dstamp is None:
                return True
            # Domain stamp is set only on
            # earning: earned domain, stamp
            # at-or-before seq, configured
            # witness.
            return bool(
                _dom.startswith(
                    "earned_separate_mount_"
                    "domain")
                and _dstamp <= _seq48
                and not _wit48.startswith(
                    "unconfigured"))
        def _mig_window48():
            _win = _raw(
                "append_receipt_migration_window")
            _anch = _raw(
                "append_receipt_writes_anchored")
            _head = _raw("head")
            if not _has(
                    "seq", "append_receipt",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_migration_"
                    "window", "head") \
                    or not _int48(_seq48) \
                    or type(_rec48) is not str \
                    or _rec48 not in \
                    _RECEIPT_VALUES \
                    or not _int48(_anch) \
                    or type(_win) is not str \
                    or _win not in _WIN48 \
                    or not (_head is None
                            or _sha(_head)):
                return None
            # Pre-anchor window only at
            # genesis or beside a configured
            # receipt with nothing anchored;
            # no-state genesis never names
            # the anchored window.
            if _win == _WIN48[0]:
                return bool(
                    _seq48 == 0
                    or (_rec48
                        != "unconfigured_named_"
                        "owed"
                        and _anch == 0))
            return not (
                _seq48 == 0 and _head is None)
        for _tk48, _st48 in zip((
                "receipt_current_conjunction_"
                "coherence_trust",
                "receipt_unconfigured_"
                "conjunction_coherence_trust",
                "witness_unconfigured_"
                "conjunction_coherence_trust",
                "anchored_lag_arithmetic_"
                "coherence_trust",
                "genesis_alarm_mode_"
                "conjunction_coherence_trust",
                "bloom_fp_segment_conjunction_"
                "coherence_trust",
                "domain_stamp_earned_"
                "conjunction_coherence_trust",
                "receipt_migration_window_"
                "conjunction_coherence_trust"), (
                _receipt_current48(),
                _receipt_unconf48(),
                _witness_unconf48(),
                _lag48(),
                _genesis_alarm48(),
                _bloom_fp48(),
                _domain_stamp48(),
                _mig_window48())):
            _coh48(_tk48, _st48)

    # Witness49: coherence covered one
    # hundred thirty-four relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: witness/receipt blocked
    # status, witness/receipt keyed and
    # unauthenticated generation auth,
    # witness migration log and receipt
    # migration writes conjunctions. Name
    # eight coherence trusts on every
    # return. Raw status producer values
    # are inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize49():
        def _coh49(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int49(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _seq49 = _raw("seq")
        _wit49 = _raw("append_witness")
        _rec49 = _raw("append_receipt")
        _blocked49 = _raw("blocked")
        _gen49 = _raw("status_generation_auth")
        _GEN49 = (
            "hmac-sha256",
            "junk_key_refused_generation_"
            "never_verifies",
            "unkeyed_consistency_named_"
            "not_authenticity")
        def _wit_blocked49():
            if not _has(
                    "append_witness", "blocked") \
                    or type(_wit49) is not str \
                    or _wit49 not in \
                    _APPEND_VALUES \
                    or not (_blocked49 is None
                            or type(_blocked49)
                            is str):
                return None
            if _wit49 != "configured_blocked":
                return True
            # Blocked witness always blocks
            # the status (epoch refusal);
            # an unblocked doc naming it is
            # forged. Genuine blocked docs
            # void above.
            return bool(
                type(_blocked49) is str
                and _blocked49)
        def _rec_blocked49():
            if not _has(
                    "append_receipt",
                    "append_witness", "blocked") \
                    or type(_rec49) is not str \
                    or _rec49 not in \
                    _RECEIPT_VALUES \
                    or type(_wit49) is not str \
                    or _wit49 not in \
                    _APPEND_VALUES \
                    or not (_blocked49 is None
                            or type(_blocked49)
                            is str):
                return None
            if _rec49 != "configured_blocked":
                return True
            # Receipt refusal forces a
            # blocked witness and a blocked
            # status, never either alone.
            return bool(
                _wit49 == "configured_blocked"
                and type(_blocked49) is str
                and _blocked49)
        def _wit_keyed49():
            if not _has(
                    "append_witness",
                    "status_generation_auth") \
                    or type(_wit49) is not str \
                    or _wit49 not in \
                    _APPEND_VALUES \
                    or type(_gen49) is not str \
                    or _gen49 not in _GEN49:
                return None
            if _wit49 not in (
                    "configured_current_keyed",
                    "configured_current_keyed_"
                    "shared_writable_named"):
                return True
            # Keyed-current witness rides
            # the same derived key as the
            # generation HMAC.
            return _gen49 == "hmac-sha256"
        def _rec_keyed49():
            if not _has(
                    "append_receipt",
                    "status_generation_auth") \
                    or type(_rec49) is not str \
                    or _rec49 not in \
                    _RECEIPT_VALUES \
                    or type(_gen49) is not str \
                    or _gen49 not in _GEN49:
                return None
            if _rec49 not in (
                    "configured_current_keyed",
                    "configured_current_keyed_"
                    "shared_writable_named"):
                return True
            return _gen49 == "hmac-sha256"
        def _wit_unauth49():
            if not _has(
                    "append_witness",
                    "status_generation_auth") \
                    or type(_wit49) is not str \
                    or _wit49 not in \
                    _APPEND_VALUES \
                    or type(_gen49) is not str \
                    or _gen49 not in _GEN49:
                return None
            if _wit49 != (
                    "configured_current_"
                    "unauthenticated_named"):
                return True
            # Unauthenticated-current only
            # with no derived key, so the
            # generation is unkeyed too.
            return _gen49 == _GEN49[2]
        def _rec_unauth49():
            if not _has(
                    "append_receipt",
                    "status_generation_auth") \
                    or type(_rec49) is not str \
                    or _rec49 not in \
                    _RECEIPT_VALUES \
                    or type(_gen49) is not str \
                    or _gen49 not in _GEN49:
                return None
            if _rec49 != (
                    "configured_current_"
                    "unauthenticated_named"):
                return True
            return _gen49 == _GEN49[2]
        def _wit_mig_log49():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _auth = _raw("state_auth")
            if not _has(
                    "seq", "state_auth",
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries") \
                    or not _int49(_seq49) \
                    or not (_auth is None
                            or type(_auth) is str) \
                    or type(_wit49) is not str \
                    or _wit49 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int49(_log)) \
                    or not _int49(_ck):
                return None
            if _wit49 != (
                    "configured_migration_"
                    "unverified"):
                return True
            # Migration witness read a log
            # (breaker: first-wiring empty
            # log reads 0, loc-switch rewire
            # retains a checkpoint above the
            # new log); only the no-state
            # legacy-log genesis cell has
            # no log count retained.
            if _seq49 == 0 and _auth is None:
                return _log is None and _ck == 0
            return _int49(_log)
        def _rec_mig_writes49():
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw("append_receipt_chain")
            if not _has(
                    "append_receipt",
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain") \
                    or type(_rec49) is not str \
                    or _rec49 not in \
                    _RECEIPT_VALUES \
                    or not (_writes is None
                            or _int49(_writes)) \
                    or not (_lag is None
                            or _int49(_lag)) \
                    or type(_chain) is not str:
                return None
            if _rec49 != (
                    "configured_migration_"
                    "unverified"):
                return True
            # Migration receipt is the
            # absent-receipt first-wiring
            # cell: no writes/lag counters
            # and the owed chain fallback.
            return bool(
                _writes is None
                and _lag is None
                and _chain
                == "unconfigured_named_owed")
        for _tk49, _st49 in zip((
                "witness_blocked_status_"
                "conjunction_coherence_trust",
                "receipt_blocked_status_"
                "conjunction_coherence_trust",
                "witness_keyed_generation_"
                "conjunction_coherence_trust",
                "receipt_keyed_generation_"
                "conjunction_coherence_trust",
                "witness_unauthenticated_"
                "generation_conjunction_"
                "coherence_trust",
                "receipt_unauthenticated_"
                "generation_conjunction_"
                "coherence_trust",
                "witness_migration_log_"
                "conjunction_coherence_trust",
                "receipt_migration_writes_"
                "conjunction_coherence_trust"), (
                _wit_blocked49(),
                _rec_blocked49(),
                _wit_keyed49(),
                _rec_keyed49(),
                _wit_unauth49(),
                _rec_unauth49(),
                _wit_mig_log49(),
                _rec_mig_writes49())):
            _coh49(_tk49, _st49)

    # Witness50: coherence covered one
    # hundred forty-two relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: witness current/unconfigured
    # receipt pairing, witness keyed and
    # unauthenticated receipt auth, receipt
    # keyed and unauthenticated witness
    # auth, witness behind/migration
    # receipt, and witness after-seen log
    # conjunctions. Name eight coherence
    # trusts on every return. Raw status
    # producer values are inputs; fallback
    # never manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize50():
        def _coh50(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int50(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _wit50 = _raw("append_witness")
        _rec50 = _raw("append_receipt")
        _CUR50 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        _KEY50 = _CUR50[:2]
        def _pair50():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit50) is not str \
                    or _wit50 not in \
                    _APPEND_VALUES \
                    or type(_rec50) is not str \
                    or _rec50 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _wit_current50():
            if _pair50() is None:
                return None
            if _wit50 not in _CUR50:
                return True
            # Current witness tail equals
            # state; a behind/migration
            # receipt would demote it and a
            # blocked receipt would block
            # it. Witness-only owed receipt
            # stays current (producer).
            return _rec50 in (
                ("unconfigured_named_owed",)
                + _CUR50)
        def _wit_unconf50():
            if _pair50() is None:
                return None
            if _wit50 not in (
                    "unconfigured_named_owed",
                    "unconfigured_after_seen_"
                    "named"):
                return True
            # Receipt check runs only inside
            # a configured witness; an
            # unconfigured witness never
            # reads a receipt, owed cell.
            return _rec50 == (
                "unconfigured_named_owed")
        def _wit_keyed50():
            if _pair50() is None:
                return None
            if _wit50 not in _KEY50:
                return True
            # Keyed witness shares the
            # derived key with any current
            # receipt; owed witness-only
            # cell retained.
            return _rec50 in (
                ("unconfigured_named_owed",)
                + _KEY50)
        def _wit_unauth50():
            if _pair50() is None:
                return None
            if _wit50 != _CUR50[2]:
                return True
            return _rec50 in (
                "unconfigured_named_owed",
                _CUR50[2])
        def _rec_keyed50():
            if _pair50() is None:
                return None
            if _rec50 not in _KEY50:
                return True
            # Keyed receipt is read only
            # inside a configured witness
            # on present state; ahead/fork
            # may still block the witness.
            return _wit50 in (
                ("configured_blocked",
                 "configured_genesis_"
                 "unverified",
                 "configured_migration_"
                 "unverified",
                 "configured_behind_heal_"
                 "owed") + _KEY50)
        def _rec_unauth50():
            if _pair50() is None:
                return None
            if _rec50 != _CUR50[2]:
                return True
            return _wit50 in (
                "configured_blocked",
                "configured_genesis_"
                "unverified",
                "configured_migration_"
                "unverified",
                "configured_behind_heal_owed",
                _CUR50[2])
        def _wit_behind_mig50():
            if _pair50() is None:
                return None
            if _wit50 not in (
                    "configured_behind_heal_"
                    "owed",
                    "configured_migration_"
                    "unverified"):
                return True
            # A blocked receipt refusal
            # forces a blocked witness,
            # never behind/migration.
            return _rec50 != (
                "configured_blocked")
        def _wit_after_seen50():
            _log = _raw(
                "append_witness_log_entries")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit50) is not str \
                    or _wit50 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int50(_log)) \
                    or type(_exact) is not bool:
                return None
            if _wit50 != (
                    "unconfigured_after_seen_"
                    "named"):
                return True
            # After-seen removal reads no
            # log; checkpoint exactness is
            # never earned unread.
            return bool(
                _log is None
                and _exact is False)
        for _tk50, _st50 in zip((
                "witness_current_receipt_"
                "pairing_conjunction_"
                "coherence_trust",
                "witness_unconfigured_"
                "receipt_pairing_conjunction_"
                "coherence_trust",
                "witness_keyed_receipt_auth_"
                "conjunction_coherence_trust",
                "witness_unauthenticated_"
                "receipt_auth_conjunction_"
                "coherence_trust",
                "receipt_keyed_witness_auth_"
                "conjunction_coherence_trust",
                "receipt_unauthenticated_"
                "witness_auth_conjunction_"
                "coherence_trust",
                "witness_behind_migration_"
                "receipt_conjunction_"
                "coherence_trust",
                "witness_after_seen_log_"
                "conjunction_coherence_trust"), (
                _wit_current50(),
                _wit_unconf50(),
                _wit_keyed50(),
                _wit_unauth50(),
                _rec_keyed50(),
                _rec_unauth50(),
                _wit_behind_mig50(),
                _wit_after_seen50())):
            _coh50(_tk50, _st50)

    # Witness51: coherence covered one
    # hundred fifty relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: receipt blocked/behind/
    # migration witness pairing, receipt
    # unconfigured/configured domain,
    # receipt owed/migration chain and
    # stamp, and receipt current/behind
    # chain conjunctions. Name eight
    # coherence trusts on every return.
    # Raw producer values are inputs;
    # fallback never manufactures
    # coherence from junk/absent;
    # incoherent named; evil-eq never
    # crashes. Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order unchanged.
    def _finalize51():
        def _coh51(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _wit51 = _raw("append_witness")
        _rec51 = _raw("append_receipt")
        _CUR51 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair51():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit51) is not str \
                    or _wit51 not in \
                    _APPEND_VALUES \
                    or type(_rec51) is not str \
                    or _rec51 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _rec_blocked51():
            if _pair51() is None:
                return None
            if _rec51 != "configured_blocked":
                return True
            # A blocked receipt refusal
            # forces a blocked witness.
            return _wit51 == (
                "configured_blocked")
        def _rec_behind51():
            if _pair51() is None:
                return None
            if _rec51 != (
                    "configured_behind_heal_"
                    "owed"):
                return True
            # Behind receipt demotes a
            # current tail; genesis/
            # migration/blocked witness
            # cells stay producer-genuine.
            return _wit51 in (
                "configured_genesis_"
                "unverified",
                "configured_migration_"
                "unverified",
                "configured_behind_heal_owed",
                "configured_blocked")
        def _rec_mig51():
            if _pair51() is None:
                return None
            if _rec51 != (
                    "configured_migration_"
                    "unverified"):
                return True
            return _wit51 in (
                "configured_genesis_"
                "unverified",
                "configured_migration_"
                "unverified",
                "configured_behind_heal_owed",
                "configured_blocked")
        def _rec_domain51(_owed):
            _dom = _raw(
                "append_receipt_domain")
            if not _has(
                    "append_receipt",
                    "append_receipt_domain") \
                    or type(_rec51) is not str \
                    or _rec51 not in \
                    _RECEIPT_VALUES \
                    or type(_dom) is not str:
                return None
            if _owed:
                if _rec51 != (
                        "unconfigured_named_"
                        "owed"):
                    return True
                return _dom == (
                    "unconfigured_named_owed")
            if _rec51 == (
                    "unconfigured_named_owed"):
                return True
            return bool(
                _dom.startswith(
                    ("earned_", "disclosure_"))
                or _dom == (
                    "unconfigured_after_seen_"
                    "named"))
        def _rec_chain51(_owed):
            _chain = _raw(
                "append_receipt_chain")
            if not _has(
                    "append_receipt",
                    "append_receipt_chain") \
                    or type(_rec51) is not str \
                    or _rec51 not in \
                    _RECEIPT_VALUES \
                    or type(_chain) is not str:
                return None
            if _owed:
                if _rec51 not in (
                        "unconfigured_named_"
                        "owed",
                        "configured_migration_"
                        "unverified"):
                    return True
                # No receipt document was
                # read in owed/migration
                # cells; chain stays owed.
                return _chain == (
                    "unconfigured_named_owed")
            if _rec51 not in (
                    _CUR51 + (
                        "configured_behind_"
                        "heal_owed",)):
                return True
            return bool(
                _chain == (
                    "legacy_v1_migration_"
                    "named")
                or (len(_chain) == 64 and all(
                    _c in "0123456789abcdef"
                    for _c in _chain)))
        def _rec_stamp51():
            _at = _raw("append_receipt_at_seq")
            if not _has(
                    "append_receipt",
                    "append_receipt_at_seq") \
                    or type(_rec51) is not str \
                    or _rec51 not in \
                    _RECEIPT_VALUES \
                    or not (_at is None or (
                        type(_at) is int
                        and _at >= 0)):
                return None
            if _rec51 not in (
                    "unconfigured_named_owed",
                    "configured_migration_"
                    "unverified"):
                return True
            return _at is None
        for _tk51, _st51 in zip((
                "receipt_blocked_witness_"
                "conjunction_coherence_trust",
                "receipt_behind_witness_"
                "conjunction_coherence_trust",
                "receipt_migration_witness_"
                "conjunction_coherence_trust",
                "receipt_unconfigured_domain_"
                "conjunction_coherence_trust",
                "receipt_configured_domain_"
                "conjunction_coherence_trust",
                "receipt_owed_migration_chain_"
                "conjunction_coherence_trust",
                "receipt_owed_migration_stamp_"
                "conjunction_coherence_trust",
                "receipt_current_behind_chain_"
                "conjunction_coherence_trust"), (
                _rec_blocked51(),
                _rec_behind51(),
                _rec_mig51(),
                _rec_domain51(True),
                _rec_domain51(False),
                _rec_chain51(True),
                _rec_stamp51(),
                _rec_chain51(False))):
            _coh51(_tk51, _st51)
    _finalize46()
    _finalize47()
    _finalize48()
    _finalize49()

    # Witness52: coherence covered one
    # hundred fifty-eight relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: witness owed/after-seen/
    # genesis/migration/behind/current/
    # blocked domain and witness
    # unconfigured stamp conjunctions.
    # Name eight coherence trusts on
    # every return. Raw producer values
    # are inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize52():
        def _coh52(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _wit52 = _raw("append_witness")
        _dom52 = _raw("append_witness_domain")
        _CUR52 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair52():
            if not _has(
                    "append_witness",
                    "append_witness_domain") \
                    or type(_wit52) is not str \
                    or _wit52 not in \
                    _APPEND_VALUES \
                    or type(_dom52) is not str:
                return None
            return True
        def _earned52():
            return bool(_dom52.startswith(
                ("earned_", "disclosure_")))
        def _wit_dom52(_vals, _kind):
            if _pair52() is None:
                return None
            if _wit52 not in _vals:
                return True
            if _kind == "owed":
                # No witness path was
                # resolved; domain stays
                # owed (after-seen too).
                return _dom52 == (
                    "unconfigured_named_owed")
            if _kind == "earned":
                # A configured present-state
                # witness read its domain
                # geometry.
                return _earned52()
            # Genesis/migration/blocked keep
            # owed (no-state/junk/removal)
            # or earned/disclosure
            # geometry; never after-seen.
            return bool(
                _dom52 == (
                    "unconfigured_named_owed")
                or _earned52())
        def _wit_stamp52():
            _at = _raw(
                "append_witness_domain_at_seq")
            if not _has(
                    "append_witness",
                    "append_witness_domain_"
                    "at_seq") \
                    or type(_wit52) is not str \
                    or _wit52 not in \
                    _APPEND_VALUES \
                    or not (_at is None or (
                        type(_at) is int
                        and _at >= 0)):
                return None
            if _wit52 not in (
                    "unconfigured_named_owed",
                    "unconfigured_after_seen_"
                    "named"):
                return True
            # Unconfigured witness clears
            # the domain stamp.
            return _at is None
        for _tk52, _st52 in zip((
                "witness_owed_domain_"
                "conjunction_coherence_trust",
                "witness_after_seen_domain_"
                "conjunction_coherence_trust",
                "witness_genesis_domain_"
                "conjunction_coherence_trust",
                "witness_migration_domain_"
                "conjunction_coherence_trust",
                "witness_behind_domain_"
                "conjunction_coherence_trust",
                "witness_current_domain_"
                "conjunction_coherence_trust",
                "witness_blocked_domain_"
                "conjunction_coherence_trust",
                "witness_unconfigured_stamp_"
                "conjunction_coherence_trust"), (
                _wit_dom52(
                    ("unconfigured_named_"
                     "owed",), "owed"),
                _wit_dom52(
                    ("unconfigured_after_"
                     "seen_named",), "owed"),
                _wit_dom52(
                    ("configured_genesis_"
                     "unverified",), "either"),
                _wit_dom52(
                    ("configured_migration_"
                     "unverified",), "either"),
                _wit_dom52(
                    ("configured_behind_"
                     "heal_owed",), "earned"),
                _wit_dom52(_CUR52, "earned"),
                _wit_dom52(
                    ("configured_blocked",),
                    "either"),
                _wit_stamp52())):
            _coh52(_tk52, _st52)

    # Witness53: coherence covered one
    # hundred sixty-six relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: receipt migration/behind/
    # current/blocked domain and receipt
    # owed/migration/current/behind stamp
    # conjunctions. Name eight coherence
    # trusts on every return. Raw producer
    # values are inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize53():
        def _coh53(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _rec53 = _raw("append_receipt")
        _dom53 = _raw("append_receipt_domain")
        _CUR53 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair53():
            if not _has(
                    "append_receipt",
                    "append_receipt_domain") \
                    or type(_rec53) is not str \
                    or _rec53 not in \
                    _RECEIPT_VALUES \
                    or type(_dom53) is not str:
                return None
            return True
        def _earned53():
            return bool(_dom53.startswith(
                ("earned_", "disclosure_")))
        def _rec_dom53(_vals, _kind):
            if _pair53() is None:
                return None
            if _rec53 not in _vals:
                return True
            if _kind == "earned":
                # A configured receipt read
                # its domain geometry.
                return _earned53()
            # Blocked receipt keeps earned/
            # disclosure geometry or the
            # after-seen marker; never owed.
            return bool(
                _earned53()
                or _dom53 == (
                    "unconfigured_after_seen_"
                    "named"))
        def _rec_stamp53(_vals, _kind):
            _at = _raw("append_receipt_at_seq")
            if not _has(
                    "append_receipt",
                    "append_receipt_at_seq") \
                    or type(_rec53) is not str \
                    or _rec53 not in \
                    _RECEIPT_VALUES \
                    or not (_at is None or (
                        type(_at) is int
                        and _at >= 0)):
                return None
            if _rec53 not in _vals:
                return True
            if _kind == "none":
                # Owed/migration receipt read
                # no receipt document stamp.
                return _at is None
            # Current/behind receipt stamp
            # is the anchored/doc seq.
            return type(_at) is int
        for _tk53, _st53 in zip((
                "receipt_migration_domain_"
                "conjunction_coherence_trust",
                "receipt_behind_domain_"
                "conjunction_coherence_trust",
                "receipt_current_domain_"
                "conjunction_coherence_trust",
                "receipt_blocked_domain_"
                "conjunction_coherence_trust",
                "receipt_owed_stamp_"
                "conjunction_coherence_trust",
                "receipt_migration_stamp_"
                "conjunction_coherence_trust",
                "receipt_current_stamp_"
                "conjunction_coherence_trust",
                "receipt_behind_stamp_"
                "conjunction_coherence_trust"), (
                _rec_dom53(
                    ("configured_migration_"
                     "unverified",), "earned"),
                _rec_dom53(
                    ("configured_behind_"
                     "heal_owed",), "earned"),
                _rec_dom53(_CUR53, "earned"),
                _rec_dom53(
                    ("configured_blocked",),
                    "either"),
                _rec_stamp53(
                    ("unconfigured_named_"
                     "owed",), "none"),
                _rec_stamp53(
                    ("configured_migration_"
                     "unverified",), "none"),
                _rec_stamp53(_CUR53, "int"),
                _rec_stamp53(
                    ("configured_behind_"
                     "heal_owed",), "int"))):
            _coh53(_tk53, _st53)

    # Witness54: coherence covered one
    # hundred seventy-four relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: receipt blocked junk-domain
    # and after-seen-domain fields, receipt
    # behind writes dichotomy, receipt owed
    # beside configured witness fields,
    # witness behind/current log presence,
    # witness owed receipt fields and
    # witness blocked owed-domain log
    # conjunctions. Name eight coherence
    # trusts on every return. Raw producer
    # values are inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize54():
        def _coh54(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int54(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha54(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit54 = _raw("append_witness")
        _rec54 = _raw("append_receipt")
        _CUR54 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair54():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit54) is not str \
                    or _wit54 not in \
                    _APPEND_VALUES \
                    or type(_rec54) is not str \
                    or _rec54 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _rec_fields54():
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw(
                "append_receipt_chain")
            _anch = _raw(
                "append_receipt_writes_"
                "anchored")
            _head = _raw(
                "append_receipt_head_hash")
            _at = _raw("append_receipt_at_seq")
            _dom = _raw(
                "append_receipt_domain")
            if not _has(
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_head_hash",
                    "append_receipt_at_seq",
                    "append_receipt_domain") \
                    or not (_writes is None
                            or _int54(_writes)) \
                    or not (_lag is None
                            or _int54(_lag)) \
                    or type(_chain) is not str \
                    or not _int54(_anch) \
                    or not (_head is None
                            or _sha54(_head)) \
                    or not (_at is None
                            or _int54(_at)) \
                    or type(_dom) is not str:
                return None
            return (_writes, _lag, _chain,
                    _anch, _head, _at, _dom)
        def _blocked_dom54(_dom_name,
                           _stamp_none):
            if _pair54() is None:
                return None
            _f = _rec_fields54()
            if _f is None:
                return None
            if _rec54 != "configured_blocked" \
                    or _f[6] != _dom_name:
                return True
            # Junk-path / after-seen blocked
            # receipt read no receipt
            # document: no writes/lag
            # counters, owed chain fallback.
            # Junk path also stamps nothing;
            # after-seen retains its stamp.
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and (not _stamp_none
                     or _f[5] is None))
        def _behind_writes54():
            if _pair54() is None:
                return None
            _f = _rec_fields54()
            if _f is None:
                return None
            if _rec54 != (
                    "configured_behind_heal_"
                    "owed"):
                return True
            # Behind receipt read a document:
            # v2 writes/lag on a sha chain,
            # or the legacy v1 cell with no
            # counters on the legacy chain.
            return bool(
                (_int54(_f[0], 1)
                 and _int54(_f[1])
                 and _sha54(_f[2]))
                or (_f[0] is None
                    and _f[1] is None
                    and _f[2] == (
                        "legacy_v1_migration_"
                        "named")))
        def _owed_configured54():
            if _pair54() is None:
                return None
            _f = _rec_fields54()
            if _f is None:
                return None
            if _rec54 != (
                    "unconfigured_named_owed") \
                    or _wit54.startswith(
                        "unconfigured"):
                return True
            # Owed receipt beside a configured
            # witness was never seen (seen
            # then unconfigured blocks):
            # nothing anchored or retained.
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None
                and _f[6] == (
                    "unconfigured_named_owed"))
        def _wit_log54(_vals):
            _log = _raw(
                "append_witness_log_entries")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries") \
                    or type(_wit54) is not str \
                    or _wit54 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int54(_log)):
                return None
            if _wit54 not in _vals:
                return True
            # Behind/current witness tail was
            # read from a non-empty log.
            return _int54(_log, 1)
        def _wit_owed_fields54():
            if _pair54() is None:
                return None
            _f = _rec_fields54()
            if _f is None:
                return None
            if _wit54 != (
                    "unconfigured_named_owed"):
                return True
            # Never-configured witness never
            # reads a receipt and retains no
            # receipt fields at all.
            return bool(
                _rec54 == (
                    "unconfigured_named_owed")
                and _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None
                and _f[6] == (
                    "unconfigured_named_owed"))
        def _blocked_owed_dom54():
            _dom = _raw(
                "append_witness_domain")
            _log = _raw(
                "append_witness_log_entries")
            _dstamp = _raw(
                "append_witness_domain_at_seq")
            if _pair54() is None:
                return None
            if not _has(
                    "append_witness_domain",
                    "append_witness_log_entries",
                    "append_witness_domain_"
                    "at_seq") \
                    or type(_dom) is not str \
                    or not (_log is None
                            or _int54(_log)) \
                    or not (_dstamp is None
                            or _int54(_dstamp)):
                return None
            if _wit54 != "configured_blocked" \
                    or _dom != (
                        "unconfigured_named_"
                        "owed"):
                return True
            # Blocked witness on an owed
            # domain is the junk-path cell:
            # no log read, no domain stamp,
            # receipt check never reached.
            return bool(
                _log is None
                and _dstamp is None
                and _rec54 == (
                    "unconfigured_named_owed"))
        for _tk54, _st54 in zip((
                "receipt_blocked_junk_domain_"
                "conjunction_coherence_trust",
                "receipt_blocked_after_seen_"
                "domain_conjunction_"
                "coherence_trust",
                "receipt_behind_writes_"
                "conjunction_coherence_trust",
                "receipt_owed_configured_"
                "witness_conjunction_"
                "coherence_trust",
                "witness_behind_log_"
                "conjunction_coherence_trust",
                "witness_current_log_"
                "conjunction_coherence_trust",
                "witness_owed_receipt_fields_"
                "conjunction_coherence_trust",
                "witness_blocked_owed_domain_"
                "conjunction_coherence_trust"), (
                _blocked_dom54(
                    "disclosure_junk_path_"
                    "named", True),
                _blocked_dom54(
                    "unconfigured_after_seen_"
                    "named", False),
                _behind_writes54(),
                _owed_configured54(),
                _wit_log54(
                    ("configured_behind_heal_"
                     "owed",)),
                _wit_log54(_CUR54),
                _wit_owed_fields54(),
                _blocked_owed_dom54())):
            _coh54(_tk54, _st54)

    # Witness55: coherence covered one
    # hundred eighty-two relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: witness after-seen and
    # migration checkpoint dichotomies,
    # witness current/behind checkpoint
    # tail, receipt blocked writes,
    # receipt migration anchored fields,
    # receipt owed beside after-seen
    # witness fields and witness genesis
    # receipt fields conjunctions. Name
    # eight coherence trusts on every
    # return. Raw producer values are
    # inputs; fallback never manufactures
    # coherence from junk/absent;
    # incoherent named; evil-eq never
    # crashes. Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize55():
        def _coh55(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int55(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha55(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit55 = _raw("append_witness")
        _rec55 = _raw("append_receipt")
        _CUR55 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair55():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit55) is not str \
                    or _wit55 not in \
                    _APPEND_VALUES \
                    or type(_rec55) is not str \
                    or _rec55 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _ckpt55():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit55) is not str \
                    or _wit55 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int55(_log)) \
                    or not _int55(_ck) \
                    or not (_tail is None
                            or _sha55(_tail)) \
                    or type(_exact) is not bool:
                return None
            return (_log, _ck, _tail, _exact)
        def _dichotomy55(_f):
            # Checkpoint entries and tail
            # are retained together: empty
            # checkpoint has no tail, a
            # retained checkpoint names it.
            return bool(
                (_f[1] == 0 and _f[2] is None)
                or (_int55(_f[1], 1)
                    and _sha55(_f[2])))
        def _after_seen_ckpt55():
            _f = _ckpt55()
            if _f is None:
                return None
            if _wit55 != (
                    "unconfigured_after_seen_"
                    "named"):
                return True
            return bool(
                _f[0] is None
                and _f[3] is False
                and _dichotomy55(_f))
        def _migration_ckpt55():
            _f = _ckpt55()
            if _f is None:
                return None
            if _wit55 != (
                    "configured_migration_"
                    "unverified"):
                return True
            return _dichotomy55(_f)
        def _tail55(_vals):
            _f = _ckpt55()
            if _f is None:
                return None
            if _wit55 not in _vals:
                return True
            # Current/behind witness rides
            # a read log; checkpoint is
            # either retained inside it
            # with tail named, or the
            # empty pre-checkpoint cell
            # (crash lag at first wiring /
            # legacy pre-checkpoint docs,
            # breaker witness55).
            return bool(
                _int55(_f[0], 1)
                and ((_f[1] == 0
                      and _f[2] is None)
                     or (1 <= _f[1] <= _f[0]
                         and _sha55(_f[2]))))
        def _rec_fields55():
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw(
                "append_receipt_chain")
            _anch = _raw(
                "append_receipt_writes_"
                "anchored")
            _head = _raw(
                "append_receipt_head_hash")
            _at = _raw("append_receipt_at_seq")
            _dom = _raw(
                "append_receipt_domain")
            if not _has(
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_head_hash",
                    "append_receipt_at_seq",
                    "append_receipt_domain") \
                    or not (_writes is None
                            or _int55(_writes)) \
                    or not (_lag is None
                            or _int55(_lag)) \
                    or type(_chain) is not str \
                    or not _int55(_anch) \
                    or not (_head is None
                            or _sha55(_head)) \
                    or not (_at is None
                            or _int55(_at)) \
                    or type(_dom) is not str:
                return None
            return (_writes, _lag, _chain,
                    _anch, _head, _at, _dom)
        def _blocked_writes55():
            if _pair55() is None:
                return None
            _f = _rec_fields55()
            if _f is None:
                return None
            if _rec55 != "configured_blocked":
                return True
            # Blocked receipt read no
            # receipt document in any
            # domain cell: no writes/lag
            # counters, owed chain
            # fallback (anchored/head may
            # be retained from state).
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed"))
        def _migration_anchored55():
            if _pair55() is None:
                return None
            _f = _rec_fields55()
            if _f is None:
                return None
            if _rec55 != (
                    "configured_migration_"
                    "unverified"):
                return True
            # Migration receipt anchored
            # nothing yet: no counters,
            # owed chain, no head/stamp.
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None)
        def _owed_after_seen55():
            if _pair55() is None:
                return None
            _f = _rec_fields55()
            if _f is None:
                return None
            if _rec55 != (
                    "unconfigured_named_owed") \
                    or _wit55 != (
                        "unconfigured_after_"
                        "seen_named"):
                return True
            # Owed receipt beside an
            # after-seen witness was not
            # read: counters/chain/domain/
            # stamp owed, while anchored
            # and head may be retained.
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[5] is None
                and _f[6] == (
                    "unconfigured_named_owed"))
        def _genesis_receipt55():
            if _pair55() is None:
                return None
            _f = _rec_fields55()
            if _f is None:
                return None
            if _wit55 != (
                    "configured_genesis_"
                    "unverified"):
                return True
            # Genesis witness anchored no
            # receipt: owed/migration
            # receipt cell, no counters,
            # anchored, head or stamp.
            return bool(
                _rec55 in (
                    "unconfigured_named_owed",
                    "configured_migration_"
                    "unverified")
                and _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None)
        for _tk55, _st55 in zip((
                "witness_after_seen_checkpoint_"
                "conjunction_coherence_trust",
                "witness_migration_checkpoint_"
                "conjunction_coherence_trust",
                "witness_current_checkpoint_"
                "tail_conjunction_"
                "coherence_trust",
                "witness_behind_checkpoint_"
                "tail_conjunction_"
                "coherence_trust",
                "receipt_blocked_writes_"
                "conjunction_coherence_trust",
                "receipt_migration_anchored_"
                "conjunction_coherence_trust",
                "receipt_owed_after_seen_"
                "fields_conjunction_"
                "coherence_trust",
                "witness_genesis_receipt_"
                "fields_conjunction_"
                "coherence_trust"), (
                _after_seen_ckpt55(),
                _migration_ckpt55(),
                _tail55(_CUR55),
                _tail55(
                    ("configured_behind_heal_"
                     "owed",)),
                _blocked_writes55(),
                _migration_anchored55(),
                _owed_after_seen55(),
                _genesis_receipt55())):
            _coh55(_tk55, _st55)
    _finalize50()
    _finalize51()
    _finalize52()
    _finalize53()
    _finalize54()

    # Witness56: coherence covered one
    # hundred ninety relations only.
    # Candidates assessed: crafted-legacy
    # current ck0 and repair-head txid
    # equality stay accepted named
    # residuals; fabricated-distinct hashes
    # undetectable beyond the distinctness
    # matrix; count/alarm inflation bounds
    # already exact; name-hash None order
    # producer-genuine under clock skew --
    # originated finer conjunctions built
    # instead: witness blocked/owed/genesis
    # checkpoint, witness current/behind
    # checkpoint exact equivalence, receipt
    # current/behind anchored and receipt
    # owed beside unconfigured witness
    # fields conjunctions. Name eight
    # coherence trusts on every return.
    # Raw producer values are inputs;
    # fallback never manufactures coherence
    # from junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void all
    # eight. Display only; gates/refusal
    # order unchanged.
    def _finalize56():
        def _coh56(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int56(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha56(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit56 = _raw("append_witness")
        _rec56 = _raw("append_receipt")
        _CUR56 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair56():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit56) is not str \
                    or _wit56 not in \
                    _APPEND_VALUES \
                    or type(_rec56) is not str \
                    or _rec56 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _ckpt56():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit56) is not str \
                    or _wit56 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int56(_log)) \
                    or not _int56(_ck) \
                    or not (_tail is None
                            or _sha56(_tail)) \
                    or type(_exact) is not bool:
                return None
            return (_log, _ck, _tail, _exact)
        def _dichotomy56(_f):
            return bool(
                (_f[1] == 0 and _f[2] is None)
                or (_int56(_f[1], 1)
                    and _sha56(_f[2])))
        def _exact_impl56(_f):
            # Exact is computed from a read
            # log: exact implies the
            # retained checkpoint covers
            # the whole read log; no read
            # log is never exact.
            return bool(
                (not _f[3]
                 or (_int56(_f[0], 1)
                     and _f[1] == _f[0]
                     and _sha56(_f[2])))
                and (_f[0] is not None
                     or _f[3] is False))
        def _blocked_ckpt56():
            _f = _ckpt56()
            if _f is None:
                return None
            if _wit56 != "configured_blocked":
                return True
            return bool(
                _dichotomy56(_f)
                and _exact_impl56(_f))
        def _owed_ckpt56():
            _f = _ckpt56()
            if _f is None:
                return None
            if _wit56 != (
                    "unconfigured_named_owed"):
                return True
            # Owed witness read no log:
            # checkpoint pair retained
            # together or empty, never
            # exact.
            return bool(
                _f[0] is None
                and _f[3] is False
                and _dichotomy56(_f))
        def _genesis_ckpt56():
            _f = _ckpt56()
            if _f is None:
                return None
            if _wit56 != (
                    "configured_genesis_"
                    "unverified"):
                return True
            # Genesis checkpoint pair is
            # retained together; ck may
            # exceed a rewired read log
            # (anchor-union retention
            # beside seq0 genesis under
            # allow_rollback, breaker
            # witness56).
            return bool(
                _dichotomy56(_f)
                and _exact_impl56(_f))
        def _exact_equiv56(_vals):
            _f = _ckpt56()
            if _f is None:
                return None
            if _wit56 not in _vals:
                return True
            # Current/behind rides a read
            # log; exact is exactly the
            # retained checkpoint covering
            # it (empty cell never exact).
            return bool(
                _int56(_f[0], 1)
                and _f[3] == bool(
                    _f[1] >= 1
                    and _f[1] == _f[0]))
        def _rec_fields56():
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw(
                "append_receipt_chain")
            _anch = _raw(
                "append_receipt_writes_"
                "anchored")
            _head = _raw(
                "append_receipt_head_hash")
            _at = _raw("append_receipt_at_seq")
            _dom = _raw(
                "append_receipt_domain")
            if not _has(
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_head_hash",
                    "append_receipt_at_seq",
                    "append_receipt_domain") \
                    or not (_writes is None
                            or _int56(_writes)) \
                    or not (_lag is None
                            or _int56(_lag)) \
                    or type(_chain) is not str \
                    or not _int56(_anch) \
                    or not (_head is None
                            or _sha56(_head)) \
                    or not (_at is None
                            or _int56(_at)) \
                    or type(_dom) is not str:
                return None
            return (_writes, _lag, _chain,
                    _anch, _head, _at, _dom)
        def _doc_dichotomy56(_f):
            # A read receipt document is
            # either legacy (no writes/lag
            # counters, legacy chain) or
            # current-schema (counters and
            # sha chain together).
            return bool(
                (_f[0] is None
                 and _f[1] is None
                 and _f[2] == (
                     "legacy_v1_migration_"
                     "named"))
                or (_int56(_f[0])
                    and _int56(_f[1])
                    and _sha56(_f[2])))
        def _current_anchored56():
            if _pair56() is None:
                return None
            _f = _rec_fields56()
            if _f is None:
                return None
            if _rec56 not in _CUR56:
                return True
            # Current receipt adopted any
            # writes ahead of anchored:
            # anchored covers writes, and
            # a positive anchored count
            # names its head.
            return bool(
                _doc_dichotomy56(_f)
                and (_f[0] is None
                     or _f[3] >= _f[0])
                and (_f[3] == 0
                     or _sha56(_f[4])))
        def _behind_anchored56():
            if _pair56() is None:
                return None
            _f = _rec_fields56()
            if _f is None:
                return None
            if _rec56 != (
                    "configured_behind_heal_"
                    "owed"):
                return True
            # Behind receipt read a
            # document (stale-domain cell
            # may lag adoption, so no
            # anchored>=writes claim); a
            # positive anchored count
            # names its head.
            return bool(
                _doc_dichotomy56(_f)
                and (_f[3] == 0
                     or _sha56(_f[4])))
        def _owed_unconfigured56():
            if _pair56() is None:
                return None
            _f = _rec_fields56()
            if _f is None:
                return None
            if _rec56 != (
                    "unconfigured_named_owed") \
                    or _wit56 != (
                        "unconfigured_named_"
                        "owed"):
                return True
            # Owed receipt beside an owed
            # witness was not read:
            # counters/chain/domain/stamp
            # owed, anchored/head may be
            # retained.
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[5] is None
                and _f[6] == (
                    "unconfigured_named_owed"))
        for _tk56, _st56 in zip((
                "witness_blocked_checkpoint_"
                "conjunction_coherence_trust",
                "witness_owed_checkpoint_"
                "conjunction_coherence_trust",
                "witness_genesis_checkpoint_"
                "conjunction_coherence_trust",
                "witness_current_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "witness_behind_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "receipt_current_anchored_"
                "conjunction_coherence_trust",
                "receipt_behind_anchored_"
                "conjunction_coherence_trust",
                "receipt_owed_unconfigured_"
                "fields_conjunction_"
                "coherence_trust"), (
                _blocked_ckpt56(),
                _owed_ckpt56(),
                _genesis_ckpt56(),
                _exact_equiv56(_CUR56),
                _exact_equiv56(
                    ("configured_behind_heal_"
                     "owed",)),
                _current_anchored56(),
                _behind_anchored56(),
                _owed_unconfigured56())):
            _coh56(_tk56, _st56)
    _finalize55()

    # Witness57: coherence covered one
    # hundred ninety-eight relations
    # only. Candidates assessed:
    # crafted-legacy current ck0 and
    # repair-head txid equality stay
    # accepted named residuals;
    # fabricated-distinct hashes
    # undetectable beyond the
    # distinctness matrix; count/alarm
    # inflation bounds already exact;
    # name-hash None order
    # producer-genuine under clock
    # skew -- originated finer
    # conjunctions built instead:
    # witness migration checkpoint
    # exact, receipt anchored/head
    # dichotomy across current,
    # behind, blocked, owed beside
    # owed/after-seen, migration and
    # genesis-witness cells. Name
    # eight coherence trusts on every
    # return. Raw producer values are
    # inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize57():
        def _coh57(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int57(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha57(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit57 = _raw("append_witness")
        _rec57 = _raw("append_receipt")
        _CUR57 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _pair57():
            if not _has(
                    "append_witness",
                    "append_receipt") \
                    or type(_wit57) is not str \
                    or _wit57 not in \
                    _APPEND_VALUES \
                    or type(_rec57) is not str \
                    or _rec57 not in \
                    _RECEIPT_VALUES:
                return None
            return True
        def _migration_ckpt_exact57():
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit57) is not str \
                    or _wit57 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int57(_log)) \
                    or not _int57(_ck) \
                    or not (_tail is None
                            or _sha57(_tail)) \
                    or type(_exact) is not bool:
                return None
            if _wit57 != (
                    "configured_migration_"
                    "unverified"):
                return True
            # Migration checkpoint pair is
            # retained together and exact
            # is computed from a read log
            # it wholly covers; no read
            # log is never exact.
            return bool(
                ((_ck == 0 and _tail is None)
                 or (_int57(_ck, 1)
                     and _sha57(_tail)))
                and (not _exact
                     or (_int57(_log, 1)
                         and _ck == _log
                         and _sha57(_tail)))
                and (_log is not None
                     or _exact is False))
        def _rec_fields57():
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw(
                "append_receipt_chain")
            _anch = _raw(
                "append_receipt_writes_"
                "anchored")
            _head = _raw(
                "append_receipt_head_hash")
            _at = _raw("append_receipt_at_seq")
            _dom = _raw(
                "append_receipt_domain")
            if not _has(
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain",
                    "append_receipt_writes_"
                    "anchored",
                    "append_receipt_head_hash",
                    "append_receipt_at_seq",
                    "append_receipt_domain") \
                    or not (_writes is None
                            or _int57(_writes)) \
                    or not (_lag is None
                            or _int57(_lag)) \
                    or type(_chain) is not str \
                    or not _int57(_anch) \
                    or not (_head is None
                            or _sha57(_head)) \
                    or not (_at is None
                            or _int57(_at)) \
                    or type(_dom) is not str:
                return None
            return (_writes, _lag, _chain,
                    _anch, _head, _at, _dom)
        def _anch_head57(_f):
            # Anchored count and its head
            # are retained together: no
            # anchored writes has no head,
            # a retained head names a
            # positive anchored count.
            return bool(
                (_f[3] == 0 and _f[4] is None)
                or (_int57(_f[3], 1)
                    and _sha57(_f[4])))
        def _doc57(_f):
            return bool(
                (_f[0] is None
                 and _f[1] is None
                 and _f[2] == (
                     "legacy_v1_migration_"
                     "named"))
                or (_int57(_f[0])
                    and _int57(_f[1])
                    and _sha57(_f[2])))
        def _current57():
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _rec57 not in _CUR57:
                return True
            return bool(
                _doc57(_f)
                and _anch_head57(_f)
                and (_f[0] is None
                     or _f[3] >= _f[0]))
        def _behind57():
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _rec57 != (
                    "configured_behind_heal_"
                    "owed"):
                return True
            return bool(
                _doc57(_f)
                and _anch_head57(_f))
        def _blocked57():
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _rec57 != "configured_blocked":
                return True
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _anch_head57(_f))
        def _owed57(_wit):
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _rec57 != (
                    "unconfigured_named_owed") \
                    or _wit57 != _wit:
                return True
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[5] is None
                and _f[6] == (
                    "unconfigured_named_owed")
                and _anch_head57(_f))
        def _migration57():
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _rec57 != (
                    "configured_migration_"
                    "unverified"):
                return True
            return bool(
                _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None
                and _anch_head57(_f))
        def _genesis57():
            if _pair57() is None:
                return None
            _f = _rec_fields57()
            if _f is None:
                return None
            if _wit57 != (
                    "configured_genesis_"
                    "unverified"):
                return True
            return bool(
                _rec57 in (
                    "unconfigured_named_owed",
                    "configured_migration_"
                    "unverified")
                and _f[0] is None
                and _f[1] is None
                and _f[2] == (
                    "unconfigured_named_owed")
                and _f[3] == 0
                and _f[4] is None
                and _f[5] is None
                and _anch_head57(_f))
        for _tk57, _st57 in zip((
                "witness_migration_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "receipt_current_anchored_head_"
                "conjunction_coherence_trust",
                "receipt_behind_anchored_head_"
                "conjunction_coherence_trust",
                "receipt_blocked_anchored_head_"
                "conjunction_coherence_trust",
                "receipt_owed_unconfigured_"
                "anchored_head_conjunction_"
                "coherence_trust",
                "receipt_owed_after_seen_"
                "anchored_head_conjunction_"
                "coherence_trust",
                "receipt_migration_anchored_"
                "head_conjunction_"
                "coherence_trust",
                "witness_genesis_anchored_head_"
                "conjunction_coherence_trust"), (
                _migration_ckpt_exact57(),
                _current57(),
                _behind57(),
                _blocked57(),
                _owed57(
                    "unconfigured_named_owed"),
                _owed57(
                    "unconfigured_after_seen_"
                    "named"),
                _migration57(),
                _genesis57())):
            _coh57(_tk57, _st57)
    _finalize56()

    # Witness58: coherence covered two
    # hundred six relations only.
    # Candidates assessed:
    # crafted-legacy current ck0 and
    # repair-head txid equality stay
    # accepted named residuals;
    # fabricated-distinct hashes
    # undetectable beyond the
    # distinctness matrix; count/alarm
    # inflation bounds already exact;
    # name-hash None order
    # producer-genuine under clock
    # skew -- originated finer
    # conjunctions built instead:
    # receipt anchored-lag dichotomy
    # across current, behind, blocked
    # and migration cells, and witness
    # checkpoint exact across blocked,
    # genesis, owed and after-seen
    # cells. Name eight coherence
    # trusts on every return. Raw
    # producer values are inputs;
    # fallback never manufactures
    # coherence from junk/absent;
    # incoherent named; evil-eq never
    # crashes. Junk knobs/blocked
    # (incl. falsy) void all eight.
    # Display only; gates/refusal
    # order unchanged.
    def _finalize58():
        def _coh58(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int58(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha58(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit58 = _raw("append_witness")
        _CUR58 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        # Receipt current values share
        # these names with witness.
        def _rec_lag58(_vals):
            _rec = _raw("append_receipt")
            _writes = _raw(
                "append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _chain = _raw(
                "append_receipt_chain")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_chain") \
                    or type(_wit58) is not str \
                    or _wit58 not in \
                    _APPEND_VALUES \
                    or type(_rec) is not str \
                    or _rec not in \
                    _RECEIPT_VALUES \
                    or not (_writes is None
                            or _int58(_writes)) \
                    or not (_lag is None
                            or _int58(_lag)) \
                    or type(_chain) is not str:
                return None
            if _rec not in _vals:
                return True
            if _vals == (
                    "configured_blocked",) or \
                    _vals == (
                    "configured_migration_"
                    "unverified",):
                # Blocked/migration receipt
                # read no document: no writes
                # and no anchored lag.
                return bool(
                    _writes is None
                    and _lag is None)
            # Lag is computed only from a
            # read receipt document: legacy
            # document has neither writes
            # nor lag; current document lag
            # never exceeds its writes.
            return bool(
                (_writes is None
                 and _lag is None
                 and _chain == (
                     "legacy_v1_migration_"
                     "named"))
                or (_int58(_writes)
                    and _int58(_lag)
                    and _lag <= _writes
                    and _sha58(_chain)))
        def _ckpt_exact58(_wit):
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit58) is not str \
                    or _wit58 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int58(_log)) \
                    or not _int58(_ck) \
                    or not (_tail is None
                            or _sha58(_tail)) \
                    or type(_exact) is not bool:
                return None
            if _wit58 != _wit:
                return True
            # Checkpoint pair retained
            # together; exact computed
            # against a read log wholly
            # covers it (empty log exact
            # has no tail). No read log
            # keeps the retained exact
            # flag unjudged here.
            return bool(
                ((_ck == 0 and _tail is None)
                 or (_int58(_ck, 1)
                     and _sha58(_tail)))
                and (not _exact
                     or _log is None
                     or (_ck == _log
                         and ((_ck == 0
                               and _tail is None)
                              or (_int58(_ck, 1)
                                  and _sha58(
                                      _tail))))))
        for _tk58, _st58 in zip((
                "receipt_current_lag_"
                "conjunction_coherence_trust",
                "receipt_behind_lag_"
                "conjunction_coherence_trust",
                "receipt_blocked_lag_"
                "conjunction_coherence_trust",
                "receipt_migration_lag_"
                "conjunction_coherence_trust",
                "witness_blocked_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "witness_genesis_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "witness_owed_checkpoint_"
                "exact_conjunction_"
                "coherence_trust",
                "witness_after_seen_checkpoint_"
                "exact_conjunction_"
                "coherence_trust"), (
                _rec_lag58(_CUR58),
                _rec_lag58(
                    ("configured_behind_"
                     "heal_owed",)),
                _rec_lag58(
                    ("configured_blocked",)),
                _rec_lag58(
                    ("configured_migration_"
                     "unverified",)),
                _ckpt_exact58(
                    "configured_blocked"),
                _ckpt_exact58(
                    "configured_genesis_"
                    "unverified"),
                _ckpt_exact58(
                    "unconfigured_named_owed"),
                _ckpt_exact58(
                    "unconfigured_after_seen_"
                    "named"))):
            _coh58(_tk58, _st58)
    _finalize57()

    # Witness59: coherence covered two
    # hundred fourteen relations only.
    # Candidates assessed:
    # crafted-legacy current ck0 and
    # repair-head txid equality stay
    # accepted named residuals;
    # fabricated-distinct hashes
    # undetectable beyond the
    # distinctness matrix; count/alarm
    # inflation bounds already exact;
    # name-hash None order
    # producer-genuine under clock
    # skew -- originated finer
    # conjunctions built instead:
    # receipt chain dichotomy across
    # current, behind, blocked,
    # migration and owed cells, and
    # witness log exactness across
    # genesis, blocked and owed cells.
    # Name eight coherence trusts on
    # every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize59():
        def _coh59(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int59(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha59(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit59 = _raw("append_witness")
        _CUR59 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _rec_chain59(_vals):
            _rec = _raw("append_receipt")
            _writes = _raw(
                "append_receipt_writes")
            _chain = _raw(
                "append_receipt_chain")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_writes",
                    "append_receipt_chain") \
                    or type(_wit59) is not str \
                    or _wit59 not in \
                    _APPEND_VALUES \
                    or type(_rec) is not str \
                    or _rec not in \
                    _RECEIPT_VALUES \
                    or not (_writes is None
                            or _int59(_writes)) \
                    or type(_chain) is not str:
                return None
            if _rec not in _vals:
                return True
            if _vals in (
                    ("configured_migration_"
                     "unverified",),
                    ("unconfigured_named_"
                     "owed",)):
                # Migration (receipt absent)
                # and owed (unconfigured)
                # read no receipt document:
                # no writes, owed chain.
                return bool(
                    _writes is None
                    and _chain == (
                        "unconfigured_named_"
                        "owed"))
            if _vals == (
                    "configured_blocked",):
                # Blocked either read no
                # document (owed chain) or
                # read one before refusing
                # (sha chain with writes,
                # legacy chain without).
                return bool(
                    (_writes is None
                     and _chain in (
                         "unconfigured_named_"
                         "owed",
                         "legacy_v1_migration_"
                         "named"))
                    or (_int59(_writes)
                        and _sha59(_chain)))
            # Current/behind read a
            # document: current-schema
            # chain is its sha beside
            # writes; legacy chain has
            # no writes.
            return bool(
                (_int59(_writes)
                 and _sha59(_chain))
                or (_writes is None
                    and _chain == (
                        "legacy_v1_migration_"
                        "named")))
        def _wit_log59(_wit):
            _log = _raw(
                "append_witness_log_entries")
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            _exact = _raw(
                "append_witness_checkpoint_"
                "exact")
            if not _has(
                    "append_witness",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail",
                    "append_witness_checkpoint_"
                    "exact") \
                    or type(_wit59) is not str \
                    or _wit59 not in \
                    _APPEND_VALUES \
                    or not (_log is None
                            or _int59(_log)) \
                    or not _int59(_ck) \
                    or not (_tail is None
                            or _sha59(_tail)) \
                    or type(_exact) is not bool:
                return None
            if _wit59 != _wit:
                return True
            if _wit == (
                    "unconfigured_named_owed"):
                # Never-configured witness
                # reads no log and retains
                # no checkpoint at all.
                return bool(
                    _log is None
                    and _ck == 0
                    and _tail is None
                    and not _exact)
            # Genesis/blocked: log count
            # is set only by a log read
            # past the checkpoint check,
            # and exact is computed at
            # that read as ck>0 and
            # ck==log. No read log (state
            # absent genesis, early
            # blocked) keeps exact False;
            # genesis without a read also
            # retains no checkpoint.
            if _log is None:
                if _wit == (
                        "configured_genesis_"
                        "unverified"):
                    return bool(
                        _ck == 0
                        and _tail is None
                        and not _exact)
                return bool(not _exact)
            return bool(
                ((_ck == 0 and _tail is None)
                 or (_int59(_ck, 1)
                     and _sha59(_tail)))
                and _exact == (
                    _ck > 0 and _ck == _log))
        for _tk59, _st59 in zip((
                "receipt_current_chain_"
                "conjunction_coherence_trust",
                "receipt_behind_chain_"
                "conjunction_coherence_trust",
                "receipt_blocked_chain_"
                "conjunction_coherence_trust",
                "receipt_migration_chain_"
                "conjunction_coherence_trust",
                "receipt_owed_chain_"
                "conjunction_coherence_trust",
                "witness_genesis_log_"
                "conjunction_coherence_trust",
                "witness_blocked_log_"
                "conjunction_coherence_trust",
                "witness_owed_log_"
                "conjunction_coherence_trust"), (
                _rec_chain59(_CUR59),
                _rec_chain59(
                    ("configured_behind_"
                     "heal_owed",)),
                _rec_chain59(
                    ("configured_blocked",)),
                _rec_chain59(
                    ("configured_migration_"
                     "unverified",)),
                _rec_chain59(
                    ("unconfigured_named_"
                     "owed",)),
                _wit_log59(
                    "configured_genesis_"
                    "unverified"),
                _wit_log59(
                    "configured_blocked"),
                _wit_log59(
                    "unconfigured_named_"
                    "owed"))):
            _coh59(_tk59, _st59)
    _finalize58()

    # Witness60: coherence covered two
    # hundred twenty-two relations only.
    # Candidates assessed:
    # crafted-legacy current ck0 and
    # repair-head txid equality stay
    # accepted named residuals;
    # fabricated-distinct hashes
    # undetectable beyond the
    # distinctness matrix; count/alarm
    # inflation bounds already exact;
    # name-hash None order
    # producer-genuine under clock
    # skew -- originated finer
    # conjunctions built instead:
    # witness checkpoint tail
    # dichotomy across genesis,
    # blocked, owed, after-seen and
    # migration cells, and receipt
    # blocked stamp, owed lag and
    # current writes conjunctions.
    # Name eight coherence trusts on
    # every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize60():
        def _coh60(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int60(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha60(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit60 = _raw("append_witness")
        _CUR60 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _rec_blocked_stamp60():
            _rec = _raw("append_receipt")
            _stamp = _raw("append_receipt_at_seq")
            _seq = _raw("seq")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_at_seq",
                    "seq")                     or type(_wit60) is not str                     or _wit60 not in                     _APPEND_VALUES                     or type(_rec) is not str                     or _rec not in                     _RECEIPT_VALUES                     or not _int60(_seq)                     or not (_stamp is None
                            or _int60(_stamp)):
                return None
            if _rec != "configured_blocked":
                return True
            # Blocked stamp is owed only
            # when producer knows it, and
            # never from the future.
            return bool(
                _stamp is None or _stamp <= _seq)
        def _rec_owed_lag60():
            _rec = _raw("append_receipt")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _writes = _raw(
                "append_receipt_writes")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_anchored_lag",
                    "append_receipt_writes")                     or type(_wit60) is not str                     or _wit60 not in                     _APPEND_VALUES                     or type(_rec) is not str                     or _rec not in                     _RECEIPT_VALUES                     or not (_lag is None
                            or _int60(_lag))                     or not (_writes is None
                            or _int60(_writes)):
                return None
            if _rec != "unconfigured_named_owed":
                return True
            # Owed reads no receipt
            # document: no writes, no lag.
            return bool(
                _writes is None and _lag is None)
        def _rec_current_writes60():
            _rec = _raw("append_receipt")
            _writes = _raw(
                "append_receipt_writes")
            _chain = _raw(
                "append_receipt_chain")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_writes",
                    "append_receipt_chain")                     or type(_wit60) is not str                     or _wit60 not in                     _APPEND_VALUES                     or type(_rec) is not str                     or _rec not in                     _RECEIPT_VALUES                     or not (_writes is None
                            or _int60(_writes))                     or type(_chain) is not str:
                return None
            if _rec not in _CUR60:
                return True
            # Current writes are present
            # exactly beside a sha chain;
            # legacy current has neither.
            return bool(
                (_int60(_writes, 1)
                 and _sha60(_chain))
                or (_writes is None
                    and _chain == (
                        "legacy_v1_migration_"
                        "named")))
        def _wit_tail60(_wit):
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            if not _has(
                    "append_witness",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail") \
                    or type(_wit60) is not str \
                    or _wit60 not in \
                    _APPEND_VALUES \
                    or not _int60(_ck) \
                    or not (_tail is None
                            or _sha60(_tail)):
                return None
            if _wit60 != _wit:
                return True
            if _wit in (
                    "configured_genesis_"
                    "unverified",
                    "unconfigured_named_owed"):
                # Genesis/owed retain no
                # checkpoint in the cells
                # witness59 proved for log;
                # tail dichotomy here is the
                # ck/tail pair alone, so a
                # retained pair beside a
                # genesis/owed label is not
                # named by this trust.
                return bool(
                    (_ck > 0) == (_tail is not None))
            # Blocked retains the checkpoint
            # pair read before refusing, or
            # no pair when refused early.
            return bool(
                (_ck > 0) == (_tail is not None))
        for _tk60, _st60 in zip((
                "witness_genesis_tail_"
                "conjunction_coherence_trust",
                "witness_blocked_tail_"
                "conjunction_coherence_trust",
                "witness_owed_tail_"
                "conjunction_coherence_trust",
                "witness_after_seen_tail_"
                "conjunction_coherence_trust",
                "witness_migration_tail_"
                "conjunction_coherence_trust",
                "receipt_blocked_stamp_"
                "conjunction_coherence_trust",
                "receipt_owed_lag_"
                "conjunction_coherence_trust",
                "receipt_current_writes_"
                "conjunction_coherence_trust"), (
                _wit_tail60(
                    "configured_genesis_"
                    "unverified"),
                _wit_tail60(
                    "configured_blocked"),
                _wit_tail60(
                    "unconfigured_named_"
                    "owed"),
                _wit_tail60(
                    "unconfigured_after_seen_"
                    "named"),
                _wit_tail60(
                    "configured_migration_"
                    "unverified"),
                _rec_blocked_stamp60(),
                _rec_owed_lag60(),
                _rec_current_writes60())):
            _coh60(_tk60, _st60)
    _finalize59()

    # Witness61: coherence covered two
    # hundred thirty relations only.
    # Candidates assessed: seen
    # magnitude beyond cap, bloom
    # estimate range, attested vs
    # weakened beyond stamp, and
    # receipt stamp magnitude vs seq
    # built; witness current/behind
    # tail dichotomy originated to
    # complete the tail cells.
    # Fabricated-distinct hashes,
    # name-hash None order under
    # clock skew, crafted-legacy
    # current ck0 and prefix-junk
    # domain strings stay accepted
    # named residuals (domain exact
    # set already judged per-field).
    # Name eight coherence trusts on
    # every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize61():
        def _coh61(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int61(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        def _sha61(_v):
            return type(_v) is str and len(
                _v) == 64 and all(
                _c in "0123456789abcdef"
                for _c in _v)
        _wit61 = _raw("append_witness")
        _CUR61 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _wit_tail61(_vals):
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _tail = _raw(
                "append_witness_checkpoint_tail")
            if not _has(
                    "append_witness",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail") \
                    or type(_wit61) is not str \
                    or _wit61 not in \
                    _APPEND_VALUES \
                    or not _int61(_ck) \
                    or not (_tail is None
                            or _sha61(_tail)):
                return None
            if _wit61 not in _vals:
                return True
            # Checkpoint pair retained
            # together in current/behind
            # cells too (crafted-legacy
            # current ck0 keeps no tail).
            return bool(
                (_ck > 0) == (_tail is not None))
        def _rec_stamp61(_vals):
            _rec = _raw("append_receipt")
            _stamp = _raw("append_receipt_at_seq")
            _seq = _raw("seq")
            if not _has(
                    "append_witness",
                    "append_receipt",
                    "append_receipt_at_seq",
                    "seq") \
                    or type(_wit61) is not str \
                    or _wit61 not in \
                    _APPEND_VALUES \
                    or type(_rec) is not str \
                    or _rec not in \
                    _RECEIPT_VALUES \
                    or not _int61(_seq) \
                    or not (_stamp is None
                            or _int61(_stamp)):
                return None
            if _rec not in _vals:
                return True
            # Receipt stamp is owed only
            # when producer knows it, and
            # never from the future in
            # current/behind/migration
            # cells (blocked judged in
            # witness60).
            return bool(
                _stamp is None or _stamp <= _seq)
        def _seen_cap61():
            _seen = _raw("seen_txids")
            _names = _raw("seen_name_hashes")
            if not _has(
                    "append_witness",
                    "seen_txids",
                    "seen_name_hashes") \
                    or type(_wit61) is not str \
                    or _wit61 not in \
                    _APPEND_VALUES \
                    or type(_seen) is not list \
                    or type(_names) is not list:
                return None
            # Producer caps seen at the
            # hard cap; magnitude beyond
            # it is not producer shape.
            return bool(
                len(_seen) <= _SEEN_HARD_CAP
                and len(_names) <= _SEEN_HARD_CAP)
        def _bloom_range61():
            _est = _raw("pruned_bloom_fp_estimate")
            _segs = _raw("pruned_segments")
            if not _has(
                    "append_witness",
                    "pruned_bloom_fp_estimate",
                    "pruned_segments") \
                    or type(_wit61) is not str \
                    or _wit61 not in \
                    _APPEND_VALUES \
                    or type(_segs) is not list \
                    or not (_est is None
                            or type(_est) is float
                            or type(_est) is int):
                return None
            # Estimate is a probability
            # over bloom-only segments:
            # absent with no segments,
            # else within [0, 1].
            if not _segs:
                return bool(_est is None)
            return bool(
                _est is None
                or 0 <= _est <= 1)
        def _attest61():
            _att = _raw(
                "ancestor_placement_"
                "attestation")
            _stamp = _raw(
                "ancestor_placement_at_seq")
            _weak = _raw(
                "ancestor_placement_"
                "weakened_at_seq")
            _seq = _raw("seq")
            if not _has(
                    "append_witness",
                    "ancestor_placement_"
                    "attestation",
                    "ancestor_placement_at_seq",
                    "ancestor_placement_"
                    "weakened_at_seq",
                    "seq") \
                    or type(_wit61) is not str \
                    or _wit61 not in \
                    _APPEND_VALUES \
                    or type(_att) is not str \
                    or not _int61(_seq) \
                    or not (_stamp is None
                            or _int61(_stamp)) \
                    or not (_weak is None
                            or _int61(_weak)):
                return None
            if _att not in (
                    "serial_unavailable_"
                    "attested_only_not_restore_"
                    "domain_proof",
                    "operator_attested_labels_"
                    "not_restore_domain_proof"):
                return True
            # Earned attestation requires
            # a placement stamp at or
            # before seq, not weakened
            # at or after that stamp.
            return bool(
                _int61(_stamp)
                and _stamp <= _seq
                and (_weak is None
                     or _weak < _stamp))
        for _tk61, _st61 in zip((
                "witness_current_tail_"
                "conjunction_coherence_trust",
                "witness_behind_tail_"
                "conjunction_coherence_trust",
                "receipt_current_stamp_bound_"
                "conjunction_coherence_trust",
                "receipt_behind_stamp_bound_"
                "conjunction_coherence_trust",
                "receipt_migration_stamp_bound_"
                "conjunction_coherence_trust",
                "seen_magnitude_cap_"
                "conjunction_coherence_trust",
                "bloom_estimate_range_"
                "conjunction_coherence_trust",
                "attestation_weakened_order_"
                "conjunction_coherence_trust"), (
                _wit_tail61(_CUR61),
                _wit_tail61(
                    ("configured_behind_"
                     "heal_owed",)),
                _rec_stamp61(_CUR61),
                _rec_stamp61(
                    ("configured_behind_"
                     "heal_owed",)),
                _rec_stamp61(
                    ("configured_migration_"
                     "unverified",)),
                _seen_cap61(),
                _bloom_range61(),
                _attest61())):
            _coh61(_tk61, _st61)
    _finalize60()

    # Witness62: coherence covered two
    # hundred thirty-eight relations
    # only. Candidates assessed:
    # crafted-legacy current ck0,
    # fabricated-distinct hashes and
    # name-hash None order under clock
    # skew stay accepted named
    # residuals; count/alarm inflation
    # bounds already exact --
    # originated finer conjunctions
    # built instead: witness genesis/
    # after-seen/current/behind/
    # migration/blocked domain stamp
    # bound, and seen txids/names cap
    # split conjunctions. Receipt
    # writes bound assessed and
    # rejected: repair/heal rewrites
    # push writes past seq+1+epoch
    # genuinely (breaker). Name eight
    # coherence trusts on every
    # return. Raw producer values are
    # inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize62():
        def _coh62(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int62(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _wit62 = _raw("append_witness")
        _CUR62 = (
            "configured_current_keyed",
            "configured_current_keyed_"
            "shared_writable_named",
            "configured_current_"
            "unauthenticated_named")
        def _dom_stamp62(_vals):
            _dst = _raw(
                "append_witness_domain_at_seq")
            _seq = _raw("seq")
            if not _has(
                    "append_witness",
                    "append_witness_domain_"
                    "at_seq", "seq") \
                    or type(_wit62) is not str \
                    or _wit62 not in \
                    _APPEND_VALUES \
                    or not _int62(_seq) \
                    or not (_dst is None
                            or _int62(_dst)):
                return None
            if _wit62 not in _vals:
                return True
            # Retained domain stamp is
            # earned at or before seq in
            # genesis/after-seen/current/
            # behind/migration/blocked
            # cells (blocked void-masked
            # by design).
            return bool(
                _dst is None or _dst <= _seq)
        def _seen_cap62(_field):
            _seen = _raw(_field)
            if not _has(
                    "append_witness", _field) \
                    or type(_wit62) is not str \
                    or _wit62 not in \
                    _APPEND_VALUES \
                    or type(_seen) is not list:
                return None
            # Producer caps each seen
            # list at the hard cap.
            return bool(
                len(_seen) <= _SEEN_HARD_CAP)
        for _tk62, _st62 in zip((
                "witness_genesis_domain_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "witness_after_seen_domain_"
                "stamp_bound_conjunction_"
                "coherence_trust",
                "witness_current_domain_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "witness_behind_domain_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "witness_migration_domain_"
                "stamp_bound_conjunction_"
                "coherence_trust",
                "witness_blocked_domain_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "seen_txids_cap_"
                "conjunction_coherence_trust",
                "seen_names_cap_"
                "conjunction_coherence_trust"), (
                _dom_stamp62(
                    ("configured_genesis_"
                     "unverified",)),
                _dom_stamp62(
                    ("unconfigured_after_seen_"
                     "named",)),
                _dom_stamp62(_CUR62),
                _dom_stamp62(
                    ("configured_behind_"
                     "heal_owed",)),
                _dom_stamp62(
                    ("configured_migration_"
                     "unverified",)),
                _dom_stamp62(
                    ("configured_blocked",)),
                _seen_cap62("seen_txids"),
                _seen_cap62(
                    "seen_name_hashes"))):
            _coh62(_tk62, _st62)
    _finalize61()

    # Witness63: coherence covered two
    # hundred forty-six relations
    # only. Candidates assessed:
    # bloom entries exactness and
    # domain/receipt stamp order
    # already exact; name-hash None
    # order under clock skew,
    # fabricated-distinct hashes,
    # crafted-legacy current ck0 and
    # prefix-junk domain strings stay
    # accepted named residuals --
    # originated finer conjunctions
    # built instead: witness owed
    # domain stamp bound, receipt
    # owed/blocked stamp bound, seen
    # txids element shape, pruned
    # segments cap, alarms cap,
    # legacy prefix log bound and
    # checkpoint cap conjunctions.
    # Name eight coherence trusts on
    # every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize63():
        def _coh63(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _int63(_v, _lo=0):
            return type(_v) is int and _v >= _lo
        _wit63 = _raw("append_witness")
        _rec63 = _raw("append_receipt")
        _seq63 = _raw("seq")
        def _wit_owed63():
            _dst = _raw(
                "append_witness_domain_at_seq")
            if not _has(
                    "append_witness",
                    "append_witness_domain_"
                    "at_seq", "seq") \
                    or type(_wit63) is not str \
                    or _wit63 not in \
                    _APPEND_VALUES \
                    or not _int63(_seq63) \
                    or not (_dst is None
                            or _int63(_dst)):
                return None
            if _wit63 != \
                    "unconfigured_named_owed":
                return True
            return bool(
                _dst is None or _dst <= _seq63)
        def _rec_stamp63(_vals):
            _rst = _raw("append_receipt_at_seq")
            if not _has(
                    "append_receipt",
                    "append_receipt_at_seq",
                    "seq") \
                    or type(_rec63) is not str \
                    or _rec63 not in \
                    _RECEIPT_VALUES \
                    or not _int63(_seq63) \
                    or not (_rst is None
                            or _int63(_rst)):
                return None
            if _rec63 not in _vals:
                return True
            if _rec63 == \
                    "unconfigured_named_owed":
                return _rst is None
            return bool(
                _rst is None or _rst <= _seq63)
        def _seen_shape63():
            _seen = _raw("seen_txids")
            if not _has(
                    "append_witness",
                    "seen_txids") \
                    or type(_wit63) is not str \
                    or _wit63 not in \
                    _APPEND_VALUES \
                    or type(_seen) is not list:
                return None
            return bool(all(
                type(_x) is str
                and _SHA_RE.fullmatch(_x)
                for _x in _seen))
        def _cap63(_field, _cap):
            _v = _raw(_field)
            if not _has(
                    "append_witness", _field) \
                    or type(_wit63) is not str \
                    or _wit63 not in \
                    _APPEND_VALUES \
                    or type(_v) is not list:
                return None
            return bool(len(_v) <= _cap)
        def _legacy63():
            _leg = _raw(
                "legacy_prefix_bound_entries")
            _log = _raw(
                "append_witness_log_entries")
            if not _has(
                    "append_witness",
                    "legacy_prefix_bound_"
                    "entries",
                    "append_witness_log_"
                    "entries") \
                    or type(_wit63) is not str \
                    or _wit63 not in \
                    _APPEND_VALUES \
                    or not _int63(_leg) \
                    or not (_log is None
                            or _int63(_log)):
                return None
            # Sticky legacy marker is
            # retained after unconfiguring
            # (log None, unblocked); bound
            # holds beside a read log.
            if _log is None:
                return True
            return bool(_leg <= _log)
        def _ckpt63():
            _ck = _raw(
                "append_witness_checkpoint_"
                "entries")
            _log = _raw(
                "append_witness_log_entries")
            if not _has(
                    "append_witness",
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_log_"
                    "entries") \
                    or type(_wit63) is not str \
                    or _wit63 not in \
                    _APPEND_VALUES \
                    or not _int63(_ck) \
                    or not (_log is None
                            or _int63(_log)):
                return None
            # Sticky checkpoint retained
            # after unconfigure/rewire to
            # shorter log (migration/
            # after-seen, unblocked);
            # bound holds same-loc
            # current/behind only.
            if _wit63 not in (
                    "configured_current_keyed",
                    "configured_current_keyed_"
                    "shared_writable_named",
                    "configured_current_"
                    "unauthenticated_named",
                    "configured_behind_"
                    "heal_owed"):
                return True
            if _log is None:
                return _ck == 0
            return bool(_ck <= _log)
        for _tk63, _st63 in zip((
                "witness_owed_domain_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "receipt_owed_stamp_bound_"
                "conjunction_coherence_trust",
                "receipt_blocked_stamp_"
                "bound_conjunction_"
                "coherence_trust",
                "seen_txids_element_shape_"
                "conjunction_coherence_trust",
                "pruned_segments_cap_"
                "conjunction_coherence_trust",
                "alarms_cap_"
                "conjunction_coherence_trust",
                "legacy_prefix_log_bound_"
                "conjunction_coherence_trust",
                "checkpoint_cap_"
                "conjunction_coherence_trust"), (
                _wit_owed63(),
                _rec_stamp63(
                    ("unconfigured_named_"
                     "owed",)),
                _rec_stamp63(
                    ("configured_blocked",)),
                _seen_shape63(),
                _cap63("pruned_segments", 64),
                _cap63("alarms", 64),
                _legacy63(),
                _ckpt63())):
            _coh63(_tk63, _st63)

    # Witness64: coherence covered two
    # hundred fifty-four relations
    # only. Candidates assessed:
    # name-hash None order under clock
    # skew, fabricated-distinct hashes,
    # crafted-legacy current ck0 and
    # prefix-junk domain strings stay
    # accepted named residuals --
    # originated finer conjunctions
    # built instead: alarms element
    # shape, checkpoint tail shape,
    # receipt head hash shape, receipt
    # chain shape, witness domain
    # shape, receipt domain shape,
    # repair head shape and status
    # generation shape conjunctions.
    # Name eight coherence trusts on
    # every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight. Display
    # only; gates/refusal order
    # unchanged.
    def _finalize64():
        def _coh64(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _sha64(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _wit64 = _raw("append_witness")
        _rec64 = _raw("append_receipt")
        _seq64 = _raw("seq")
        def _wit_ok64():
            return _has("append_witness") \
                and type(_wit64) is str \
                and _wit64 in _APPEND_VALUES
        def _rec_ok64():
            return _has("append_receipt") \
                and type(_rec64) is str \
                and _rec64 in _RECEIPT_VALUES
        def _seq_ok64():
            return _has("seq") \
                and type(_seq64) is int \
                and _seq64 >= 0
        def _alarms_shape64():
            _al = _raw("alarms")
            if not _wit_ok64() \
                    or not _has("alarms") \
                    or type(_al) is not list:
                return None
            _known = set(_ALARM_TOKENS) | {
                "anchor_mode_missing",
                "anchor_mode_unknown",
                "unauthenticated_anchor_"
                "fork_named",
                "pre_rotation_predecessor_"
                "verified",
                "append_witness_blocked"}
            return bool(all(
                type(_a) is str
                and _a in _known
                for _a in _al))
        def _tail_shape64():
            _tail = _raw(
                "append_witness_checkpoint_"
                "tail")
            if not _wit_ok64() or not _has(
                    "append_witness_checkpoint_"
                    "tail"):
                return None
            return bool(
                _tail is None or _sha64(_tail))
        def _rec_head_shape64():
            _hh = _raw(
                "append_receipt_head_hash")
            if not _rec_ok64() or not _has(
                    "append_receipt_head_hash"):
                return None
            return bool(
                _hh is None or _sha64(_hh))
        def _rec_chain_shape64():
            _ch = _raw("append_receipt_chain")
            if not _rec_ok64() or not _has(
                    "append_receipt_chain"):
                return None
            return bool(
                (type(_ch) is str
                 and _ch in (
                     "unconfigured_named_owed",
                     "legacy_v1_migration_"
                     "named"))
                or _sha64(_ch))
        def _wit_domain_shape64():
            _dom = _raw(
                "append_witness_domain")
            if not _wit_ok64() or not _has(
                    "append_witness_domain") \
                    or type(_dom) is not str:
                return None
            return bool(
                _dom in (
                    "unconfigured_named_owed",
                    "earned_separate_mount_"
                    "domain_attested_not_"
                    "restore_domain_proof")
                or (_dom.startswith(
                        "disclosure_")
                    and (_dom.endswith(
                            "_named_not_proof")
                        or _dom.endswith(
                            "_named"))))
        def _rec_domain_shape64():
            _dom = _raw(
                "append_receipt_domain")
            if not _rec_ok64() or not _has(
                    "append_receipt_domain") \
                    or type(_dom) is not str:
                return None
            # Receipt doc domain is only
            # prefix-validated by producer
            # (prefix-junk named residual);
            # bound is the prefix family.
            return bool(_dom.startswith((
                "earned_", "disclosure_",
                "unconfigured_")))
        def _repair_head_shape64():
            _rh = _raw("repair_head")
            if not _seq_ok64() \
                    or not _has("repair_head"):
                return None
            return bool(
                _rh is None or _sha64(_rh))
        def _generation_shape64():
            _gen = _raw("status_generation")
            if not _seq_ok64() or not _has(
                    "status_generation"):
                return None
            return bool(_sha64(_gen))
        for _tk64, _st64 in zip((
                "alarms_element_shape_"
                "conjunction_coherence_trust",
                "checkpoint_tail_shape_"
                "conjunction_coherence_trust",
                "receipt_head_hash_shape_"
                "conjunction_coherence_trust",
                "receipt_chain_shape_"
                "conjunction_coherence_trust",
                "witness_domain_shape_"
                "conjunction_coherence_trust",
                "receipt_domain_shape_"
                "conjunction_coherence_trust",
                "repair_head_shape_"
                "conjunction_coherence_trust",
                "status_generation_shape_"
                "conjunction_coherence_trust"), (
                _alarms_shape64(),
                _tail_shape64(),
                _rec_head_shape64(),
                _rec_chain_shape64(),
                _wit_domain_shape64(),
                _rec_domain_shape64(),
                _repair_head_shape64(),
                _generation_shape64())):
            _coh64(_tk64, _st64)

    # Witness65: coherence covered two
    # hundred sixty-two relations only.
    # Candidates assessed: name-hash
    # None order under clock skew,
    # fabricated-distinct hashes,
    # crafted-legacy current ck0 and
    # prefix-junk domain strings stay
    # accepted named residuals --
    # originated finer conjunctions
    # built instead: repair keys hash
    # shape, repair chain digest shape,
    # repair epoch anchor shape, head
    # shape, repair chain shape, state
    # auth shape, seen name hashes
    # element shape and status
    # generation auth shape
    # conjunctions. Name eight
    # coherence trusts on every return.
    # Raw producer values are inputs;
    # fallback never manufactures
    # coherence from junk/absent;
    # incoherent named; evil-eq never
    # crashes. Junk knobs/blocked
    # (incl. falsy) void all eight.
    # Display only; gates/refusal
    # order unchanged.
    def _finalize65():
        def _coh65(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        def _sha65(_v):
            return type(_v) is str and bool(
                _SHA_RE.fullmatch(_v))
        _seq65 = _raw("seq")
        def _seq_ok65():
            return _has("seq") \
                and type(_seq65) is int \
                and _seq65 >= 0
        def _none_sha65(_field):
            _v = _raw(_field)
            if not _seq_ok65() \
                    or not _has(_field):
                return None
            return bool(
                _v is None or _sha65(_v))
        def _repair_chain_shape65():
            _v = _raw("repair_chain")
            if not _seq_ok65() or not _has(
                    "repair_chain"):
                return None
            return bool(
                type(_v) is str and _v in (
                    "legacy_base_unverified_"
                    "named",
                    "recomputed_current_epoch",
                    "genesis_or_epoch_base"))
        def _state_auth_shape65():
            _v = _raw("state_auth")
            if not _seq_ok65() or not _has(
                    "state_auth"):
                return None
            _bases65 = (
                "hmac-sha256",
                "hmac-sha256+legacy_"
                "fields_unauthenticated",
                "authenticated_"
                "unverified_override",
                "unauthenticated_"
                "downgrade_override",
                "unauthenticated_no_key")
            return bool(
                _v is None or (
                    type(_v) is str and (
                        _v in _bases65 or (
                            _v.endswith(
                                "+state-transplant-"
                                "override")
                            and _v[:-len(
                                "+state-transplant-"
                                "override")]
                            in _bases65))))
        def _seen_name_shape65():
            _v = _raw("seen_name_hashes")
            if not _seq_ok65() or not _has(
                    "seen_name_hashes") \
                    or type(_v) is not list:
                return None
            return bool(all(
                _e is None or (
                    type(_e) is list and all(
                        _sha65(_h) for _h in _e))
                for _e in _v))
        def _gen_auth_shape65():
            _v = _raw(
                "status_generation_auth")
            if not _seq_ok65() or not _has(
                    "status_generation_auth"):
                return None
            return bool(
                type(_v) is str and _v in (
                    "hmac-sha256",
                    "junk_key_refused_"
                    "generation_never_verifies",
                    "unkeyed_consistency_"
                    "named_not_authenticity"))
        for _tk65, _st65 in zip((
                "repair_keys_hash_shape_"
                "conjunction_coherence_trust",
                "repair_chain_digest_shape_"
                "conjunction_coherence_trust",
                "repair_epoch_anchor_shape_"
                "conjunction_coherence_trust",
                "head_shape_"
                "conjunction_coherence_trust",
                "repair_chain_shape_"
                "conjunction_coherence_trust",
                "state_auth_shape_"
                "conjunction_coherence_trust",
                "seen_name_hashes_element_"
                "shape_conjunction_"
                "coherence_trust",
                "status_generation_auth_"
                "shape_conjunction_"
                "coherence_trust"), (
                _none_sha65("repair_keys_hash"),
                _none_sha65(
                    "repair_chain_digest"),
                _none_sha65(
                    "repair_epoch_anchor"),
                _none_sha65("head"),
                _repair_chain_shape65(),
                _state_auth_shape65(),
                _seen_name_shape65(),
                _gen_auth_shape65())):
            _coh65(_tk65, _st65)
    # Witness66: coherence covered two
    # hundred seventy relations only.
    # Candidates assessed: name-hash
    # None order under clock skew,
    # fabricated-distinct hashes,
    # crafted-legacy current ck0 and
    # prefix-junk domain strings stay
    # accepted named residuals --
    # originated finer conjunctions
    # built instead: pruned segment
    # element shape, anchor mode
    # shape, restore scope shape,
    # restore scope bound shape,
    # restore ancestor placement
    # shape, ancestor placement
    # attestation shape, legacy loc
    # shape and pre7 pruned tombstone
    # keys shape conjunctions. Name
    # eight coherence trusts on every
    # return. Raw producer values are
    # inputs; fallback never
    # manufactures coherence from
    # junk/absent; incoherent named;
    # evil-eq never crashes. Junk
    # knobs/blocked (incl. falsy) void
    # all eight. Display only;
    # gates/refusal order unchanged.
    def _finalize66():
        def _coh66(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _seq66 = _raw("seq")
        def _seq_ok66():
            return _has("seq") \
                and type(_seq66) is int \
                and _seq66 >= 0
        def _pruned_shape66():
            _v = _raw("pruned_segments")
            if not _seq_ok66() or not _has(
                    "pruned_segments") \
                    or type(_v) is not list:
                return None
            try:
                return bool(
                    _valid_pruned_segments(
                        _v, _seq66))
            except Exception:
                return False
        def _anchor_mode_shape66():
            _v = _raw("anchor_mode")
            if not _seq_ok66() or not _has(
                    "anchor_mode"):
                return None
            return bool(
                type(_v) is str and _v and all(
                    _c in "abcdefghijklmnopqrstuvwxyz"
                    "0123456789_+-[]:"
                    for _c in _v))
        def _token66(_field, _tokens):
            _v = _raw(_field)
            if not _seq_ok66() or not _has(_field):
                return None
            return bool(
                type(_v) is str and _v in _tokens)
        for _tk66, _st66 in zip((
                "pruned_segments_element_"
                "shape_conjunction_"
                "coherence_trust",
                "anchor_mode_shape_"
                "conjunction_coherence_trust",
                "restore_scope_shape_"
                "conjunction_coherence_trust",
                "restore_scope_bound_shape_"
                "conjunction_coherence_trust",
                "restore_ancestor_placement_"
                "shape_conjunction_"
                "coherence_trust",
                "ancestor_placement_"
                "attestation_shape_"
                "conjunction_coherence_trust",
                "legacy_loc_shape_"
                "conjunction_coherence_trust",
                "pre7_pruned_tombstone_keys_"
                "shape_conjunction_"
                "coherence_trust"), (
                _pruned_shape66(),
                _anchor_mode_shape66(),
                _token66("restore_scope", (
                    "unknown_unverified",
                    "unverified_genesis_or_"
                    "migration",
                    "configured_sibling_parent_"
                    "restore_unprotected",
                    "configured_external_weak_"
                    "unprotected",
                    "operator_configured_"
                    "external_post_migration",
                    "operator_configured_"
                    "external",
                    "witness_weak_unprotected",
                    "witness_external_post_"
                    "migration",
                    "witness_external",
                    "witness_unconfigured_"
                    "unprotected",
                    "default_sibling_parent_"
                    "restore_unprotected",
                    "in_dir_only_restore_"
                    "unprotected",
                    "external_unavailable_"
                    "unprotected")),
                _token66("restore_scope_bound", (
                    "dir_and_parent_only_"
                    "ancestor_restore_"
                    "unprotected",
                    "dir_and_parent_only_post_"
                    "migration_ancestor_"
                    "restore_unprotected",
                    "unverified_no_restore_"
                    "bound",
                    "none_parent_restore_"
                    "unprotected")),
                _token66(
                    "restore_ancestor_placement", (
                    "earned_separate_mount_"
                    "domain",
                    "disclosure_only_same_tree",
                    "none_weak_scope",
                    "unverified")),
                _token66(
                    "ancestor_placement_"
                    "attestation", (
                    "operator_attested_labels_"
                    "not_restore_domain_proof",
                    "serial_unavailable_"
                    "attested_only_not_"
                    "restore_domain_proof",
                    "none_or_disclosure_only")),
                _token66("legacy_loc", (
                    "loc_unproven_named_bound_"
                    "prefix_only",
                    "no_legacy_prefix")),
                _token66(
                    "pre7_pruned_tombstone_keys", (
                    "underivable_named",
                    "none_or_searchable")))):
            _coh66(_tk66, _st66)
    # Witness67: coherence covered two
    # hundred seventy-eight relations
    # only. Candidates assessed:
    # seen name-hash None prefix
    # position, anchor_mode token
    # grammar beyond charset and
    # restore_scope/anchor_mode
    # cross-relation stay accepted
    # named residuals -- originated
    # finer conjunctions built
    # instead: append witness shape,
    # append receipt shape, receipt
    # rollback window shape, append
    # receipt migration window shape,
    # identical copy window shape,
    # post final window shape,
    # coordinated snapshot replay
    # shape and status generation
    # window shape conjunctions.
    # Name eight coherence trusts
    # on every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight.
    # Display only; gates/refusal
    # order unchanged.
    def _finalize67():
        def _coh67(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _seq67 = _raw("seq")
        def _seq_ok67():
            return _has("seq") \
                and type(_seq67) is int \
                and _seq67 >= 0
        def _token67(_field, _tokens):
            _v = _raw(_field)
            if not _seq_ok67() or not _has(_field):
                return None
            return bool(
                type(_v) is str and _v in _tokens)
        for _tk67, _st67 in zip((
                "append_witness_shape_"
                "conjunction_coherence_trust",
                "append_receipt_shape_"
                "conjunction_coherence_trust",
                "receipt_rollback_window_"
                "shape_conjunction_"
                "coherence_trust",
                "append_receipt_migration_"
                "window_shape_conjunction_"
                "coherence_trust",
                "identical_copy_window_"
                "shape_conjunction_"
                "coherence_trust",
                "post_final_window_shape_"
                "conjunction_coherence_trust",
                "coordinated_snapshot_replay_"
                "shape_conjunction_"
                "coherence_trust",
                "status_generation_window_"
                "shape_conjunction_"
                "coherence_trust"), (
                _token67(
                    "append_witness",
                    _APPEND_VALUES),
                _token67(
                    "append_receipt",
                    _RECEIPT_VALUES),
                _token67(
                    "receipt_rollback_window", (
                    "anchored_writes_head_in_"
                    "state_anchor_coordinated_"
                    "restore_incl_receipt_and_"
                    "pre_anchor_migration_"
                    "rollback_named_not_closed",)),
                _token67(
                    "append_receipt_"
                    "migration_window", (
                    "pre_anchor_migration_"
                    "receipt_rollback_named_"
                    "until_first_anchored_"
                    "publish_not_closed",
                    "anchored_or_unconfigured_"
                    "no_migration_window")),
                _token67(
                    "identical_copy_window", (
                    "same_inode_same_tick_"
                    "identical_content_named_"
                    "not_closed",)),
                _token67(
                    "post_final_window", (
                    "swap_after_final_recheck_"
                    "named_caller_window_not_"
                    "closed",)),
                _token67(
                    "coordinated_snapshot_"
                    "replay", (
                    "append_witness_configured_"
                    "current_keyed_snapshot_"
                    "replay_refused",
                    "append_witness_configured_"
                    "unauthenticated_named_not_"
                    "proof",
                    "named_not_closed_external_"
                    "append_only_witness_owed")),
                _token67(
                    "status_generation_window", (
                    "hmac_key_holder_"
                    "authenticity_unkeyed_"
                    "recompute_forgery_named",
                    "junk_key_blocked_"
                    "generation_named_never_"
                    "verifies",
                    "field_binding_consistency_"
                    "recompute_forgery_named_"
                    "not_authenticity")))):
            _coh67(_tk67, _st67)
    # Witness68: coherence covered two
    # hundred eighty-six relations
    # only; witness67 shape trusts
    # accepted any producer token in
    # any context. Candidates
    # assessed: seen name-hash None
    # prefix position, anchor_mode
    # token grammar beyond charset,
    # restore_scope/anchor_mode
    # cross-relation and append
    # checkpoint exact conjunction
    # stay accepted named residuals
    # -- originated cross-context
    # conjunctions built instead:
    # coordinated replay/append
    # witness, generation auth/
    # window, receipt migration
    # window/receipt, restore scope
    # bound/scope, legacy loc/
    # entries, pre7 tombstone/
    # rotation due, attestation/
    # placement and receipt lag/
    # writes conjunctions.
    # Name eight coherence trusts
    # on every return. Raw producer
    # values are inputs; fallback
    # never manufactures coherence
    # from junk/absent; incoherent
    # named; evil-eq never crashes.
    # Junk knobs/blocked (incl.
    # falsy) void all eight.
    # Display only; gates/refusal
    # order unchanged.
    def _finalize68():
        def _coh68(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _seq68 = _raw("seq")
        def _seq_ok68():
            return _has("seq") \
                and type(_seq68) is int \
                and _seq68 >= 0
        def _is(_v, _tokens):
            return type(_v) is str \
                and _v in _tokens
        def _replay68():
            if not _seq_ok68() or not _has(
                    "append_witness",
                    "coordinated_snapshot_"
                    "replay"):
                return None
            _a = _raw("append_witness")
            if not _is(_a, _APPEND_VALUES):
                return False
            if _a == "configured_current_keyed" \
                    and _blocked_raw is None:
                _exp = (
                    "append_witness_configured_"
                    "current_keyed_snapshot_"
                    "replay_refused")
            elif _a == (
                    "configured_current_"
                    "unauthenticated_named"):
                _exp = (
                    "append_witness_configured_"
                    "unauthenticated_named_"
                    "not_proof")
            else:
                _exp = (
                    "named_not_closed_external_"
                    "append_only_witness_owed")
            _v = _raw(
                "coordinated_snapshot_replay")
            return type(_v) is str and _v == _exp
        def _gen68():
            if not _seq_ok68() or not _has(
                    "status_generation_auth",
                    "status_generation_window"):
                return None
            _a = _raw("status_generation_auth")
            _w = _raw("status_generation_window")
            return bool(
                type(_a) is str
                and type(_w) is str
                and (_a, _w) in (
                    ("hmac-sha256",
                     "hmac_key_holder_"
                     "authenticity_unkeyed_"
                     "recompute_forgery_named"),
                    ("unkeyed_consistency_"
                     "named_not_authenticity",
                     "field_binding_consistency_"
                     "recompute_forgery_named_"
                     "not_authenticity"),
                    ("junk_key_refused_"
                     "generation_never_verifies",
                     "junk_key_blocked_"
                     "generation_named_never_"
                     "verifies")))
        def _mig68():
            if not _seq_ok68() or not _has(
                    "append_receipt_migration_"
                    "window", "append_receipt",
                    "append_receipt_writes_"
                    "anchored", "head"):
                return None
            _m = _raw(
                "append_receipt_migration_window")
            _r = _raw("append_receipt")
            _wa = _raw(
                "append_receipt_writes_anchored")
            if not _is(_m, (
                    "pre_anchor_migration_"
                    "receipt_rollback_named_"
                    "until_first_anchored_"
                    "publish_not_closed",
                    "anchored_or_unconfigured_"
                    "no_migration_window")) \
                    or not _is(
                        _r, _RECEIPT_VALUES) \
                    or type(_wa) is not int \
                    or _wa < 0:
                return False
            if _m.startswith("pre_anchor_"):
                return bool(
                    _r != "unconfigured_named_owed"
                    or _raw("head") is None)
            return bool(
                _raw("head") is not None
                and (_r == "unconfigured_"
                     "named_owed" or _wa > 0))
        def _bound68():
            if not _seq_ok68() or not _has(
                    "restore_scope",
                    "restore_scope_bound"):
                return None
            _s = _raw("restore_scope")
            if _is(_s, (
                    "operator_configured_"
                    "external",
                    "witness_external")):
                _exp = (
                    "dir_and_parent_only_"
                    "ancestor_restore_"
                    "unprotected")
            elif _is(_s, (
                    "witness_external_post_"
                    "migration",
                    "operator_configured_"
                    "external_post_migration")):
                _exp = (
                    "dir_and_parent_only_post_"
                    "migration_ancestor_"
                    "restore_unprotected")
            elif _is(_s, (
                    "unverified_genesis_or_"
                    "migration",)):
                _exp = "unverified_no_restore_bound"
            elif _is(_s, (
                    "unknown_unverified",
                    "configured_sibling_parent_"
                    "restore_unprotected",
                    "configured_external_weak_"
                    "unprotected",
                    "witness_weak_unprotected",
                    "witness_unconfigured_"
                    "unprotected",
                    "default_sibling_parent_"
                    "restore_unprotected",
                    "in_dir_only_restore_"
                    "unprotected",
                    "external_unavailable_"
                    "unprotected")):
                _exp = (
                    "none_parent_restore_"
                    "unprotected")
            else:
                return False
            _v = _raw("restore_scope_bound")
            return type(_v) is str and _v == _exp
        def _legacy68():
            if not _seq_ok68() or not _has(
                    "legacy_loc",
                    "legacy_prefix_bound_entries"):
                return None
            _n = _raw(
                "legacy_prefix_bound_entries")
            if type(_n) is not int:
                return False
            _exp = (
                "loc_unproven_named_bound_"
                "prefix_only" if _n > 0
                else "no_legacy_prefix")
            _v = _raw("legacy_loc")
            return type(_v) is str and _v == _exp
        def _pre768():
            if not _seq_ok68() or not _has(
                    "pre7_pruned_tombstone_keys",
                    "pre7_rotation_due"):
                return None
            _v = _raw(
                "pre7_pruned_tombstone_keys")
            _d = _raw("pre7_rotation_due")
            if not _is(_v, (
                    "underivable_named",
                    "none_or_searchable")) \
                    or type(_d) is not bool:
                return False
            return bool(
                (_v == "underivable_named")
                == _d)
        def _att68():
            if not _seq_ok68() or not _has(
                    "ancestor_placement_"
                    "attestation",
                    "restore_ancestor_"
                    "placement"):
                return None
            _a = _raw(
                "ancestor_placement_attestation")
            _p = _raw(
                "restore_ancestor_placement")
            if not _is(_a, (
                    "operator_attested_labels_"
                    "not_restore_domain_proof",
                    "serial_unavailable_"
                    "attested_only_not_"
                    "restore_domain_proof",
                    "none_or_disclosure_only")) \
                    or not _is(_p, (
                        "earned_separate_mount_"
                        "domain",
                        "disclosure_only_same_"
                        "tree",
                        "none_weak_scope",
                        "unverified")):
                return False
            return bool(
                _a == "none_or_disclosure_only"
                or _p == "earned_separate_"
                "mount_domain")
        def _lag68():
            if not _seq_ok68() or not _has(
                    "append_receipt_writes",
                    "append_receipt_anchored_lag",
                    "append_receipt_writes_"
                    "anchored"):
                return None
            _w = _raw("append_receipt_writes")
            _lag = _raw(
                "append_receipt_anchored_lag")
            _wa = _raw(
                "append_receipt_writes_anchored")
            if type(_wa) is not int or _wa < 0:
                return False
            if _w is None:
                return _lag is None
            return bool(
                type(_w) is int and _w >= 1
                and type(_lag) is int
                and _wa <= _w
                and _w - _wa <= _lag <= _w)
        for _tk68, _st68 in zip((
                "coordinated_snapshot_replay_"
                "append_witness_conjunction_"
                "coherence_trust",
                "status_generation_auth_"
                "window_conjunction_"
                "coherence_trust",
                "append_receipt_migration_"
                "window_receipt_conjunction_"
                "coherence_trust",
                "restore_scope_bound_scope_"
                "conjunction_coherence_trust",
                "legacy_loc_entries_"
                "conjunction_coherence_trust",
                "pre7_tombstone_rotation_due_"
                "conjunction_coherence_trust",
                "ancestor_attestation_"
                "placement_conjunction_"
                "coherence_trust",
                "append_receipt_anchored_lag_"
                "writes_conjunction_"
                "coherence_trust"), (
                _replay68(), _gen68(), _mig68(),
                _bound68(), _legacy68(),
                _pre768(), _att68(), _lag68())):
            _coh68(_tk68, _st68)

    def _finalize69():
        def _coh69(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _seq69 = _raw("seq")
        def _seq_ok69():
            return _has("seq") \
                and type(_seq69) is int \
                and _seq69 >= 0
        def _is(_v, _tokens):
            return type(_v) is str \
                and _v in _tokens
        def _sha64(_v):
            return type(_v) is str and len(_v) == 64 \
                and all(_c in "0123456789abcdef"
                        for _c in _v)
        def _domain_ok(_v, _receipt=False):
            if type(_v) is not str:
                return False
            if _v in (
                    "earned_separate_mount_domain_"
                    "attested_not_restore_domain_proof",
                    "unconfigured_named_owed",
                    "disclosure_geometry_unreadable_"
                    "named"):
                return True
            if _receipt and _v in (
                    "unconfigured_after_seen_named",
                    "disclosure_junk_path_named",
                    "disclosure_same_domain_as_log_"
                    "named_not_proof"):
                return True
            if not _receipt and _v == (
                    "disclosure_junk_path_named_"
                    "not_proof"):
                return True
            if re.fullmatch(
                    r"disclosure_(volatile_or_remote_"
                    r"fstype|fstype_not_persistent_"
                    r"local_allowlist)_"
                    r"[A-Za-z0-9_.\-]+"
                    r"_named_not_proof", _v):
                return True
            return _v in tuple(
                "disclosure_" + _n
                + "_named_not_proof"
                for _n in (
                    "same_tree", "unreadable",
                    "mountinfo_unreadable_named",
                    "zfs_vdev_unverified_named_"
                    "disclosure",
                    "same_disk_serial_partial_"
                    "coverage_named_disclosure",
                    "serial_unavailable_attested_"
                    "env_junk_named_disclosure",
                    "not_root_separated",
                    "same_device",
                    "same_mount_source_bind_or_"
                    "remount", "same_mount_id",
                    "mountinfo_st_dev_mismatch",
                    "bind_mount_root_offset",
                    "btrfs_member_devices_"
                    "unverified_named_disclosure",
                    "block_parent_unverified_"
                    "named_disclosure",
                    "same_parent_block_device_"
                    "partitions_or_slaves",
                    "statfs_magic_mountinfo_"
                    "fstype_mismatch_named",
                    "domain_attestation_missing_"
                    "or_same_named_not_proof",
                    "same_disk_serial_named_"
                    "disclosure",
                    "serial_partial_exposure_"
                    "named_disclosure",
                    "attestation_label_not_"
                    "serial_bound_named_not_proof",
                    "attestation_label_contains_"
                    "peer_serial_named_not_proof",
                    "serial_unavailable_both_"
                    "sides_named_disclosure"))
        def _adom69():
            if not _seq_ok69() or not _has(
                    "append_witness_domain",
                    "append_witness_domain_at_seq",
                    "append_witness"):
                return None
            _d = _raw("append_witness_domain")
            _at = _raw(
                "append_witness_domain_at_seq")
            if not _domain_ok(_d) or not _is(
                    _raw("append_witness"),
                    _APPEND_VALUES):
                return False
            _w = _raw("append_witness")
            if _d == "unconfigured_named_owed":
                return bool(_at is None and _w in (
                    "unconfigured_named_owed",
                    "unconfigured_after_seen_named"))
            if not _w.startswith("configured_"):
                return False
            if _d.startswith("earned_"):
                return bool(
                    type(_at) is int
                    and 0 <= _at <= _seq69)
            return _at is None
        def _rdom69():
            if not _seq_ok69() or not _has(
                    "append_receipt_domain",
                    "append_receipt"):
                return None
            _d = _raw("append_receipt_domain")
            _r = _raw("append_receipt")
            if not _domain_ok(_d, True) or not _is(
                    _r, _RECEIPT_VALUES):
                return False
            if _r == "unconfigured_named_owed":
                return _d == \
                    "unconfigured_named_owed"
            if _d in (
                    "unconfigured_after_seen_named",
                    "disclosure_junk_path_named"):
                return _r == "configured_blocked"
            return bool(
                _d != "unconfigured_named_owed"
                and _r.startswith("configured_"))
        def _rchain69():
            if not _seq_ok69() or not _has(
                    "append_receipt_chain",
                    "append_receipt_head_hash",
                    "append_receipt_writes",
                    "append_receipt_at_seq"):
                return None
            _c = _raw("append_receipt_chain")
            _h = _raw("append_receipt_head_hash")
            _w = _raw("append_receipt_writes")
            _at = _raw("append_receipt_at_seq")
            if type(_c) is not str:
                return False
            if _c == "unconfigured_named_owed":
                return bool(_w is None
                            and _at is None
                            and (_h is None
                                 or _sha64(_h)))
            if _c == "legacy_v1_migration_named":
                return bool(_w is None and (
                    _h is None or _sha64(_h))
                    and (_at is None or (
                        type(_at) is int
                        and 0 <= _at <= _seq69)))
            return bool(
                _sha64(_c)
                and (_h is None or _sha64(_h))
                and type(_w) is int
                and 1 <= _w <= 1000000000
                and type(_at) is int
                and 0 <= _at <= _seq69)
        def _ckpt69():
            if not _seq_ok69() or not _has(
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_log_entries",
                    "append_witness_checkpoint_"
                    "exact"):
                return None
            _n = _raw(
                "append_witness_checkpoint_entries")
            _log = _raw(
                "append_witness_log_entries")
            _ex = _raw(
                "append_witness_checkpoint_exact")
            if type(_n) is not int or _n < 0 \
                    or type(_ex) is not bool:
                return False
            if _log is None:
                return not _ex
            return bool(
                type(_log) is int and _log >= 0
                and _n <= _log
                and _ex == (_n > 0 and _n == _log))
        def _tail69():
            if not _seq_ok69() or not _has(
                    "append_witness_checkpoint_"
                    "entries",
                    "append_witness_checkpoint_"
                    "tail"):
                return None
            _n = _raw(
                "append_witness_checkpoint_entries")
            _t = _raw(
                "append_witness_checkpoint_tail")
            if type(_n) is not int or _n < 0:
                return False
            return bool(
                (_n == 0 and _t is None)
                or (_n > 0 and _sha64(_t)))
        def _scope69():
            if not _seq_ok69() or not _has(
                    "anchor_mode", "restore_scope"):
                return None
            _m = _raw("anchor_mode")
            _s = _raw("restore_scope")
            if _m is not None and type(_m) is not str:
                return False
            return bool(
                type(_s) is str
                and _s == _restore_scope(_m))
        def _names69():
            if not _seq_ok69() or not _has(
                    "seen_name_hashes", "seen_txids"):
                return None
            _nh = _raw("seen_name_hashes")
            _tx = _raw("seen_txids")
            if type(_nh) is not list \
                    or type(_tx) is not list \
                    or len(_nh) != len(_tx):
                return False
            _seen_list = False
            for _e in _nh:
                if _e is None:
                    if _seen_list:
                        return False
                elif type(_e) is list and all(
                        _sha64(_x) for _x in _e):
                    _seen_list = True
                else:
                    return False
            return all(_sha64(_x) for _x in _tx)
        def _place69():
            if not _seq_ok69() or not _has(
                    "ancestor_placement_at_seq",
                    "ancestor_placement_"
                    "weakened_at_seq"):
                return None
            _at = _raw("ancestor_placement_at_seq")
            _wk = _raw(
                "ancestor_placement_weakened_at_seq")
            for _v in (_at, _wk):
                if _v is not None and not (
                        type(_v) is int
                        and 0 <= _v <= _seq69):
                    return False
            return True
        for _tk69, _st69 in zip((
                "append_witness_domain_at_seq_"
                "conjunction_coherence_trust",
                "append_receipt_domain_receipt_"
                "conjunction_coherence_trust",
                "append_receipt_chain_head_writes_"
                "conjunction_coherence_trust",
                "append_checkpoint_exact_entries_"
                "conjunction_coherence_trust",
                "append_checkpoint_tail_entries_"
                "conjunction_coherence_trust",
                "restore_scope_anchor_mode_"
                "conjunction_coherence_trust",
                "seen_name_hash_none_prefix_"
                "conjunction_coherence_trust",
                "ancestor_placement_stamps_"
                "conjunction_coherence_trust"), (
                _adom69(), _rdom69(), _rchain69(),
                _ckpt69(), _tail69(), _scope69(),
                _names69(), _place69())):
            _coh69(_tk69, _st69)
    def _finalize70():
        def _coh70(_tk, _state):
            if _void31:
                info[_tk] = _void31_name
            elif _state is None:
                info[_tk] = (
                    _tk[:-6] + "_missing_or_junk_"
                    "named_not_authenticity")
            elif _state:
                info[_tk] = (
                    "coherent_named_" +
                    info["current_seq_trust"])
            else:
                info[_tk] = (
                    _tk[:-6] + "_incoherent_"
                    "named_not_authenticity")
        def _raw(_k):
            return status.get(_k) if type(
                status) is dict else None
        def _has(*_ks):
            return type(status) is dict and all(
                _k in status for _k in _ks)
        _seq70 = _raw("seq")
        def _seq_ok70():
            return _has("seq") \
                and type(_seq70) is int \
                and _seq70 >= 0
        def _sha64(_v):
            return type(_v) is str and len(_v) == 64 \
                and all(_c in "0123456789abcdef"
                        for _c in _v)
        def _nat(_v):
            return type(_v) is int and _v >= 0
        _CHAINS = (
            "legacy_base_unverified_named",
            "recomputed_current_epoch",
            "genesis_or_epoch_base")
        def _rep70():
            if not _seq_ok70() or not _has(
                    "repair_epoch", "repair_count",
                    "repair_capacity_remaining",
                    "repair_chain"):
                return None
            _e = _raw("repair_epoch")
            _n = _raw("repair_count")
            _cap = _raw(
                "repair_capacity_remaining")
            _ch = _raw("repair_chain")
            if not _nat(_e) or not _nat(_n) \
                    or not _nat(_cap) \
                    or type(_ch) is not str \
                    or _ch not in _CHAINS:
                return False
            if _cap > _REPAIR_CAP:
                return False
            if _cap == _REPAIR_CAP and not (
                    _n == 0 or _e > 0 or _ch ==
                    "legacy_base_unverified_named"):
                return False
            if _ch == "recomputed_current_epoch":
                return bool(
                    _n >= 1
                    and _cap < _REPAIR_CAP)
            if _ch == "genesis_or_epoch_base" \
                    and _e == 0:
                return _n == 0
            return True
        def _rec70():
            if not _seq_ok70() or not _has(
                    "bloom_repair_receipts",
                    "repair_epoch", "repair_count",
                    "repair_capacity_remaining",
                    "repair_chain"):
                return None
            _r = _raw("bloom_repair_receipts")
            _e = _raw("repair_epoch")
            _n = _raw("repair_count")
            _cap = _raw(
                "repair_capacity_remaining")
            _ch = _raw("repair_chain")
            if not _nat(_r) or not _nat(_e) \
                    or not _nat(_n) \
                    or not _nat(_cap) \
                    or type(_ch) is not str \
                    or _ch not in _CHAINS:
                return False
            if _r > 64 or _cap > _REPAIR_CAP:
                return False
            if _ch == \
                    "legacy_base_unverified_named":
                return True
            if _ch == "recomputed_current_epoch" \
                    and _cap >= _REPAIR_CAP:
                return False
            return bool(
                _r <= _n
                and _cap <= _REPAIR_CAP - _r)
        def _dig70():
            if not _seq_ok70() or not _has(
                    "repair_chain",
                    "repair_chain_digest",
                    "repair_keys_hash",
                    "repair_head"):
                return None
            _ch = _raw("repair_chain")
            _vals = (
                _raw("repair_chain_digest"),
                _raw("repair_keys_hash"),
                _raw("repair_head"))
            if type(_ch) is not str \
                    or _ch not in _CHAINS:
                return False
            if _seq70 == 0:
                return bool(
                    all(_v is None for _v in _vals)
                    or all(_sha64(_v)
                           for _v in _vals))
            return all(_sha64(_v) for _v in _vals)
        def _mig70():
            if not _seq_ok70() or not _has(
                    "witness_migration_at_seq",
                    "append_witness_migration_"
                    "at_seq"):
                return None
            for _k in (
                    "witness_migration_at_seq",
                    "append_witness_migration_"
                    "at_seq"):
                _v = _raw(_k)
                if _v is not None and not (
                        type(_v) is int
                        and 0 <= _v <= _seq70):
                    return False
            return True
        def _win70():
            if not _seq_ok70() or not _has(
                    "append_receipt_migration_"
                    "window", "append_receipt",
                    "append_receipt_writes_"
                    "anchored"):
                return None
            _w = _raw(
                "append_receipt_migration_window")
            _r = _raw("append_receipt")
            _a = _raw(
                "append_receipt_writes_anchored")
            if type(_w) is not str or _w not in (
                    "pre_anchor_migration_"
                    "receipt_rollback_named_"
                    "until_first_anchored_"
                    "publish_not_closed",
                    "anchored_or_unconfigured_"
                    "no_migration_window") \
                    or type(_r) is not str \
                    or _r not in _RECEIPT_VALUES \
                    or not _nat(_a):
                return False
            # Window keys off persisted anchored
            # writes; status anchored is
            # post-adoption, so pre_anchor may
            # carry anchored>0 (breaker genuine
            # lag adoption). Seq0 state may name
            # either window.
            if _w.startswith("pre_anchor_"):
                return bool(
                    _seq70 == 0 or _r !=
                    "unconfigured_named_owed")
            return bool(
                _r == "unconfigured_named_owed"
                or _a > 0)
        def _leg70():
            if not _seq_ok70() or not _has(
                    "legacy_loc",
                    "legacy_prefix_bound_entries",
                    "append_witness_log_entries"):
                return None
            _loc = _raw("legacy_loc")
            _b = _raw(
                "legacy_prefix_bound_entries")
            _log = _raw(
                "append_witness_log_entries")
            if type(_loc) is not str or _loc not in (
                    "loc_unproven_named_bound_"
                    "prefix_only",
                    "no_legacy_prefix") \
                    or not _nat(_b):
                return False
            if (_b > 0) != (_loc ==
                    "loc_unproven_named_bound_"
                    "prefix_only"):
                return False
            if _log is not None and not (
                    _nat(_log) and _b <= _log):
                return False
            return True
        def _bloom70():
            if not _seq_ok70() or not _has(
                    "pruned_bloom_fp_estimate",
                    "pruned_segments",
                    "bloom_repair_receipts"):
                return None
            _est = _raw(
                "pruned_bloom_fp_estimate")
            _segs = _raw("pruned_segments")
            _r = _raw("bloom_repair_receipts")
            if type(_segs) is not list \
                    or not _nat(_r) or _r > 64:
                return False
            def _bloom_only(_s):
                if type(_s) is not dict \
                        or type(_s.get(
                            "txid_bloom")) is not str:
                    return False
                if type(_s.get("entries")) is list \
                        and type(_s.get("count")) \
                        is int \
                        and len(_s["entries"]) \
                        >= _s["count"]:
                    return False
                try:
                    int(_s["txid_bloom"], 16)
                except ValueError:
                    return False
                return True
            if _est is None:
                return not any(
                    _bloom_only(_s) for _s in _segs)
            if type(_est) is not float \
                    or not (0.0 <= _est <= 1.0):
                return False
            return any(
                _bloom_only(_s) for _s in _segs)
        def _head70():
            if not _seq_ok70() or not _has(
                    "head", "seen_txids",
                    "seen_name_hashes"):
                return None
            _h = _raw("head")
            _tx = _raw("seen_txids")
            _nh = _raw("seen_name_hashes")
            if type(_tx) is not list \
                    or type(_nh) is not list \
                    or len(_tx) != len(_nh) \
                    or not all(_sha64(_x)
                               for _x in _tx):
                return False
            if _seq70 == 0:
                return bool(
                    (_h is None or _sha64(_h))
                    and not _tx)
            return bool(
                _sha64(_h) and len(_tx) <= _seq70)
        for _tk70, _st70 in zip((
                "repair_epoch_count_capacity_"
                "conjunction_coherence_trust",
                "repair_receipts_epoch_capacity_"
                "conjunction_coherence_trust",
                "repair_chain_digest_keys_head_"
                "conjunction_coherence_trust",
                "witness_append_migration_stamps_"
                "conjunction_coherence_trust",
                "receipt_migration_window_receipt_"
                "anchored_conjunction_"
                "coherence_trust",
                "legacy_loc_bound_entries_"
                "conjunction_coherence_trust",
                "bloom_estimate_segments_receipts_"
                "conjunction_coherence_trust",
                "head_seq_seen_conjunction_"
                "coherence_trust"), (
                _rep70(), _rec70(), _dig70(),
                _mig70(), _win70(), _leg70(),
                _bloom70(), _head70())):
            _coh70(_tk70, _st70)
    _finalize62()
    _finalize63()
    _finalize64()
    _finalize65()
    _finalize66()
    _finalize67()
    _finalize68()
    _finalize69()
    _finalize70()
    if _pref is not None:
        return alarms, _pref, info
    if type(keyed) is not bool or \
            type(authenticated) is not bool:
        return alarms, (
            "keyed/authenticated junk (exact bool "
            "only; truthy caller assertions never "
            "dress clean); refusing"), info
    if _allow_junk is not None:
        return alarms, _allow_junk, info
    if _serial_junk:
        # Junk knob refuses fail-closed always
        # (breaker witness21), info already
        # downgraded via _gate_junk.
        return alarms, (
            "GS_PUBLISH_JOURNAL_PLACEMENT_"
            "SERIAL_UNAVAILABLE_ATTESTED junk "
            "(0/1 only); refusing fail-closed"), info
    if _blocked_truthy:
        return alarms, (
            "anchor status blocked under seq check "
            f"({_blocked_str if _blocked_str else 'junk_blocked_named'}); "
            "refusing"), info
    _ext_env = _env_snap[
        "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_ANCHOR"]
    if require_external_anchor is not None and \
            type(require_external_anchor) is not bool:
        return alarms, (
            "require_external_anchor junk (exact "
            "bool/None only); refusing"), info
    if require_external_anchor is None and _ext_junk:
        return alarms, (
            "GS_PUBLISH_JOURNAL_REQUIRE_EXTERNAL_"
            "ANCHOR junk (0/1 only); refusing "
            "fail-closed"), info
    _require_ext = _ext_armed
    info["require_external_anchor"] = _require_ext
    _post_mig_ok = False
    if _raw_gate["restore_scope"] in (
            "witness_external_post_migration",
            "operator_configured_external_"
            "post_migration"):
        _peek = post.get("publish_seq") \
            if type(post) is dict else None
        _post_mig_ok = type(_peek) is int and \
            _raw_gate["witness_migration_at_seq"] \
            is not None and _peek > \
            _raw_gate["witness_migration_at_seq"]
    if _require_ext and _raw_gate["restore_scope"] not in (
            "operator_configured_external",
            "witness_external") and not _post_mig_ok:
        return alarms, (
            "anchor restore scope "
            f"{info['restore_scope']} under "
            "require_external_anchor (whole-directory "
            "+parent restore would read current; "
            "operator-configured external or clean "
            "witness anchor outside the restored "
            "tree owed; even clean scope bounds at "
            "dir+parent, ancestor restore "
            "unprotected); "
            "refusing"), info
    if require_ancestor_bound is not None and \
            type(require_ancestor_bound) is not bool:
        return alarms, (
            "require_ancestor_bound junk (exact "
            "bool/None only); refusing"), info
    if require_ancestor_bound is None and _anc_junk:
        return alarms, (
            "GS_PUBLISH_JOURNAL_REQUIRE_ANCESTOR_"
            "BOUND junk (0/1 only); refusing "
            "fail-closed"), info
    _require_anc = _anc_armed
    info["require_ancestor_bound"] = _require_anc
    if (_require_ext or _require_anc or _require
            or _max_lag is not None):
        if not _gen_earns:
            info["anchor_seq_status"] = (
                "not_evaluated_generation_"
                "require_refused")
            if type(status) is dict and type(
                    status.get("seq")) is int:
                info["current_seq"] = status["seq"]
            if type(status) is dict and type(
                    status.get("head")) is str:
                info["current_head"] = status["head"]
            return alarms, (
                "anchor status generation missing/"
                "stale/unkeyed under require_external/"
                "ancestor/armed stale policy "
                f"{_policy} (fabricated/edited "
                "status fields, alarms included, never "
                "earn external/ancestor/append/freshness "
                "require gates; unkeyed consistency is "
                "sha-recompute forgeable and earns only "
                "under explicit "
                "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_"
                "REQUIRE_GATES=1 opt-in, HMAC-keyed "
                "generation owed); refusing"), info
    if _require_ext or _require_anc:
        # Markers consumed under either require flag
        # however resolved (param or env); missing/
        # junk marker fields fail closed, and records
        # at/before a migration/rotation stamp never
        # earn retroactively under require flags.
        if _raw_gate["repair_chain"] is None or \
                info["pre7_pruned_tombstone_keys"] \
                is None:
            return alarms, (
                "anchor repair marker fields missing/"
                "junk under require_external/ancestor "
                "(fail-closed; current status owed); "
                "refusing"), info
        if _raw_gate["repair_chain"] == \
                "legacy_base_unverified_named" or \
                info["pre7_pruned_tombstone_keys"] == \
                "underivable_named":
            return alarms, (
                "anchor repair legacy-base/pre-/7 "
                "pruned keys unverified under "
                "require_external/ancestor (markers "
                "consumed, not just surfaced; epoch "
                "rotation archiving them owed); "
                "refusing"), info
        _mig_seq = _raw_gate["witness_migration_at_seq"]
        _peek_seq = post.get("publish_seq") \
            if type(post) is dict else None
        if _mig_seq is not None and (
                type(_peek_seq) is not int
                or _peek_seq <= _mig_seq):
            return alarms, (
                "anchor record at/before migration/"
                "rotation stamp "
                f"publish_seq={_peek_seq} stamp="
                f"{_mig_seq} under require_external/"
                "ancestor (rotation archives markers, "
                "never verifies pre-rotation history "
                "retroactively); refusing"), info
    if _require_anc:
        if _raw_gate["restore_ancestor_placement"] != \
                "earned_separate_mount_domain":
            return alarms, (
                "anchor ancestor placement "
                f"{_raw_gate['restore_ancestor_placement']} "
                "under require_ancestor_bound "
                "(disclosure-only bound: ancestor "
                "restore takes anchor/witness with "
                "it; root-separated or different-"
                "device clean anchor owed); "
                "refusing"), info
        _att = _raw_gate.get(
            "ancestor_placement_attestation")
        _serial_env = _env_snap[
            "GS_PUBLISH_JOURNAL_PLACEMENT_SERIAL_"
            "UNAVAILABLE_ATTESTED"]
        if _serial_env not in (None, "0", "1"):
            return alarms, (
                "GS_PUBLISH_JOURNAL_PLACEMENT_"
                "SERIAL_UNAVAILABLE_ATTESTED junk "
                "(0/1 only); refusing "
                "fail-closed"), info
        if _att == ("serial_unavailable_attested_"
                    "only_not_restore_domain_proof"):
            if _serial_env != "1":
                return alarms, (
                    "anchor ancestor placement "
                    "serial-unavailable attested-only "
                    "under require_ancestor_bound "
                    "(explicit operator opt-in owed; "
                    "attestation is not restore-"
                    "domain proof); refusing"), info
        elif _att != (
                "operator_attested_labels_not_"
                "restore_domain_proof"):
            return alarms, (
                "anchor ancestor placement earned "
                "without operator-attested domain "
                "labels under require_ancestor_bound "
                "(attestation is assertion, not "
                "restore-domain proof, and the gate "
                "consumes it explicitly); refusing"), info
        if not (keyed and authenticated) or \
                _raw_gate["state_auth"] != "hmac-sha256":
            return alarms, (
                "anchor ancestor placement earned "
                "but state unauthenticated under "
                "require_ancestor_bound (placement "
                "never dressed without HMAC state); "
                "refusing"), info
        _peek_seq = post.get("publish_seq") \
            if type(post) is dict else None
        if type(_peek_seq) is not int or \
                _raw_gate["ancestor_placement_at_seq"] \
                is None or _peek_seq <= \
                _raw_gate["ancestor_placement_at_seq"]:
            return alarms, (
                "anchor ancestor placement stamp "
                f"at_seq={_raw_gate['ancestor_placement_at_seq']} "
                f"publish_seq={_peek_seq} under "
                "require_ancestor_bound (placement "
                "never retroactive; post-stamp record "
                "owed); refusing"), info
        if _raw_gate["restore_scope"] not in (
                "operator_configured_external",
                "witness_external") and not _post_mig_ok:
            return alarms, (
                "anchor ancestor placement earned "
                "but restore scope "
                f"{info['restore_scope']} not clean "
                "under require_ancestor_bound; "
                "refusing"), info
    if _app_junk:
        return alarms, (
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "WITNESS junk (0/1 only); refusing "
            "fail-closed"), info
    _require_app = _app_armed
    if _dom_junk:
        return alarms, (
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "DOMAIN junk (0/1 only); refusing "
            "fail-closed"), info
    _require_dom = _dom_armed
    info["require_append_domain"] = _require_dom
    if _rec_junk:
        return alarms, (
            "GS_PUBLISH_JOURNAL_REQUIRE_APPEND_"
            "RECEIPT junk (0/1 only); refusing "
            "fail-closed"), info
    _require_rec = _rec_armed
    info["require_append_receipt"] = _require_rec
    # Domain/receipt gates imply every append
    # condition: never standalone/unauthenticated/
    # retroactive.
    _require_app = _require_app or _require_dom \
        or _require_rec
    info["require_append_witness"] = _require_app
    if _raw_gate["append_witness"] == "configured_blocked":
        return alarms, (
            "anchor append witness blocked (log "
            "ahead/forked vs state; coordinated "
            "snapshot replay); refusing"), info
    if _require_app:
        if _raw_gate["append_witness"] != \
                "configured_current_keyed":
            return alarms, (
                "anchor append witness "
                f"{_raw_gate['append_witness']} under "
                "require_append_witness (configured "
                "current keyed append-only log owed; "
                "unconfigured/behind/migration/"
                "unauthenticated never earns); "
                "refusing"), info
        _peek_seq = post.get("publish_seq") \
            if type(post) is dict else None
        _amig = _raw_gate[
            "append_witness_migration_at_seq"]
        if _amig is not None and (
                type(_peek_seq) is not int
                or _peek_seq <= _amig):
            return alarms, (
                "anchor record at/before append "
                "witness migration stamp "
                f"publish_seq={_peek_seq} stamp="
                f"{_amig} under require_append_"
                "witness (first wiring never "
                "verifies pre-wiring history "
                "retroactively); refusing"), info
        if not (keyed and authenticated) or \
                _raw_gate["state_auth"] != "hmac-sha256":
            return alarms, (
                "anchor append witness current but "
                "state unauthenticated under "
                "require_append_witness; refusing"), \
                info
    if _require_app and not _gen_earns:
        info["anchor_seq_status"] = (
            "not_evaluated_generation_"
            "require_refused")
        return alarms, (
            "anchor status generation missing/"
            "stale/unkeyed under require_append_"
            "witness (fabricated/edited status "
            "fields never earn; unkeyed consistency "
            "is sha-recompute forgeable and earns "
            "only under explicit "
            "GS_PUBLISH_JOURNAL_ALLOW_UNKEYED_"
            "REQUIRE_GATES=1 opt-in, HMAC-keyed "
            "generation owed); refusing"), info
    if _require_app and (
            not info.get(
                "append_witness_markers_present")
            or info.get(
                "pre7_pruned_tombstone_keys")
            not in ("none_or_searchable",
                    "underivable_named")
            or type(info.get(
                "append_witness_checkpoint_entries"))
            is not int
            or info[
                "append_witness_checkpoint_entries"]
            <= 0
            or info.get(
                "append_witness_checkpoint_exact")
            is not True
            or type(info.get(
                "append_witness_log_entries"))
            is not int
            or info["append_witness_log_entries"]
            != info[
                "append_witness_checkpoint_entries"]
            or type(info.get(
                "pre7_rotation_due")) is not bool
            or (info.get(
                "pre7_pruned_tombstone_keys")
                == "underivable_named")
            != info.get("pre7_rotation_due")):
        return alarms, (
            "anchor append witness markers "
            "missing/junk under require_append_"
            "witness (migration/checkpoint/domain/"
            "pre7 fields owed, checkpoint > 0; "
            "legacy/fabricated status never earns); "
            "refusing"), info
    if _require_dom:
        _peek_seq = post.get("publish_seq") \
            if type(post) is dict else None
        _dstamp = _raw_gate.get(
            "append_witness_domain_at_seq")
        if _raw_gate.get("append_witness_domain") != (
                "earned_separate_mount_domain_"
                "attested_not_restore_domain_proof") \
                or type(_dstamp) is not int \
                or type(_peek_seq) is not int \
                or _peek_seq <= _dstamp:
            return alarms, (
                "anchor append witness domain "
                f"{info.get('append_witness_domain')} "
                f"stamp={_dstamp} publish_seq="
                f"{_peek_seq} under require_append_"
                "domain (exact earned separate mount "
                "domain attested owed, post-stamp "
                "record only; same-device/disclosure/"
                "retroactive never earns independent-"
                "domain; attestation is not restore-"
                "domain proof); refusing"), info
    if _require_rec:
        _peek_seq = post.get("publish_seq") \
            if type(post) is dict else None
        _rstamp = _raw_gate.get("append_receipt_at_seq")
        if (_raw_gate.get("append_receipt")
                != "configured_current_keyed"
                or _raw_gate.get("append_receipt_domain")
                == "disclosure_same_domain_as_log_"
                "named_not_proof"
                or type(_rstamp) is not int
                or type(_peek_seq) is not int
                or _peek_seq <= _rstamp
                or type(info.get(
                    "append_receipt_writes"))
                is not int
                or info["append_receipt_writes"] < 1
                or not _SHA_RE.fullmatch(str(
                    info.get("append_receipt_chain")))
                or type(info.get(
                    "append_receipt_writes_"
                    "anchored")) is not int
                or info[
                    "append_receipt_writes_"
                    "anchored"] < 1
                or info["append_receipt_writes"] != \
                info["append_receipt_writes_"
                     "anchored"]
                or info.get(
                    "append_receipt_anchored_lag")
                != 0
                or not (_domain_ok(info.get(
                        "append_receipt_domain"))
                    and info.get(
                        "append_receipt_domain")
                    not in ("unconfigured_named_owed",
                            "unconfigured_after_seen_"
                            "named",
                            "disclosure_junk_path_"
                            "named",
                            "disclosure_junk_path_"
                            "named_not_proof"))
                or info.get(
                    "append_receipt_head_hash")
                != info.get("append_receipt_chain")
                or _raw_gate.get(
                    "receipt_rollback_window")
                is None
                or info.get(
                    "append_receipt_migration_"
                    "window") != (
                    "anchored_or_unconfigured_"
                    "no_migration_window")
                or (type(info.get(
                        "legacy_prefix_bound_entries"))
                    is int
                    and info[
                        "legacy_prefix_bound_entries"]
                    > 0
                    and info.get("legacy_loc")
                    != "loc_unproven_named_bound_"
                    "prefix_only")):
            return alarms, (
                "anchor append receipt "
                f"{_raw_gate.get('append_receipt')} "
                f"stamp={_rstamp} publish_seq="
                f"{_peek_seq} under require_append_"
                "receipt (current keyed second-"
                "location receipt owed, post-stamp "
                "record only; unconfigured/behind/"
                "migration/retroactive never earns "
                "coordinated-restore resistance; "
                "attestation is not restore-domain "
                "proof); refusing"), info
    if _require_app and info.get(
            "pre7_pruned_tombstone_keys") == \
            "underivable_named":
        return alarms, (
            "anchor pre-/7 pruned tombstone keys "
            "underivable under require_append_"
            "witness (rotation archives legacy "
            "markers before earning; never "
            "retroactive); refusing"), info
    _armed = bool(_require) or _max_lag is not None
    if authenticated and not keyed:
        return alarms, (
            "anchor authenticated without keyed "
            "(inconsistent flags); refusing"), info
    info["restore_scope_bound_alarm"] = (
        "ancestor_restore_unprotected_bound"
        if "ancestor_restore_unprotected" in
        info["restore_scope_bound"] else None)
    if type(info["pruned_bloom_fp_estimate"]) \
            is not float or not (
                0.0 <= info[
                    "pruned_bloom_fp_estimate"] <= 1.0):
        info["pruned_bloom_fp_estimate"] = None
    _weak_scope = type(_raw_gate["restore_scope"]) \
        is not str or _raw_gate[
            "restore_scope"].startswith(
        ("default_sibling_", "configured_sibling_",
         "in_dir_only_", "witness_unconfigured_",
         "external_unavailable_")) or \
        _raw_gate["restore_scope"].endswith(
            "_weak_unprotected")
    _disarm = require_external_anchor is False or \
        _ext_env == "0"
    if _armed and _weak_scope and not _disarm:
        alarms.append(
            "restore_scope_weak_under_armed")
        return alarms, (
            "anchor restore scope "
            f"{info['restore_scope']} under armed "
            f"stale policy {_policy} (parent/home "
            "restore reads current; clean witness or "
            "operator-configured external anchor "
            "owed, or explicit "
            "require_external_anchor=False named "
            "disarm); refusing"), info
    # Witness31 breaker: disarm evaluated only
    # here; early returns read None/missing
    # named, never False config truth. True is
    # config + weak-scope status, composite.
    info["restore_scope_disarmed_explicit"] = bool(
        _armed and _weak_scope and _disarm)
    info["restore_scope_disarmed_explicit_trust"] = (
        _void31_name if _void31 else
        "operator_config_disarm_named_"
        + info["current_seq_trust"]
        if info["restore_scope_disarmed_explicit"]
        else "operator_config_named_not_status_"
        "authenticity")
    _finalize33()
    _finalize34()
    if _armed and _weak_scope and _disarm:
        alarms.append("restore_scope_disarmed_explicit")
    if _armed and _raw_gate["restore_scope"] == \
            "witness_unconfigured_unprotected":
        return alarms, (
            "anchor witness unconfigured after seen "
            f"under armed stale policy {_policy} "
            "(unsetting witness env does not launder "
            "rollback); refusing"), info
    if type(status) is not dict:
        return alarms, "anchor status junk; refusing", info
    cur_seq, cur_junk = _seq_field(status, "seq")
    cur_head, head_junk = _head_field(status, "head")
    if cur_junk or head_junk:
        return alarms, "anchor status seq/head junk", info
    info["current_seq"] = cur_seq
    info["current_head"] = cur_head
    pre_seq, junk = _seq_field(pre, "anchor_seq")
    pre_head, hjunk = _head_field(pre, "anchor_head")
    if junk or hjunk:
        return alarms, "anchor pre seq/head junk", info
    if pre is not None and pre_seq is not None and \
            pre_seq > 0 and not pre_head:
        return alarms, (
            "anchor pre head null at seq > 0; "
            "refusing"), info
    if pre_seq is not None and cur_seq is not None:
        if pre_seq > cur_seq:
            return alarms, (
                f"anchor pre seq {pre_seq} ahead of "
                f"state seq {cur_seq} (state rollback "
                "or replayed record); refusing"), info
        if pre_seq == cur_seq and pre_head and \
                cur_head and pre_head != cur_head:
            return alarms, (
                "anchor pre head mismatch at seq "
                f"{cur_seq} (fork/replay); refusing"), info
    if post is None:
        if pre_seq is not None:
            alarms.append("anchor_post_missing")
            info["anchor_seq_status"] = \
                "pre_only" + suffix
            if _armed:
                return alarms, (
                    "anchor record pre-only (no "
                    "postbind) under armed stale "
                    f"policy {_policy} (lag "
                    "unmeasurable); refusing -- "
                    "republish"), info
        else:
            alarms.append("anchor_seq_missing")
            if keyed:
                return alarms, (
                    "anchor record seq missing while "
                    "a key is available (legacy "
                    "downgrade); refusing -- "
                    "republish"), info
            if _armed:
                return alarms, (
                    "anchor record seq missing "
                    "(legacy) under armed stale "
                    f"policy {_policy} (lag "
                    "unmeasurable); refusing -- "
                    "republish"), info
        return alarms, None, info
    pub_seq, junk = _seq_field(post, "publish_seq")
    pub_head, hjunk = _head_field(post, "publish_head")
    rec_seq, rjunk = _seq_field(post, "recover_seq")
    rec_head, rhjunk = _head_field(post, "recover_head")
    if junk or hjunk or rjunk or rhjunk:
        return alarms, "anchor post seq/head junk", info
    if (pre_seq is None) != (pub_seq is None):
        return alarms, (
            "anchor seq fields mixed generations "
            "(pre/post one legacy, one seq); "
            "refusing -- republish"), info
    if pub_seq is None:
        alarms.append("anchor_seq_missing")
        if keyed:
            return alarms, (
                "anchor record seq missing while a "
                "key is available (legacy downgrade); "
                "refusing -- republish"), info
        if _armed:
            return alarms, (
                "anchor record seq missing (legacy) "
                "under armed stale policy "
                f"{_policy} (lag unmeasurable); "
                "refusing -- republish"), info
        return alarms, None, info
    if pub_seq == 0 or not pub_head:
        return alarms, (
            "anchor publish seq/head junk (seq 0 or "
            "null head); refusing"), info
    if rec_seq is not None and rec_seq > 0 and \
            not rec_head:
        return alarms, (
            "anchor recover head null at seq > 0; "
            "refusing"), info
    info["record_publish_seq"] = pub_seq
    if pre_seq is not None and pub_seq <= pre_seq:
        return alarms, (
            f"anchor publish seq {pub_seq} does not "
            f"advance past pre seq {pre_seq} "
            "(incoherent/replayed record); "
            "refusing"), info
    if rec_seq is not None and pre_seq is not None \
            and rec_seq > pre_seq:
        return alarms, (
            "anchor recover seq ahead of pre seq "
            "(incoherent record); refusing"), info
    if rec_seq is not None and rec_seq >= pub_seq:
        return alarms, (
            "anchor recover seq not before publish "
            "seq (incoherent record); refusing"), info
    if cur_seq is None:
        alarms.append("anchor_current_seq_unknown")
        info["anchor_seq_status"] = "unknown_current"
        if _armed:
            return alarms, (
                "anchor current seq unknown under "
                f"armed stale policy {_policy}; "
                "refusing"), info
        return alarms, None, info
    info["seq_lag"] = cur_seq - (pub_seq + 1)
    if cur_seq < pub_seq:
        return alarms, (
            f"anchor publish seq {pub_seq} ahead of "
            f"state seq {cur_seq} (state rollback "
            "or replayed record); refusing"), info
    if cur_seq == pub_seq:
        if pub_head and cur_head and \
                pub_head != cur_head:
            return alarms, (
                "anchor publish head mismatch at seq "
                f"{cur_seq} (fork/replay); "
                "refusing"), info
        return alarms, (
            "anchor post present but postbind "
            f"publish absent from state (seq "
            f"{cur_seq} == publish seq; sidecar "
            "replayed or state rolled back); "
            "refusing -- republish"), info
    # Head ancestry: chain publish_head -> current
    # head over the seen ledger digests for the delta.
    seen = status.get("seen_txids")
    delta = cur_seq - pub_seq
    if type(seen) is list and all(
            type(x) is str and _SHA_RE.fullmatch(x)
            for x in seen) and len(seen) >= delta \
            and cur_head:
        head = pub_head
        for i, digest in enumerate(seen[-delta:]):
            head = head_chain_next(
                head, digest, pub_seq + i + 1)
        if head != cur_head:
            info["anchor_head_ancestry"] = \
                "unverified"
            info["anchor_head_ancestry_trust"] = (
                _void31_name if _void31 else _dim31)
            _finalize33()
            _finalize34()
            return alarms, (
                "anchor head ancestry mismatch "
                f"(publish seq {pub_seq} does not "
                f"chain to state seq {cur_seq} head; "
                "forked state or replay); "
                "refusing"), info
        info["anchor_head_ancestry"] = (
            "verified" if _info_earns else
            "verified_against_status_not_"
            "keyed_generation_named")
    elif _checkpoint_ancestry(status, pub_seq,
                              pub_head, cur_seq,
                              cur_head,
                              authenticated):
        info["anchor_head_ancestry"] = (
            "verified_checkpoint_segment"
            if _info_earns else
            "verified_checkpoint_segment_against_"
            "status_not_keyed_generation_named")
    else:
        alarms.append(
            "anchor_head_ancestry_unverified")
        info["anchor_head_ancestry"] = "unverified"
    # Witness31: ancestry value final here;
    # trust carries record+status dimension,
    # void survives late landing.
    info["anchor_head_ancestry_trust"] = (
        _void31_name if _void31 else _dim31)
    _finalize33()
    _finalize34()
    info["seq_lag"] = cur_seq - (pub_seq + 1)
    # Stream-scoped lag: intervening publishes that
    # touched none of this record's names do not stale
    # it (shared directory); overlapping republishes
    # do. Postbind (seq pub+1, sidecar-only) excluded,
    # matching directory lag. Legacy record/ledger
    # without name hashes: directory-global basis,
    # named, never dressed stream-current.
    _rec_names = post.get("publish_name_hashes") \
        if type(post) is dict else None
    if _rec_names is not None and not \
            _valid_name_hashes(_rec_names):
        return alarms, (
            "anchor publish_name_hashes junk; "
            "refusing"), info
    _seen_names = status.get("seen_name_hashes")
    if _rec_names is not None and \
            type(_seen_names) is list and \
            len(_seen_names) > delta:
        _at_pub = _seen_names[-(delta + 1)]
        if _valid_name_hashes(_at_pub) and \
                _at_pub != _rec_names:
            return alarms, (
                "anchor publish_name_hashes do not "
                "match seen ledger entry at publish "
                "seq (forged stream identity); "
                "refusing"), info
    _stream_lag = None
    if _rec_names is not None and \
            type(_seen_names) is list and \
            len(_seen_names) >= delta:
        _intervening = _seen_names[-delta:]
        if all(_valid_name_hashes(x)
               for x in _intervening):
            _rec_set = set(_rec_names)
            # Exclude postbind only on exact singleton
            # match with the sealed postbind name hash
            # (sidecar/trace-only); any other overlap
            # at pub+1 counts, never laundered.
            _pb = post.get(
                "publish_postbind_name_hash")
            if _pb is not None and not (
                    type(_pb) is str
                    and _SHA_RE.fullmatch(_pb)
                    and _pb in _rec_set):
                return alarms, (
                    "anchor publish_postbind_name_"
                    "hash junk; refusing"), info
            if _intervening and _pb is not None and \
                    _intervening[0] == [_pb]:
                _intervening = _intervening[1:]
            _stream_lag = sum(
                1 for x in _intervening
                if _rec_set & set(x))
    if _stream_lag is None and _rec_names is not None \
            and type(_seen_names) is list:
        _segs = status.get("pruned_segments")
        if type(_segs) is list and _segs and all(
                type(x) is dict for x in _segs):
            _rec_set = set(_rec_names)
            _kept_first = cur_seq - len(_seen_names) + 1
            _overlap = 0
            _unknown = False
            _prev = 0
            for _seg in _segs:
                _upto = _seg.get("upto_seq")
                if type(_upto) is not int:
                    _unknown = True
                    break
                if _upto >= pub_seq + 1 and \
                        _prev < cur_seq:
                    _entries = _seg.get("entries")
                    if type(_entries) is list and \
                            len(_entries) == \
                            _upto - _prev and all(
                            type(e) is dict
                            for e in _entries):
                        # Per-entry names: exact count,
                        # no union false-stale, count
                        # decidable under max_seq_lag.
                        _pb_seg = post.get(
                            "publish_postbind_"
                            "name_hash") if type(
                            post) is dict else None
                        for _j, _e in enumerate(
                                _entries):
                            _seq_e = _prev + _j + 1
                            if _seq_e <= pub_seq:
                                continue
                            if _seq_e == pub_seq + 1 \
                                    and _e.get(
                                    "name_hashes") == \
                                    [_pb_seg]:
                                continue  # postbind
                            _en = _e.get(
                                "name_hashes")
                            if not _valid_name_hashes(
                                    _en):
                                _unknown = True
                                break
                            if _rec_set & set(_en):
                                _overlap += 1
                        if _unknown:
                            break
                    elif _prev <= pub_seq:
                        # Union straddles publish: own/
                        # pre-publish names contaminate;
                        # undecidable, not a stale count.
                        info["pruned_segment_union_"
                             "undecidable"] = True
                        _unknown = True
                        break
                    else:
                        _names = _seg.get(
                            "name_hashes")
                        if not _valid_name_hashes(
                                _names):
                            _unknown = True
                            break
                        if _rec_set & set(_names):
                            _overlap += 1
                            info["pruned_segment_"
                                 "union_overlap"] = True
                _prev = _upto
            if not _unknown:
                _pb2 = post.get(
                    "publish_postbind_name_hash")
                for _i, _x in enumerate(_seen_names):
                    _seq_i = _kept_first + _i
                    if _seq_i <= pub_seq + 1:
                        if _seq_i == pub_seq + 1 and \
                                _x == [_pb2]:
                            continue
                        if _seq_i <= pub_seq:
                            continue
                    if _valid_name_hashes(_x) and \
                            _rec_set & set(_x):
                        _overlap += 1
                    elif not _valid_name_hashes(_x):
                        _unknown = True
                        break
            if not _unknown:
                _stream_lag = _overlap
                # Witness32: evaluated union fields
                # resolve False, never absent.
                if info.get("pruned_segment_union_"
                            "undecidable") is None:
                    info["pruned_segment_union_"
                         "undecidable"] = False
                if info.get("pruned_segment_union_"
                            "overlap") is None:
                    info["pruned_segment_union_"
                         "overlap"] = False
                info["pruned_segment_overlap"] = \
                    _overlap > 0
                info["pruned_segment_overlap_"
                     "trust"] = (
                    _void31_name if _void31
                    else _dim31)
    if _stream_lag is not None:
        info["stream_seq_lag"] = _stream_lag
        info["lag_basis"] = "stream_names" if \
            info.get("pruned_segment_overlap") \
            is None else \
            "stream_names_pruned_segment"
        _eff_lag = _stream_lag
        if info.get("pruned_segment_overlap") \
                is None and not info.get(
                    "pruned_segment_union_overlap"):
            info["pruned_segment_overlap_trust"] = (
                _void31_name if _void31 else
                "pruned_segment_overlap_not_"
                "applicable_named_not_authenticity")
    else:
        info["lag_basis"] = \
            "directory_global_legacy_names"
        _eff_lag = info["seq_lag"]
    if not _info_earns:
        # Witness22: stream-scoped lag basis and
        # pruned no-overlap are assuring status-
        # asserted claims; name/unknown them.
        # _eff_lag already computed raw, gates
        # unchanged.
        if isinstance(info.get("lag_basis"), str) \
                and info["lag_basis"].startswith(
                    "stream_names"):
            info["lag_basis"] += (
                "_unauthenticated_named")
        if info.get("pruned_segment_overlap") \
                is False:
            info["pruned_segment_overlap"] = None
            info["pruned_segment_overlap_trust"] = (
                _void31_name if _void31 else
                "pruned_segment_overlap_missing_"
                "or_junk_named_not_authenticity")
    # Witness32: late union/lag values final
    # here; coherence trusts update where they
    # land, void survives.
    _finalize32(
        _pruned_evaluated=bool(
            info.get("pruned_segment_overlap")
            is not None
            or info.get("pruned_segment_union_"
                        "overlap") is True
            or (type(info.get("lag_basis")) is str
                and "pruned_segment" in
                info["lag_basis"])),
        _seen_evaluated=bool(
            info.get("stream_seq_lag") is not None
            and info.get("pruned_segment_overlap")
            is None
            and info.get("pruned_segment_union_"
                         "overlap") is not True
            and not (type(info.get("lag_basis"))
                     is str and "pruned_segment"
                     in info["lag_basis"])))
    _finalize33()
    _finalize34()
    if _armed and info.get(
            "pruned_segment_union_undecidable"):
        alarms.append(
            "pruned_segment_union_undecidable")
        return alarms, (
            "anchor pruned segment union undecidable "
            f"under armed stale policy {_policy} "
            "(legacy union straddles publish seq; "
            "exact per-entry names owed); refusing "
            "-- republish"), info
    if _armed and info.get(
            "anchor_head_ancestry") == "unverified":
        info["anchor_seq_status"] = (
            "current" if _eff_lag == 0
            else "stale_seq") + suffix
        return alarms, (
            "anchor head ancestry unverified under "
            f"armed stale policy {_policy} (seen "
            "ledger cannot chain publish head to "
            "current head; pruned/forked ledger); "
            "refusing -- republish"), info
    if _eff_lag == 0:
        info["anchor_seq_status"] = "current" + suffix
        if _armed and not authenticated and \
                info["seq_lag"] != 0:
            # Directory lag alone does not earn
            # current; stream scoping is load-bearing
            # and unkeyed name hashes are forgeable.
            return alarms, (
                "anchor stream identity "
                "unauthenticated under armed stale "
                f"policy {_policy} (unkeyed seq/name "
                "hashes are forgeable; earning "
                "current requires a key); refusing "
                "-- republish keyed or disarm "
                "explicitly for a historical read"), info
        return alarms, None, info
    alarms.append("anchor_record_stale_seq")
    info["anchor_seq_status"] = "stale_seq" + suffix
    if info.get("pruned_segment_union_overlap") and \
            not _require and _max_lag is not None \
            and _eff_lag <= _max_lag:
        return alarms, (
            "anchor pruned segment overlap count "
            "undecidable under max_seq_lag policy "
            "(union loses count/order); refusing "
            "-- republish or require_current"), info
    if _armed and not authenticated and not _require \
            and _max_lag is not None \
            and _eff_lag <= _max_lag \
            and info["seq_lag"] > _max_lag:
        return alarms, (
            "anchor stream identity unauthenticated "
            f"under armed stale policy {_policy} "
            "(unkeyed seq/name hashes are forgeable; "
            "earning within-lag requires a key); "
            "refusing -- republish keyed or disarm "
            "explicitly for a historical read"), info
    if _require or (_max_lag is not None
                    and _eff_lag > _max_lag):
        return alarms, (
            f"anchor record stale seq (publish seq "
            f"{pub_seq}, current seq {cur_seq}, "
            f"seq_lag {info['seq_lag']}, "
            f"stream_seq_lag {info['stream_seq_lag']}, "
            f"lag_basis {info['lag_basis']}; "
            "superseded-or-replayed) under "
            f"{_policy} policy; refusing -- "
            "republish the same stream or pass "
            "require_current=False explicitly for "
            "a historical read"), info
    return alarms, None, info


class _ReaderLock:
    """Held reader lock: truthy, carries mode/alarms
    so validators surface dir-only honesty in returns.
    _dir_fd pins the locked directory inode: reader_
    read opens names relative to it, so a rename+
    replace of the path cannot swap bytes mid-read."""
    def __init__(self, directory, fds, mode,
                 alarms, dir_ino, legacy_ino):
        self.directory = directory
        self._fds = fds
        self.mode = mode
        self.alarms = alarms
        self._dir_ino = dir_ino
        self._dir_dev = None
        self._dir_fd = fds[0] if fds else None
        self._legacy_ino = legacy_ino
        self._legacy_dev = None
        self._parent_fd = None
        self._dir_name = None
        self._dir_identity = None
    def __bool__(self):
        return True


def _stat_at(fd, name):
    return os.stat(name, dir_fd=fd,
                   follow_symlinks=False)


def reader_lock_recheck(held):
    """Refusal string if the directory name was
    renamed/replaced, a legacy lock appeared/replaced/
    vanished in the pinned directory inode, or the
    parent-relative name no longer names the locked
    inode, else None. Checks run against the pinned
    dir_fd AND the path: bytes read via reader_read
    came from the locked inode even under rename, so
    a replaced name refuses instead of laundering a
    different directory's artifact. Rename away and
    back to the same inode is the same directory --
    indistinguishable and honestly not refused."""
    if not held or type(held) is bool:
        return None
    try:
        info = os.stat(str(held.directory),
                       follow_symlinks=False)
    except OSError as exc:
        return (f"reader lock directory vanished "
                f"during read: {exc}")
    if not _stat.S_ISDIR(info.st_mode) or \
            info.st_ino != held._dir_ino or (
            getattr(held, "_dir_dev", None) is not None
            and info.st_dev != held._dir_dev):
        return ("reader lock directory renamed/replaced "
                "during read; refusing")
    if getattr(held, "_parent_fd", None) is not None \
            and held._dir_name:
        try:
            pinfo = _stat_at(held._parent_fd,
                             held._dir_name)
        except OSError:
            return ("reader lock directory name "
                    "vanished from parent during "
                    "read; refusing")
        if pinfo.st_ino != held._dir_ino or (
                held._dir_dev is not None
                and pinfo.st_dev != held._dir_dev):
            return ("reader lock directory renamed/"
                    "replaced during read (parent "
                    "check); refusing")
    dir_fd = getattr(held, "_dir_fd", None)
    if held._legacy_ino is None:
        appeared = False
        if dir_fd is not None:
            try:
                _stat_at(dir_fd, LOCK_NAME)
                appeared = True
            except OSError as _exc:
                if _exc.errno != errno.ENOENT:
                    return ("legacy publish lock "
                            "check failed during "
                            f"dir-only read: {_exc}; "
                            "refusing")
                appeared = False
        if appeared or os.path.lexists(
                Path(held.directory) / LOCK_NAME):
            return ("legacy publish lock appeared "
                    "during dir-only read "
                    "(legacy publisher race); "
                    "refusing")
    else:
        for label, getter in (
                ("pinned", lambda: _stat_at(
                    dir_fd, LOCK_NAME)
                 if dir_fd is not None else None),
                ("path", lambda: os.stat(
                    str(Path(held.directory)
                        / LOCK_NAME),
                    follow_symlinks=False))):
            try:
                linfo = getter()
            except OSError:
                return ("legacy publish lock vanished "
                        f"during read ({label}); "
                        "refusing")
            if linfo is None:
                continue
            if not _stat.S_ISREG(linfo.st_mode) or \
                    linfo.st_nlink != 1 or \
                    linfo.st_ino != held._legacy_ino or (
                    getattr(held, "_legacy_dev", None)
                    is not None
                    and linfo.st_dev
                    != held._legacy_dev):
                return ("legacy publish lock replaced "
                        f"during read ({label}); "
                        "refusing")
    _dir_id = getattr(held, "_dir_identity", None)
    if _dir_id is not None and dir_fd is not None:
        try:
            _now = os.fstat(dir_fd)
        except OSError as exc:
            return (f"reader lock directory identity "
                    f"unreadable during read: {exc}")
        if (_now.st_dev, _now.st_ino,
                _now.st_mtime_ns,
                _now.st_nlink, _now.st_size) != _dir_id:
            return ("reader lock directory identity "
                    "drift during read (create/unlink/"
                    "rename inside pinned directory); "
                    "refusing")
    return None


def _statx_btime_ns(dir_fd, name):
    """Birth time via statx(2) or None when the fs/libc
    does not provide it (named weaker identity, never
    fabricated). Same-inode rewrite preserves btime;
    rename/recreate restore changes it even when every
    settable timestamp is restored."""
    try:
        import ctypes
        class _Ts(ctypes.Structure):
            _fields_ = [("sec", ctypes.c_int64),
                        ("nsec", ctypes.c_uint32),
                        ("res", ctypes.c_int32)]
        class _Statx(ctypes.Structure):
            _fields_ = [
                ("mask", ctypes.c_uint32),
                ("blksize", ctypes.c_uint32),
                ("attributes", ctypes.c_uint64),
                ("nlink", ctypes.c_uint32),
                ("uid", ctypes.c_uint32),
                ("gid", ctypes.c_uint32),
                ("mode", ctypes.c_uint16),
                ("spare0", ctypes.c_uint16),
                ("ino", ctypes.c_uint64),
                ("size", ctypes.c_uint64),
                ("blocks", ctypes.c_uint64),
                ("attr_mask", ctypes.c_uint64),
                ("atime", _Ts), ("btime", _Ts),
                ("ctime", _Ts), ("mtime", _Ts),
                ("rdev_major", ctypes.c_uint32),
                ("rdev_minor", ctypes.c_uint32),
                ("dev_major", ctypes.c_uint32),
                ("dev_minor", ctypes.c_uint32),
                ("mnt_id", ctypes.c_uint64),
                ("dio_mem", ctypes.c_uint32),
                ("dio_off", ctypes.c_uint32),
                ("spare", ctypes.c_uint64 * 12)]
        libc = ctypes.CDLL(None, use_errno=True)
        buf = _Statx()
        # AT_SYMLINK_NOFOLLOW=0x100, STATX_BTIME=0x800
        rc = libc.statx(dir_fd, name.encode(), 0x100,
                        0x1FFF, ctypes.byref(buf))
        if rc != 0:
            return None
        _btime = (buf.btime.sec * 10**9
                  + buf.btime.nsec) if \
            buf.mask & 0x800 else None
        if _btime == 0:
            _btime = None  # zeroed btime = unavailable
        return (_btime, buf.mnt_id, buf.attributes)
    except Exception:  # noqa: BLE001 - weaker named
        return None


def _statx_fd_identity(fd):
    """One statx(2) on the open fd (AT_EMPTY_PATH):
    every identity field from a single kernel call,
    no stat+statx splice where a swap between the
    two calls mixes two files' fields. None when
    statx unavailable (caller falls back named)."""
    try:
        import ctypes
        class _Ts(ctypes.Structure):
            _fields_ = [("sec", ctypes.c_int64),
                        ("nsec", ctypes.c_uint32),
                        ("res", ctypes.c_int32)]
        class _Statx(ctypes.Structure):
            _fields_ = [
                ("mask", ctypes.c_uint32),
                ("blksize", ctypes.c_uint32),
                ("attributes", ctypes.c_uint64),
                ("nlink", ctypes.c_uint32),
                ("uid", ctypes.c_uint32),
                ("gid", ctypes.c_uint32),
                ("mode", ctypes.c_uint16),
                ("spare0", ctypes.c_uint16),
                ("ino", ctypes.c_uint64),
                ("size", ctypes.c_uint64),
                ("blocks", ctypes.c_uint64),
                ("attr_mask", ctypes.c_uint64),
                ("atime", _Ts), ("btime", _Ts),
                ("ctime", _Ts), ("mtime", _Ts),
                ("rdev_major", ctypes.c_uint32),
                ("rdev_minor", ctypes.c_uint32),
                ("dev_major", ctypes.c_uint32),
                ("dev_minor", ctypes.c_uint32),
                ("mnt_id", ctypes.c_uint64),
                ("dio_mem", ctypes.c_uint32),
                ("dio_off", ctypes.c_uint32),
                ("spare", ctypes.c_uint64 * 12)]
        libc = ctypes.CDLL(None, use_errno=True)
        buf = _Statx()
        # AT_EMPTY_PATH=0x1000, mask all basic+btime
        rc = libc.statx(fd, b"", 0x1000, 0x1FFF,
                        ctypes.byref(buf))
        if rc != 0 or buf.mask & 0x7FF != 0x7FF:
            # mnt_id bit 0x1000 requested; absent bit
            # leaves mnt_id 0 in tuple (named weaker
            # by zero, never fabricated).
            # Partial mask: zero fields could collide
            # across swaps; named fallback instead.
            return None
        def _ns(ts, bit):
            if not buf.mask & bit:
                return None
            v = ts.sec * 10**9 + ts.nsec
            return v or None
        return ("statx-fd", buf.dev_major,
                buf.dev_minor, buf.ino, buf.size,
                _ns(buf.mtime, 0x40),
                _ns(buf.ctime, 0x80), buf.mode,
                buf.uid, buf.gid, buf.nlink,
                buf.blocks, buf.rdev_major,
                buf.rdev_minor,
                _ns(buf.btime, 0x800), buf.mnt_id,
                buf.attributes)
    except Exception:  # noqa: BLE001 - fallback named
        return None


def _identity_at(dir_fd, name):
    """Identity via open fd + single statx; fallback
    stat+statx splice named by tuple form. Raises
    OSError/PublishRefused like reader_read."""
    try:
        fd = os.open(name, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0),
                     dir_fd=dir_fd)
    except OSError as exc:
        # Sentinel never equals a pinned identity:
        # verify/final refuse by drift, not crash.
        return ("identity-unreadable", str(exc))
    try:
        ident = _statx_fd_identity(fd)
        if ident is not None:
            return ident
        return ("stat-splice-fallback",) + \
            _identity_of(os.fstat(fd), dir_fd, name)
    finally:
        os.close(fd)


def _identity_of(info, dir_fd, name):
    return (info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink,
            getattr(info, "st_blocks", None),
            getattr(info, "st_rdev", None),
            _statx_btime_ns(dir_fd, name))


def reader_read(held, name):
    """Read one plain file name from the pinned locked
    directory inode (dir_fd-relative, O_NOFOLLOW,
    regular, nlink 1, identity re-stat after read).
    Raises PublishRefused on junk/aliased/swapped
    names; OSError propagates for missing/unreadable.
    This is the ABA narrowing: path rename+replace
    cannot substitute another directory's bytes."""
    if not held or type(held) is bool or \
            getattr(held, "_dir_fd", None) is None:
        raise PublishRefused(
            "reader_read without a held reader lock; "
            "refusing unlocked read")
    if type(name) is not str or not name or \
            "/" in name or "\\" in name or \
            name in (".", "..") or "\x00" in name:
        raise PublishRefused(
            f"reader_read name junk: {name!r}")
    pre = _stat_at(held._dir_fd, name)
    if not _stat.S_ISREG(pre.st_mode) or \
            pre.st_nlink != 1:
        raise PublishRefused(
            f"reader_read aliased file: {name}")
    if pre.st_size > 64 * 1024 * 1024:
        raise PublishRefused(
            f"reader_read oversized file: {name} "
            f"({pre.st_size} bytes > 64MiB cap)")
    fd = os.open(name, os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0),
                 dir_fd=held._dir_fd)
    try:
        before = os.fstat(fd)
        if not _stat.S_ISREG(before.st_mode) or \
                before.st_nlink != 1:
            raise PublishRefused(
                f"reader_read aliased file: {name}")
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.fstat(fd)
        named = _stat_at(held._dir_fd, name)
        identity = _statx_fd_identity(fd) or (
            ("stat-splice-fallback",) + _identity_of(
                before, held._dir_fd, name))
        if (before.st_dev, before.st_ino,
                before.st_size, before.st_mtime_ns,
                before.st_ctime_ns) != (
                after.st_dev, after.st_ino,
                after.st_size, after.st_mtime_ns,
                after.st_ctime_ns) or (
                pre.st_dev, pre.st_ino,
                pre.st_mtime_ns, pre.st_ctime_ns) != (
                before.st_dev, before.st_ino,
                before.st_mtime_ns,
                before.st_ctime_ns) or (
                named.st_dev, named.st_ino,
                named.st_mtime_ns,
                named.st_ctime_ns) != (
                before.st_dev, before.st_ino,
                before.st_mtime_ns,
                before.st_ctime_ns) or \
                named.st_nlink != 1 or \
                sum(len(c) for c in chunks) != \
                before.st_size:
            raise PublishRefused(
                f"reader_read file swapped during "
                f"read: {name}; refusing")
        _ids = getattr(held, "_read_identities", None)
        if _ids is None:
            _ids = {}
            held._read_identities = _ids
        if name in _ids and _ids[name] != identity:
            raise PublishRefused(
                f"reader_read {name} identity drift "
                "on re-read under same lock (first "
                "pin wins, raw writer); refusing")
        if name not in _ids and len(_ids) >= 512:
            raise PublishRefused(
                "reader_read identity pin cap; "
                "refusing")
        _ids.setdefault(name, identity)
        _raw = b"".join(chunks)
        _hashes = getattr(held, "_read_hashes", None)
        if _hashes is None:
            _hashes = {}
            held._read_hashes = _hashes
        _digest = _sha(_raw)
        if name in _hashes and \
                _hashes[name] != _digest:
            raise PublishRefused(
                f"reader_read {name} content drift "
                "on re-read under same lock; "
                "refusing")
        _hashes.setdefault(name, _digest)
        if identity[0] == "statx-fd":
            _btime_missing = identity[14] is None
        else:
            _sx = identity[-1]
            _btime_missing = _sx is None or \
                _sx[0] is None
        if _btime_missing:
            _al = list(getattr(held, "alarms", []))
            if "reader_identity_btime_unavailable" \
                    not in _al:
                held.alarms = _al + [
                    "reader_identity_btime_"
                    "unavailable"]
        return _raw
    finally:
        os.close(fd)


@contextlib.contextmanager
def reader_lock(directory):
    """Shared locks held across a reader's status check +
    artifact read: directory fd AND legacy lock file
    (created if absent, never unlinked -- the same price
    publishers pay, so an old-version publisher holding
    only the legacy lock is excluded too). Non-blocking:
    a live publisher yields False (caller refuses naming
    it) instead of deadlocking, including same-process.
    O_NOFOLLOW + dev/ino/nlink identity re-checks, legacy
    opened dir_fd-relative in the pinned inode, parent
    fd held for name recheck; flock failure yields
    False, never silently unlocked. Read-only dirs: an
    existing legacy lock opens O_RDONLY (shared flock
    needs no write); an absent legacy lock that cannot
    be created yields a dir-only lock named in mode/
    alarms (no legacy publisher can hold an absent
    lock; reader_lock_recheck refuses if one appears
    in the pinned inode during the read). Creates only
    the legacy lock."""
    fds = []
    held_obj = False
    try:
        fd = os.open(str(directory),
                     os.O_RDONLY
                     | getattr(os, "O_DIRECTORY", 0)
                     | getattr(os, "O_NOFOLLOW", 0))
        fds.append(fd)
        held = os.fstat(fd)
        info = os.stat(str(directory),
                       follow_symlinks=False)
        if (held.st_dev, held.st_ino) == \
                (info.st_dev, info.st_ino) and \
                _stat.S_ISDIR(held.st_mode):
            fcntl.flock(fd, fcntl.LOCK_SH
                        | fcntl.LOCK_NB)
            legacy = Path(directory) / LOCK_NAME
            mode = "dir_and_legacy"
            alarms = []
            legacy_ino = None
            legacy_dev = None
            lfd = None
            try:
                lfd = os.open(
                    LOCK_NAME,
                    os.O_RDWR | os.O_CREAT
                    | getattr(os, "O_NOFOLLOW", 0),
                    0o644, dir_fd=fd)
            except OSError as _exc:
                try:
                    _stat_at(fd, LOCK_NAME)
                    _exists = True
                except OSError:
                    _exists = False
                if _exists:
                    # Read-only file/dir: shared flock
                    # on an O_RDONLY fd still excludes
                    # an exclusive legacy publisher.
                    lfd = os.open(
                        LOCK_NAME,
                        os.O_RDONLY
                        | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=fd)
                elif _exc.errno in (
                        errno.EACCES, errno.EPERM,
                        errno.EROFS):
                    # Proven read-only only: EMFILE/EIO
                    # etc. yield False, never dir-only.
                    mode = "dir_only_no_legacy_lock"
                    alarms = [
                        "reader_lock_dir_only_no_legacy"]
                else:
                    raise
            if lfd is not None:
                fds.append(lfd)
                lst = os.fstat(lfd)
                linfo = _stat_at(fd, LOCK_NAME)
                pinfo = os.stat(str(legacy),
                                follow_symlinks=False)
                if (lst.st_dev, lst.st_ino) != \
                        (linfo.st_dev, linfo.st_ino) or \
                        (lst.st_dev, lst.st_ino) != \
                        (pinfo.st_dev, pinfo.st_ino) or \
                        not _stat.S_ISREG(lst.st_mode) or \
                        lst.st_nlink != 1:
                    raise OSError(
                        "legacy lock identity mismatch")
                legacy_ino = lst.st_ino
                legacy_dev = lst.st_dev
                fcntl.flock(lfd, fcntl.LOCK_SH
                            | fcntl.LOCK_NB)
            held_obj = _ReaderLock(
                directory, fds, mode, alarms,
                held.st_ino, legacy_ino)
            held_obj._dir_dev = held.st_dev
            held_obj._legacy_dev = legacy_dev
            _pin_stat = os.fstat(fd)
            # ctime excluded: rename away-and-back
            # bumps ctime only and is the same
            # directory (clean by contract); create/
            # unlink/rename INSIDE bumps mtime.
            held_obj._dir_identity = (
                _pin_stat.st_dev, _pin_stat.st_ino,
                _pin_stat.st_mtime_ns,
                _pin_stat.st_nlink, _pin_stat.st_size)
            # Parent pin for name recheck (best effort:
            # failure alarms, path recheck still runs).
            try:
                _dir_path = Path(directory)
                if not _dir_path.name:
                    held_obj.alarms = list(
                        held_obj.alarms) + [
                        "reader_lock_parent_unverified"]
                if _dir_path.name:
                    pfd = os.open(
                        str(_dir_path.parent or "."),
                        os.O_RDONLY
                        | getattr(os, "O_DIRECTORY", 0)
                        | getattr(os, "O_NOFOLLOW", 0))
                    fds.append(pfd)
                    held_obj._parent_fd = pfd
                    held_obj._dir_name = _dir_path.name
                    _pin = _stat_at(pfd, _dir_path.name)
                    if (_pin.st_dev, _pin.st_ino) != \
                            (held.st_dev, held.st_ino):
                        raise OSError(
                            "parent name identity "
                            "mismatch")
            except OSError:
                if held_obj._parent_fd is not None:
                    raise
                held_obj.alarms = list(
                    held_obj.alarms) + [
                    "reader_lock_parent_unverified"]
    except OSError:
        held_obj = False
    try:
        yield held_obj
    finally:
        for fd in reversed(fds):
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def reader_status_recheck(held, status, directory,
                          key=None):
    """Refusal if pinned re-read anchor_status differs
    from the status the seq check trusted (generation
    covers seq/head/seen/name-hashes/mode/blocked/
    scope). Re-read is dir_fd-pinned to the locked
    inode, so a path ABA swap cannot substitute the
    other directory's status for either read; a raw
    writer mutating state in the pinned inode between
    reads changes generation and refuses."""
    if type(status) is not dict:
        return "anchor status junk; refusing"
    if not _status_generation_ok(status, key):
        return ("anchor status generation unverified "
                "(mutated/fabricated status, alarms/"
                "auth/window included, never earns "
                "recheck); refusing")
    again = anchor_status_at(
        held, directory, allow_rollback=False,
        allow_unbound=False, key=key)
    keys = _STATUS_GENERATION_KEYS + \
        ("status_generation",)
    if any(again.get(k) != status.get(k)
           for k in keys):
        return ("anchor status changed during read "
                "(pinned generation drift: raw writer "
                "or concurrent publish); refusing")
    return None


def reader_verify_unchanged(held, pairs):
    """Sandwich re-read: [(name, raw)] re-read pinned
    and byte-compared after status recheck. A raw
    writer (no flock) mutating artifact/sidecar
    between first read and validation end refuses
    instead of validating a vanished mix. Byte-
    identical restore via rewrite/rename drifts the
    pinned file identity (dev/ino/size/mtime/ctime)
    and refuses; same-inode restore preserving every
    timestamp remains indistinguishable, named.
    Returns refusal string or None."""
    if type(pairs) is not list or not pairs:
        return "reader_verify_unchanged pairs junk"
    _seen_pairs = {}
    for item in pairs:
        if type(item) is not tuple or len(item) != 2:
            return "reader_verify_unchanged pair junk"
        name, raw = item
        if name in _seen_pairs and \
                _seen_pairs[name] != raw:
            return (f"reader sandwich {name} "
                    "duplicate divergent pairs; "
                    "refusing")
        _seen_pairs[name] = raw
        if type(raw) is not bytes:
            return "reader_verify_unchanged raw junk"
        _ids = getattr(held, "_read_identities",
                       None) or {}
        if name not in _ids:
            return (f"reader sandwich {name} identity "
                    "unknown (not read under this "
                    "lock); refusing")
        try:
            again = reader_read(held, name)
        except (PublishRefused, OSError) as exc:
            return (f"reader sandwich re-read refused "
                    f"{name}: {exc}")
        if _ids.get(name) is not None and \
                getattr(held, "_read_identities",
                        {}).get(name) != _ids[name]:
            return (f"reader sandwich {name} identity "
                    "drift during validation (byte-"
                    "identical restore via rewrite/"
                    "rename); refusing")
        # reader_read setdefault keeps first identity;
        # compare current stat identity explicitly.
        try:
            _now = _stat_at(held._dir_fd, name)
        except OSError as exc:
            return (f"reader sandwich re-read refused "
                    f"{name}: {exc}")
        if _identity_at(held._dir_fd, name) != _ids[name]:
            return (f"reader sandwich {name} identity "
                    "drift during validation (byte-"
                    "identical restore via rewrite/"
                    "rename); refusing")
        if again != raw:
            return (f"reader sandwich {name} changed "
                    "during validation (raw writer, "
                    "no flock); refusing vanished mix")
    return None


def reader_identity_strength(held):
    """btime | no_btime | stat_splice_fallback.
    Splice fallback (stat+statx two calls) is weaker
    than one fd statx and never dressed btime even
    when a btime was read in the splice."""
    _ids = getattr(held, "_read_identities",
                   None) or {}
    if not _ids:
        return "no_reads_pinned"
    if any(type(v) is tuple and v and
           v[0] == "stat-splice-fallback"
           for v in _ids.values()):
        return "stat_splice_fallback"
    if "reader_identity_btime_unavailable" in \
            (getattr(held, "alarms", []) or []):
        return "no_btime"
    return "btime"


def reader_final_recheck(held, status=None,
                         directory=None, key=None):
    """Last-moment sandwich narrowing: re-stat every
    pinned identity + directory name immediately
    before the caller uses validated bytes. Swap
    after THIS returns is the irreducible caller
    window (named); swap between verify and use
    refuses here instead of validating a vanished
    mix. With status+directory, anchor status
    generation is rechecked between identity passes
    and identity re-stated after it, so status drift
    during the sandwich refuses here too; post-final
    and same-inode same-tick remain named.
    Returns refusal string or None."""
    drift = reader_lock_recheck(held)
    if drift:
        return drift
    _ids = getattr(held, "_read_identities",
                   None) or {}
    if not _ids:
        return ("reader final recheck with no pinned "
                "reads; refusing")
    for name, identity in _ids.items():
        try:
            _now = _stat_at(held._dir_fd, name)
        except OSError as exc:
            return (f"reader final recheck {name} "
                    f"vanished: {exc}; refusing")
        if _identity_at(held._dir_fd, name) != identity:
            return (f"reader final recheck {name} "
                    "identity drift after verify "
                    "(swap-after-verify); refusing")
    _hashes = getattr(held, "_read_hashes", {}) or {}
    for name, digest in _hashes.items():
        try:
            _raw = reader_read(held, name)
        except (PublishRefused, OSError) as exc:
            return (f"reader final recheck {name} "
                    f"re-read refused: {exc}")
        if _sha(_raw) != digest:
            return (f"reader final recheck {name} "
                    "content drift after verify; "
                    "refusing")
    # Second stat pass after content re-reads: a swap
    # landing during the hash pass (same-tick restore
    # racing the recheck itself) drifts identity here
    # instead of passing on the first pass. Swap after
    # THIS returns remains the named caller window;
    # same-inode+same-tick+identical-content restore
    # remains indistinguishable, named not closed.
    if not set(_hashes) <= set(_ids):
        return ("reader final recheck hash-only "
                "pinned names without identity; "
                "refusing")
    drift = reader_lock_recheck(held)
    if drift:
        return drift
    for name, identity in _ids.items():
        try:
            _now = _stat_at(held._dir_fd, name)
        except OSError as exc:
            return (f"reader final recheck {name} "
                    f"vanished on second pass: {exc}; "
                    "refusing")
        if _identity_at(held._dir_fd, name) != identity:
            return (f"reader final recheck {name} "
                    "identity drift on second pass "
                    "(swap during final recheck); "
                    "refusing")
    if (status is None) != (directory is None):
        return ("reader final recheck status/"
                "directory pair junk; refusing")
    if status is not None:
        _sdrift = reader_status_recheck(
            held, status, directory, key=key)
        if _sdrift is not None:
            return ("reader final recheck status "
                    f"drift: {_sdrift}")
        # Third identity pass after status recheck:
        # swap landing during status read drifts here.
        for name, identity in _ids.items():
            try:
                _now = _stat_at(held._dir_fd, name)
            except OSError as exc:
                return (f"reader final recheck "
                        f"{name} vanished on third "
                        f"pass: {exc}; refusing")
            if _identity_at(held._dir_fd, name) != identity:
                return (f"reader final recheck "
                        f"{name} identity drift on "
                        "third pass (swap during "
                        "status recheck); refusing")
        # Content pass AFTER status: in-place
        # same-inode overwrite landing during the
        # status read (dir identity unchanged) is
        # caught by hash here, not only by identity.
        for name, digest in _hashes.items():
            try:
                _raw = reader_read(held, name)
            except (PublishRefused, OSError) as exc:
                return (f"reader final recheck "
                        f"{name} post-status re-read "
                        f"refused: {exc}")
            if _sha(_raw) != digest:
                return (f"reader final recheck "
                        f"{name} content drift after "
                        "status recheck; refusing")
        for name, identity in _ids.items():
            try:
                _now = _stat_at(held._dir_fd, name)
            except OSError as exc:
                return (f"reader final recheck "
                        f"{name} vanished on fourth "
                        f"pass: {exc}; refusing")
            if _identity_at(held._dir_fd, name) != identity:
                return (f"reader final recheck "
                        f"{name} identity drift on "
                        "fourth pass (swap during "
                        "post-status content pass); "
                        "refusing")
    return reader_lock_recheck(held)


def _acquire_lock(directory: Path):
    """Hold BOTH locks: flock on the directory fd and
    flock on the legacy .publish-journal.lock file
    (created if absent, never unlinked). Old-version
    publishers hold only the legacy lock, so holding it
    excludes them and vice versa; unlinking it would
    let a newcomer lock a fresh inode beside a live
    holder. Kernel releases both on process death.
    Returns (dir_fd, legacy_fd); close both to release."""
    fd = os.open(str(directory), os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise PublishRefused(
            "publish lock held by a live publisher/"
            "recovery; refusing") from exc
    if directory.is_symlink() or any(
            parent.is_symlink()
            for parent in directory.parents):
        os.close(fd)
        raise PublishRefused(
            f"publish dir aliased under lock: {directory}")
    legacy_lock = directory / LOCK_NAME
    created = False
    try:
        lfd = os.open(str(legacy_lock),
                      os.O_RDWR | os.O_CREAT | os.O_EXCL
                      | getattr(os, "O_NOFOLLOW", 0), 0o644)
        created = True
    except FileExistsError:
        if not _regular(legacy_lock):
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock aliased: {legacy_lock}")
        try:
            lfd = os.open(str(legacy_lock), os.O_RDWR
                          | getattr(os, "O_NOFOLLOW", 0))
        except OSError as exc:
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock unopenable: {exc}; "
                "refusing") from exc
    except OSError as exc:
        os.close(fd)
        raise PublishRefused(
            f"publish legacy lock uncreatable: {exc}; "
            "refusing") from exc
    try:
        fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock held by a live "
            "old-version publisher; refusing") from exc
    # The path must still name the inode we locked: an
    # old version unlinking/recreating it mid-acquire
    # would otherwise split the lock domain.
    try:
        held = os.fstat(lfd)
        named = os.stat(legacy_lock)
    except OSError as exc:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock vanished under acquire "
            "(mixed-version race); refusing") from exc
    if (held.st_dev, held.st_ino) != \
            (named.st_dev, named.st_ino) \
            or held.st_nlink != 1:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock replaced under acquire "
            "(mixed-version race); refusing")
    if created:
        try:
            _fsync_dir(directory)
        except OSError as exc:
            os.close(lfd)
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock fsync failed: {exc}; "
                "refusing") from exc
    return fd, lfd


def _release_lock(fds) -> None:
    if fds is None:
        return
    if type(fds) is int:
        fds = (fds,)
    for fd in reversed(fds):
        try:
            os.close(fd)
        except OSError:
            pass


def _cleanup(directory: Path, doc: dict,
             derived_key=None, dir_fd=None,
             allow_unauthenticated=None,
             allow_unbound=None, allow_rollback=None,
             anchor_path=None, _mode_note=None,
             _probable_repair=False):
    # Seen-ledger first: a crash after this point leaves
    # journal+seen with all targets new, which recovery
    # rolls forward as a no-op; a journal copied back
    # later is refused as replay.
    pruned, anchor_mode = 0, "unanchored_no_dir_fd"
    _seq, _head = None, None
    if dir_fd is not None:
        try:
            pruned, anchor_mode, _seq, _head = \
                _record_seen(
                directory, doc["txid"], derived_key,
                dir_fd, allow_unauthenticated,
                allow_unbound, seq=doc.get("seq"),
                allow_rollback=allow_rollback,
                anchor_path=anchor_path,
                names=[e["name"] for e in doc["files"]],
                _probable_repair=_probable_repair)
            # Preserve pre-completion naming that the
            # ensure-state heal would otherwise erase
            # (migration/heal/genesis modes).
            for _tok in ("migration_unverified",
                         "heal_forward",
                         "genesis_unverified",
                         "moved_dir_override"):
                if _mode_note and _tok in _mode_note \
                        and _tok not in anchor_mode:
                    anchor_mode += f"+pre:{_mode_note}"
                    break
        except OSError as exc:
            raise PublishRefused(
                f"publish cleanup: seen-ledger write "
                f"failed ({exc}); journal kept, "
                "recovery owed") from exc
    for entry in doc["files"]:
        for key in ("staged", "backup"):
            name = entry[key]
            if name is not None:
                try:
                    if dir_fd is not None:
                        _unlink_at(dir_fd, name)
                    else:
                        os.unlink(directory / name)
                except OSError:
                    pass
    try:
        if dir_fd is not None:
            _unlink_at(dir_fd, JOURNAL_NAME)
        else:
            os.unlink(_journal_path(directory))
    except OSError as exc:
        raise PublishRefused(
            f"publish cleanup: journal unlink failed "
            f"({exc}); state swapped but journal remains, "
            "readers blocked, recovery owed") from exc
    try:
        if dir_fd is not None:
            os.fsync(dir_fd)
        else:
            _fsync_dir(directory)
    except OSError as exc:
        raise PublishRefused(
            f"publish cleanup: journal deleted but dir "
            f"fsync failed ({exc}); state is post-swap, "
            "durability unproven") from exc
    return pruned, anchor_mode, _seq, _head


def _recheck(directory: Path, entry, state,
             dir_fd=None) -> None:
    """Foreign modification between classify/backup and
    swap must not be silently overwritten."""
    if dir_fd is not None:
        exists = _exists_at(dir_fd, entry["name"])
        if state == "missing":
            if exists:
                raise PublishRefused(
                    f"publish recovery: {entry['name']} "
                    "reappeared foreign; journal kept")
            return
        expected = entry["new_sha256"] \
            if state == "new" else entry["old_sha256"]
        if expected is None:
            if exists:
                raise PublishRefused(
                    f"publish recovery: {entry['name']} "
                    "foreign; journal kept")
            return
        if not _regular_at(dir_fd, entry["name"]) or \
                _sha(_read_at(dir_fd, entry["name"])) \
                != expected:
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "changed foreign before swap; journal kept")
        return
    target = directory / entry["name"]
    if state == "missing":
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "reappeared foreign; journal kept")
        return
    expected = entry["new_sha256"] if state == "new" \
        else entry["old_sha256"]
    if expected is None:
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "foreign; journal kept")
        return
    if not _regular(target) or _sha(
            target.read_bytes()) != expected:
        raise PublishRefused(
            f"publish recovery: {entry['name']} changed "
            "foreign before swap; journal kept")


def recover_publish(directory, _lock_held=False,
                    key=None,
                    allow_unauthenticated=None,
                    allow_unbound=None,
                    allow_stale=None,
                    allow_rollback=None,
                    anchor_path=None) -> dict:
    """Recover a crashed publish deterministically.

    Returns {action: none|orphans_cleaned|rolled_back|
    rolled_forward, files: [...]}. Idempotent: a second
    call after recovery is action=none. Refuses (journal
    kept) on foreign modification or staged/backup sha
    mismatch -- recovery never guesses."""
    directory = _check_dir(directory)
    if _lock_held:
        # Caller holds the locks; still open a dir fd so
        # file ops are dir_fd-bound to that inode.
        fd = os.open(str(directory), os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0))
        _fds = (fd, fd)
        try:
            return _recover_locked(
                directory, key, allow_unauthenticated,
                allow_unbound, _lock_fds=_fds,
                allow_stale=allow_stale,
                allow_rollback=allow_rollback,
                anchor_path=anchor_path)
        finally:
            os.close(fd)
    _fds = _acquire_lock(directory)
    try:
        return _recover_locked(
            directory, key, allow_unauthenticated,
            allow_unbound, _lock_fds=_fds,
            allow_stale=allow_stale,
            allow_rollback=allow_rollback,
            anchor_path=anchor_path)
    finally:
        _release_lock(_fds)


def _recover_locked(directory: Path, key=None,
                    allow_unauthenticated=None,
                    allow_unbound=None, _lock_fds=None,
                    _derived=None, allow_stale=None,
                    allow_rollback=None,
                    anchor_path=None) -> dict:
    dir_fd = _lock_fds[0] if _lock_fds else None
    derived = _derived if _derived is not None \
        else _journal_key(key)[0]
    # Append witness preflight before classify/swap/
    # orphan cleanup: ahead/fork log refuses with
    # targets untouched, journal kept.
    _pre_st = _load_state(
        directory, derived, dir_fd,
        allow_unauthenticated, allow_unbound)
    _pre_anchors = _load_anchors(
        directory, derived, dir_fd,
        allow_unauthenticated, anchor_path,
        state=_pre_st)
    if _pre_st is not None:
        _fork = _union_append_markers(
            _pre_st, _pre_anchors)
        if _fork:
            raise PublishRefused(_fork)
    _check_append_witness(
        directory, _pre_st, derived)
    doc = _load_journal(
        directory, key, allow_unauthenticated,
        allow_unbound, dir_fd,
        _derived=derived, allow_stale=allow_stale,
        allow_rollback=allow_rollback,
        anchor_path=anchor_path)
    if doc is None:
        # No journal: still surface state rollback /
        # state deletion against the anchor.
        _st = _load_state(
            directory, derived, dir_fd,
            allow_unauthenticated, allow_unbound)
        _anchors = _load_anchors(
            directory, derived, dir_fd,
            allow_unauthenticated, anchor_path,
            state=_st)
        _amode = _check_anchor(
            directory, _st, _anchors, allow_rollback,
            allow_unbound, dir_fd, anchor_path)
        if dir_fd is not None and (
                "override" in _amode
                or (_st is not None
                    and "genesis" in _amode)
                or "heal_forward" in _amode
                or "migration_unverified" in _amode):
            # Operator-authorized rollback / crash-window
            # heal: re-anchor to current state (creating
            # fresh state when it was deleted under
            # override) so the override is one-shot.
            _st = _ensure_state(
                directory, derived, dir_fd,
                allow_unauthenticated, allow_unbound,
                allow_rollback, anchor_path)
            _write_anchors(
                directory, _st, derived, dir_fd,
                anchor_path)
        orphans = []
        _orphan_re = re.compile(
            r"(?:\.journal-(?:stage|backup)-[0-9a-f]{16}-"
            r"[A-Za-z0-9][A-Za-z0-9_.+\- ]*"
            r"|\.journal-tmp-[0-9a-f]{16}"
            r"|\.journal-state-tmp-[0-9a-f]{16}"
            r"|\.journal-anchor-tmp-[0-9a-f]{16})")
        names = sorted(os.listdir(dir_fd)) \
            if dir_fd is not None else \
            sorted(c.name for c in directory.iterdir())
        for name in names:
            if _orphan_re.fullmatch(name) and (
                    _regular_at(dir_fd, name)
                    if dir_fd is not None
                    else _regular(directory / name)):
                if dir_fd is not None:
                    _unlink_at(dir_fd, name)
                else:
                    os.unlink(directory / name)
                orphans.append(name)
        if orphans:
            if dir_fd is not None:
                os.fsync(dir_fd)
            else:
                _fsync_dir(directory)
            return {"action": "orphans_cleaned",
                    "files": orphans,
                    "auth_mode": "no_journal",
                    "freshness_mode": "no_journal",
                    "journal_age_s": None,
                    "anchor_mode": _amode,
                    "anchor_seq": (_st or {}).get(
                        "seq", 0),
                    "anchor_head": (_st or {}).get(
                        "head"),
                    "state_auth": (_st or {}).get(
                        "state_auth")}
        return {"action": "none", "files": [],
                "auth_mode": "no_journal",
                "freshness_mode": "no_journal",
                "journal_age_s": None,
                "anchor_mode": _amode,
                "anchor_seq": (_st or {}).get("seq", 0),
                "anchor_head": (_st or {}).get("head"),
                "state_auth": (_st or {}).get(
                    "state_auth")}

    _preflight_external(directory, anchor_path)
    entries = doc["files"]
    _expected = doc["auth"].get("dir_binding") \
        if type(doc.get("auth")) is dict else None
    if "override" in doc["auth_mode"]:
        _expected = None  # operator-authorized mismatch
    _expected_dir_id = doc.get("_dir_id") \
        if doc.get("schema") in (_SCHEMA, _V4_SCHEMA) \
        else None
    # Classify every target before touching anything.
    states = []
    for entry in entries:
        target = directory / entry["name"]
        exists = _exists_at(dir_fd, entry["name"]) \
            if dir_fd is not None \
            else os.path.lexists(target)
        if exists:
            if not (_regular_at(dir_fd, entry["name"])
                    if dir_fd is not None
                    else _regular(target)):
                raise PublishRefused(
                    f"publish recovery: target aliased "
                    f"{entry['name']}; journal kept")
            current = _sha(_read_at(dir_fd, entry["name"])
                           if dir_fd is not None
                           else target.read_bytes())
            if current == entry["new_sha256"]:
                states.append("new")
            elif entry["old_sha256"] is not None \
                    and current == entry["old_sha256"]:
                states.append("old")
            else:
                raise PublishRefused(
                    f"publish recovery: {entry['name']} "
                    "carries neither old nor new sha "
                    "(foreign modification); journal kept, "
                    "refusing to guess")
        elif entry["old_sha256"] is None:
            states.append("old")
        else:
            states.append("missing")

    if doc.get("_bloom_probable_repair") and not (
            all(st == "new" for st in states)
            or all(st == "old" for st in states)):
        raise PublishRefused(
            "txid_bloom_probable_replay: repair "
            "refused on mixed target states "
            "(probable replay indistinguishable); "
            "journal kept, operator verify targets "
            "by hand")
    commit_new = states[-1] == "new" and \
        entries[-1]["old_sha256"] != \
        entries[-1]["new_sha256"]
    if doc.get("_seen"):
        # Crash after seen-record, before journal
        # unlink: all-new (forward done) or all-old
        # (rollback done) is a byte-harmless no-op
        # completion. Mixed states are replay.
        if all(st == "new" for st in states):
            pruned, anchor_mode, _cseq, _chead = \
                _cleanup(
                directory, doc, derived, dir_fd,
                allow_unauthenticated, allow_unbound,
                allow_rollback, anchor_path,
                _mode_note=doc.get("_anchor_mode"),
                _probable_repair=bool(doc.get(
                    "_bloom_probable_repair")))
            return {"action": "rolled_forward",
                    "files": [e["name"] for e in entries],
                    "auth_mode": doc["auth_mode"],
                    "freshness_mode": doc["freshness_mode"],
                    "journal_age_s": doc["journal_age_s"],
                    "state_auth": doc.get("_state_auth"),
                    "seen_pruned": pruned,
                    "anchor_mode": anchor_mode,
                    "anchor_seq": _cseq,
                    "anchor_head": _chead,
                    "seen_noop": True}
        if all(st == "old" for st in states):
            pruned, anchor_mode, _cseq, _chead = \
                _cleanup(
                directory, doc, derived, dir_fd,
                allow_unauthenticated, allow_unbound,
                allow_rollback, anchor_path,
                _mode_note=doc.get("_anchor_mode"),
                _probable_repair=bool(doc.get(
                    "_bloom_probable_repair")))
            return {"action": "rolled_back",
                    "files": [e["name"] for e in entries],
                    "auth_mode": doc["auth_mode"],
                    "freshness_mode": doc["freshness_mode"],
                    "journal_age_s": doc["journal_age_s"],
                    "state_auth": doc.get("_state_auth"),
                    "seen_pruned": pruned,
                    "anchor_mode": anchor_mode,
                    "anchor_seq": _cseq,
                    "anchor_head": _chead,
                    "seen_noop": True}
        raise PublishRefused(
            "publish journal replay: txid already in "
            "seen ledger with mixed target states "
            "(journal copied back after completion); "
            "journal kept, refusing -- operator repair "
            "after verifying targets: remove "
            + JOURNAL_NAME + " and its staged/backup "
            "files")
    if commit_new:
        # Roll forward: remaining staged files verified
        # by sha before any swap.
        for entry, state in zip(entries, states):
            if state == "new":
                continue
            staged = directory / entry["staged"]
            if not (_regular_at(dir_fd, entry["staged"])
                    if dir_fd is not None
                    else _regular(staged)) or _sha(
                    _read_at(dir_fd, entry["staged"])
                    if dir_fd is not None
                    else staged.read_bytes()) \
                    != entry["new_sha256"]:
                raise PublishRefused(
                    f"publish recovery: staged "
                    f"{entry['name']} missing/sha "
                    "mismatch; journal kept")
        for entry, state in zip(entries, states):
            if state != "new":
                _assert_dir_identity(
                    directory, _lock_fds, _expected,
                    _expected_dir_id)
                _recheck(directory, entry, state, dir_fd)
                if dir_fd is not None:
                    _chmod_at(dir_fd, entry["staged"],
                              entry["mode"])
                    _replace_at(dir_fd, entry["staged"],
                                entry["name"])
                else:
                    os.chmod(directory / entry["staged"],
                             entry["mode"])
                    os.replace(directory / entry["staged"],
                               directory / entry["name"])
        if dir_fd is not None:
            os.fsync(dir_fd)
        else:
            _fsync_dir(directory)
        _assert_dir_identity(directory, _lock_fds, _expected,
                             _expected_dir_id)
        pruned, anchor_mode, _cseq, _chead = \
                _cleanup(
            directory, doc, derived, dir_fd,
            allow_unauthenticated, allow_unbound,
            allow_rollback, anchor_path,
            _mode_note=doc.get("_anchor_mode"))
        return {"action": "rolled_forward",
                "files": [e["name"] for e in entries],
                "auth_mode": doc["auth_mode"],
                "freshness_mode": doc["freshness_mode"],
                "journal_age_s": doc["journal_age_s"],
                "state_auth": doc.get("_state_auth"),
                "seen_pruned": pruned,
                "anchor_mode": anchor_mode,
                "anchor_seq": _cseq,
                "anchor_head": _chead}
    # Roll back: backups verified by sha before any swap.
    for entry, state in zip(entries, states):
        if state == "old":
            continue
        if entry["old_sha256"] is None:
            continue  # created by publish; unlink below
        backup = directory / entry["backup"]
        if not (_regular_at(dir_fd, entry["backup"])
                if dir_fd is not None
                else _regular(backup)) or _sha(
                _read_at(dir_fd, entry["backup"])
                if dir_fd is not None
                else backup.read_bytes()) \
                != entry["old_sha256"]:
            raise PublishRefused(
                f"publish recovery: backup "
                f"{entry['name']} missing/sha mismatch; "
                "journal kept")
    for entry, state in reversed(list(zip(entries, states))):
        if state == "old":
            continue
        target = directory / entry["name"]
        _assert_dir_identity(directory, _lock_fds, _expected,
                             _expected_dir_id)
        _recheck(directory, entry, state, dir_fd)
        if entry["old_sha256"] is None:
            if dir_fd is not None:
                _unlink_at(dir_fd, entry["name"])
            else:
                os.unlink(target)
        elif dir_fd is not None:
            _chmod_at(dir_fd, entry["backup"],
                      entry["mode"])
            _replace_at(dir_fd, entry["backup"],
                        entry["name"])
        else:
            os.chmod(directory / entry["backup"],
                     entry["mode"])
            os.replace(directory / entry["backup"], target)
    if dir_fd is not None:
        os.fsync(dir_fd)
    else:
        _fsync_dir(directory)
    pruned, anchor_mode, _cseq, _chead = \
                _cleanup(
        directory, doc, derived, dir_fd,
        allow_unauthenticated, allow_unbound,
        allow_rollback, anchor_path,
        _mode_note=doc.get("_anchor_mode"))
    return {"action": "rolled_back",
            "files": [e["name"] for e in entries],
            "auth_mode": doc["auth_mode"],
            "freshness_mode": doc["freshness_mode"],
            "journal_age_s": doc["journal_age_s"],
            "state_auth": doc.get("_state_auth"),
            "seen_pruned": pruned,
            "anchor_mode": anchor_mode,
            "anchor_seq": _cseq,
            "anchor_head": _chead}


def rotate_repair_epoch(directory, key=None,
                        anchor_path=None,
                        allow_unauthenticated=None,
                        allow_unbound=None):
    """Operator repair-epoch rotation: archive the
    current epoch's searchable keys/hashes/tombstones
    into the epoch anchor hash and start a fresh
    epoch (capacity is per-epoch). Requires journal
    key + env GS_PUBLISH_JOURNAL_REPAIR_ROTATE =
    repair_epoch_rotate_token(...) bound to current
    epoch/head/count/keys-hash; bare 1 / junk / no
    key refuses fail-closed. Journal present refuses
    (recovery first). Returns epoch summary."""
    directory = _check_dir(directory)
    derived, _src = _journal_key(key)
    env = os.environ.get(
        "GS_PUBLISH_JOURNAL_REPAIR_ROTATE")
    if env is None or not _SHA_RE.fullmatch(env or ""):
        raise PublishRefused(
            "GS_PUBLISH_JOURNAL_REPAIR_ROTATE junk/"
            "absent (HMAC rotation token hex only; "
            "bare 1 never rotates); refusing")
    if derived is None:
        raise PublishRefused(
            "repair epoch rotation without journal "
            "key refused: unauthenticated rollover "
            "would launder tombstone erasure")
    if os.path.lexists(_journal_path(directory)):
        raise PublishRefused(
            "publish journal present; recovery owed "
            "before repair epoch rotation")
    lock = _acquire_lock(directory)
    try:
        dir_fd = lock[0]
        if _exists_at(dir_fd, JOURNAL_NAME):
            raise PublishRefused(
                "publish journal appeared under lock; "
                "recovery owed before rotation")
        state = _ensure_state(
            directory, derived, dir_fd,
            allow_unauthenticated,
            allow_unbound=allow_unbound,
            anchor_path=anchor_path,
            _for_rotation=True)
        want = repair_epoch_rotate_token(
            derived, state["dir_id"],
            int(state.get("repair_epoch") or 0),
            state.get("repair_head"),
            int(state.get("repair_count") or 0),
            _repair_keys_hash(state),
            int(state.get("seq") or 0),
            state.get("head"),
            state.get("repair_epoch_anchor"),
            markers=(
                bool(state.get(
                    "repair_legacy_base_seen")),
                bool(state.get(
                    "pre7_pruned_keys_seen"))))
        if want is None or not hmac.compare_digest(
                env, want):
            raise PublishRefused(
                "repair epoch rotation token mismatch "
                "(bound dir/epoch/head/count/keys); "
                "refusing")
        epoch_anchor = _epoch_anchor_digest(state)
        if state.get("repair_legacy_base_seen") or \
                state.get("pre7_pruned_keys_seen") or \
                state.get(
                    "_chain_incomparable_override") or \
                state.get(
                    "_epoch_anchor_pre_rotation"):
            # Rotation archives markers; it never
            # verifies pre-rotation history. Stamp
            # so require-flag gates refuse records
            # at/before rotation retroactively.
            state["witness_migration_at_seq"] = max(
                state.get("witness_migration_at_seq")
                or 0, int(state.get("seq") or 0))
        state["repair_epoch"] = int(
            state.get("repair_epoch") or 0) + 1
        state["repair_epoch_anchor"] = epoch_anchor
        state["repair_chain_base"] = state.get(
            "repair_head") or _genesis_head(
            state["dir_id"])
        state["repair_chain_base_count"] = int(
            state.get("repair_count") or 0)
        state["repair_chain_hashes"] = []
        state["bloom_repair_receipts"] = []
        state["bloom_repair_tombstones"] = []
        state["bloom_repair_tombstone_keys"] = []
        state.pop("_repair_chain_legacy_base", None)
        state["repair_legacy_base_seen"] = False
        state["pre7_pruned_keys_seen"] = False
        _write_state(directory, state, derived,
                     dir_fd)
        _write_anchors(directory, state, derived,
                       dir_fd, anchor_path)
        return {"repair_epoch":
                state["repair_epoch"],
                "repair_epoch_anchor": epoch_anchor,
                "repair_count": int(
                    state.get("repair_count") or 0),
                "repair_capacity_remaining":
                _REPAIR_CAP}
    finally:
        _release_lock(lock)


class _Txid(str):
    """txid string carrying anchor_mode naming."""


def publish_files(directory, writes, *,
                  _crash_hook=None, key=None,
                  allow_unauthenticated=None,
                  allow_rollback=None, anchor_path=None,
                  allow_unbound=None):
    """Journaled publish of [(name, bytes), ...] in order
    (commit marker last). Returns the txid.

    Refuses when a journal is already present (recovery
    owed), on aliased targets, junk names/bytes. A normal
    OSError mid-swap rolls back through the journal; a
    SimulatedCrash from _crash_hook (test fault) leaves
    journal+staged+backups exactly as process death
    would, for recover_publish."""
    directory = _check_dir(directory)
    journal_key, _key_source = _journal_key(key)
    if os.path.lexists(_journal_path(directory)):
        raise PublishRefused(
            "publish journal present; crash recovery "
            "owed before publishing (recover_publish)")
    if type(writes) is not list or not writes:
        raise PublishRefused("publish writes junk/empty")
    prepared = []
    seen = set()
    for item in writes:
        if type(item) is not tuple or len(item) != 2:
            raise PublishRefused("publish write junk")
        name, raw = item
        name = _check_name(name)
        if name in seen:
            raise PublishRefused(
                f"publish duplicate file {name}")
        seen.add(name)
        if type(raw) is not bytes:
            raise PublishRefused(
                f"publish bytes junk for {name}")
        target = directory / name
        if os.path.lexists(target) and not _regular(target):
            raise PublishRefused(
                f"publish target aliased: {name}")
        prepared.append((name, raw))

    txid = secrets.token_hex(8)
    _lock_fd = _acquire_lock(directory)
    dir_fd = _lock_fd[0]
    if _exists_at(dir_fd, JOURNAL_NAME):
        _release_lock(_lock_fd)
        raise PublishRefused(
            "publish journal appeared under lock; crash "
            "recovery owed before publishing "
            "(recover_publish)")
    entries = []
    staged_names = []
    try:
        # State first: dir_id for the /4 binding plus
        # the seen ledger (migration creates it here).
        state = _ensure_state(
            directory, journal_key, dir_fd,
            allow_unauthenticated,
            allow_unbound=allow_unbound,
            allow_rollback=allow_rollback,
            anchor_path=anchor_path)
        _rerolls = 0
        while _txid_seen(state, _txid_hash(txid)):
            _rerolls += 1
            if _rerolls > 64:
                raise PublishRefused(
                    "txid_bloom_saturation: 64 fresh "
                    "txids hit seen/Bloom (fp_estimate="
                    f"{_bloom_fp_estimate(state)}); "
                    "refusing instead of livelock")
            txid = secrets.token_hex(8)
        for name, raw in prepared:
            if _exists_at(dir_fd, name) and not \
                    _regular_at(dir_fd, name):
                raise PublishRefused(
                    f"publish target aliased: {name}")
            mode = (os.stat(name, dir_fd=dir_fd)
                    .st_mode & 0o7777
                    if _exists_at(dir_fd, name)
                    else 0o644)
            staged = f"{_STAGE_PREFIX}{txid}-{name}"
            _write_fsync_at(dir_fd, staged, raw, mode)
            staged_names.append(staged)
            backup = None
            old_sha = None
            if _exists_at(dir_fd, name):
                old_raw = _read_at(dir_fd, name)
                old_sha = _sha(old_raw)
                backup = f"{_BACKUP_PREFIX}{txid}-{name}"
                _write_fsync_at(dir_fd, backup,
                                old_raw, mode)
                staged_names.append(backup)
            entries.append({
                "name": name, "staged": staged,
                "backup": backup,
                "new_sha256": _sha(raw),
                "old_sha256": old_sha, "mode": mode})
        binding = _dir_binding(directory, dir_fd,
                               state["dir_id"])
        seq = state.get("seq", 0) + 1
        issued_at = int(time.time())
        expires_at = issued_at + _FRESH_TTL_S
        nonce = secrets.token_hex(16)
        if journal_key is not None:
            auth = {"mode": "hmac-sha256",
                    "key_id": _key_id(journal_key),
                    "dir_binding": binding,
                    "nonce": nonce}
            body = {"schema": _SCHEMA, "txid": txid,
                    "seq": seq,
                    "issued_at": issued_at,
                    "expires_at": expires_at,
                    "files": entries, "auth": auth}
            auth = {**auth,
                    "mac": _journal_mac(journal_key, body)}
        else:
            auth = {"mode": "unauthenticated_no_key",
                    "dir_binding": binding,
                    "nonce": nonce}
        doc = {"schema": _SCHEMA, "txid": txid,
               "seq": seq,
               "issued_at": issued_at,
               "expires_at": expires_at,
               "files": entries, "auth": auth}
        journal_raw = (json.dumps(
            doc, indent=2, sort_keys=True,
            allow_nan=False) + "\n").encode("utf-8")
        if _exists_at(dir_fd, JOURNAL_NAME):
            raise PublishRefused(
                "publish journal appeared during staging "
                "(mixed-version overlap); crash recovery "
                "owed before publishing (recover_publish)")
        tmp = f".journal-tmp-{txid}"
        _write_fsync_at(dir_fd, tmp, journal_raw, 0o600)
        _replace_at(dir_fd, tmp, JOURNAL_NAME)
        os.fsync(dir_fd)
    except BaseException:
        # Before the prepare point targets are untouched;
        # staged/backup/journal-tmp are orphans. Remove
        # what we made (a real crash here leaves orphans
        # recover_publish cleans; same end state).
        for name in staged_names:
            try:
                _unlink_at(dir_fd, name)
            except OSError:
                pass
        try:
            _unlink_at(dir_fd, f".journal-tmp-{txid}")
        except OSError:
            pass
        _release_lock(_lock_fd)
        raise

    _swapped = False
    try:
        for index, entry in enumerate(entries):
            # A mixed-version publisher that slipped the
            # lock domain (legacy lock unlinked under it
            # by a /2 publisher) must not swap under us:
            # the journal on disk must still be ours.
            _assert_dir_identity(
                directory, _lock_fd, binding,
                state["dir_id"])
            if not _regular_at(dir_fd, JOURNAL_NAME) or \
                    _read_at(dir_fd, JOURNAL_NAME) \
                    != journal_raw:
                raise PublishRefused(
                    "publish journal replaced foreign "
                    "mid-swap (mixed-version overlap); "
                    "recovery owed, refusing")
            _recheck(directory, entry, "old", dir_fd)
            _chmod_at(dir_fd, entry["staged"],
                      entry["mode"])
            _replace_at(dir_fd, entry["staged"],
                        entry["name"])
            if _crash_hook is not None:
                _crash_hook(index, entry["name"])
        os.fsync(dir_fd)
        _assert_dir_identity(directory, _lock_fd, binding,
                             state["dir_id"])
        _swapped = True
        _pruned, _amode, _cseq, _chead = _cleanup(
            directory, doc, journal_key, dir_fd,
            allow_unauthenticated,
            allow_unbound=allow_unbound,
            allow_rollback=allow_rollback,
            anchor_path=anchor_path,
            _mode_note=state.get("anchor_mode"))
    except SimulatedCrash:
        raise
    except PublishRefused:
        raise
    except (OSError, KeyboardInterrupt) as exc:
        if _swapped:
            raise PublishRefused(
                f"publish swapped but cleanup failed "
                f"({exc}); journal kept, recovery owed") \
                from exc
        try:
            # Captured derived key, never re-derived from
            # a possibly rotated/removed env mid-publish.
            result = _recover_locked(
                directory, _derived=journal_key,
                allow_unauthenticated=journal_key is None,
                _lock_fds=_lock_fd,
                allow_rollback=allow_rollback,
                anchor_path=anchor_path)
        except PublishRefused as rb_exc:
            raise PublishRefused(
                f"publish failed ({exc}) and rollback "
                f"refused: {rb_exc}") from exc
        raise PublishRefused(
            f"publish failed and "
            f"{result['action'].replace('_', ' ')}: "
            f"{exc}") from exc
    finally:
        _release_lock(_lock_fd)
    out = _Txid(txid)
    out.name_hashes = name_hashes(
        [name for name, _raw in prepared])
    out.anchor_mode = _amode
    out.seq = _cseq if _cseq is not None else seq
    out.head = _chead
    return out
