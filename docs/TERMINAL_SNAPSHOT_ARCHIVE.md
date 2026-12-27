# Terminal snapshot bundle archive

PR #15 captures a bundle, PR #16 verifies one bundle and states
the runbook. This layer keeps the archive honest as bundles
accumulate: demo first, then real, rehearsals in between.

## Layout

One combined JSON file per kept bundle in one directory:

```text
terminal-archive/
  2026-12-26-demo.json     manifest + receipt (+ private snapshot)
  2026-12-26-real.json
  index.json               built by the archive CLI, hashes only
```

A raw snapshot inside a bundle carries login/server. Keep the
whole archive private if any bundle carries one; the audit names
`private_snapshot_storage_owed` whenever a snapshot is present.
The index never contains raw identity or snapshot content; it
binds each bundle's relative path plus login/server HMACs.

Completeness is accounting, not filename opt-out. Every entry
under the archive directory is walked recursively: regular
`.json`/`.JSON` files are bundles (bound by relative path, so
renaming one after indexing is a named `bundle_path_mismatch`),
the exact `--index` file is the index, and anything else —
non-JSON file, empty directory, symlink, FIFO or other
non-regular file — refuses the run by name
(`unaccounted_archive_entry:<relpath>:<kind>`, exit 2) instead
of being skipped. Explicit `--bundle` files outside the archive
are bound and named `external:<basename>` in entries and notes;
two different external files with the same basename are refused
as ambiguous. Move notes/READMEs out of the archive directory.

## Build the index

```bash
python scripts/terminal_snapshot_archive.py \
    --archive-dir terminal-archive --build-index \
    --out terminal-archive/index.json
```

Entries are capture-ordered and hash-chained: each entry binds
the previous entry hash, its bundle's relative path, symbol
name and quoting spec (`symbol_digits`/`symbol_point`) and
login/server HMACs, so deleting, inserting, reordering,
renaming, swapping or editing an entry breaks agreement by
name. The builder refuses to backdate an index before the last
capture it indexes. Building an index blesses nothing — each
entry records that bundle's verdict at capture, blocked and
inconsistent included. Exit 0 only when every indexed bundle
was complete at capture and a complete live demo is present
(or `--allow-rehearsal-only` explicitly accepts a
rehearsal-only index). Audit-only flags (`--require-*`,
`--expected-symbol`, `--expected-symbol-digits`/
`--expected-symbol-point`, gap/retention bounds) are refused in
`--build-index` mode, never silently ignored. `--out` must not
already exist or resolve to any input (index, bundle, archive
entry); pick a new path to rebuild. Output is written through
a unique O_EXCL temp file and linked into place without
overwriting, so a planted `<out>.tmp` symlink is never followed.

## Audit the archive

```bash
set GS_TERMINAL_IDENTITY_KEY=<same >=32-byte secret as capture>
python scripts/terminal_snapshot_archive.py \
    --archive-dir terminal-archive \
    --index terminal-archive/index.json \
    --require-index --require-live-demo
```

After an identity-key rotation the audit also needs the
previous key and rebind proofs (repeatable):
`--prev-identity-key-env GS_TERMINAL_PREV_IDENTITY_KEY
--rebind-proof <proof.json>`, plus
`--allow-demo-identity-change` when demo/real logins
legitimately differ. The latest live record in each
environment must carry the active generation
(`archive_latest_record_not_active_generation:<env>`);
any-active is not enough.

**Demo re-capture after rotation (operator sequence).**
Demo-old + real-new with a dual-signed demo rebind proof
attests demo-first in the core verifier, but the archive
still blocks until the demo is re-captured under the active
generation. Re-capture alone does not clear the archive:
keep both proofs -- the demo proof (demo-old -> real-new)
**and** a same-environment proof binding demo-old ->
demo-recap exact bundle hashes -- or the demo generation
transition blocks named
(`identity_key_generation_changed_in_archive:demo`). The
recap must be `live_terminal` and strictly later than the
old demo (a same-instant tie blocks); rebuild the index
after adding it, then re-audit with both `--rebind-proof`
files. A complete archive no longer owes
`active_generation_demo_capture_owed` (discharged by note).
Proofs are minted with `scripts/terminal_rebind_proof.py`
(`--old-bundle`/`--new-bundle`, `--demo` for the
demo -> real schema, explicit `--rebound-at` strictly
between the captures): fields derive from the exact
bundles, each bundle must verify at its capture under
its own key, and both keys stay in the operator's hands,
env-only (`GS_TERMINAL_PREV_IDENTITY_KEY` /
`GS_TERMINAL_IDENTITY_KEY`, names pinned), never in a
file or command line. Adjacency in the supplied index is checked only when the
mint is given the kept index (`--archive-index`): old and
new must be consecutive in it for that symbol/transition
-- an intervening capture, a same-instant tie, an
old-generation capture after the new bundle, or a
new-generation capture before the old bundle refuses by
name (`rebind_not_adjacent_intervening_bundle` and kin),
and the index chain/hash must verify. Index hashes are
unkeyed, so adjacency is relative to the presented index;
`--expected-index-hash` (the externally anchored hash)
makes an omitted bundle detectable, and the mint names
`adjacency_in_supplied_index=<index_hash>` plus
`adjacency_anchor=expected|unanchored` on stderr, and
the proof itself is the `/2` schema dual-signing the
adjacency binding (`index_hash`, `head_entry_hash`,
old/new sequences, `entry_count`). The archive audit
is the consumer: a `/2` proof covers only against the
matching presented index, with adjacency re-derived
from it (`rebind_adjacency_consumer_checked`); an
append-only grown index whose first `entry_count`
entries chain to the signed head is the same kept
history extended and still matches, while prune/
rebuild/relabel breaks the prefix. Absent
or rebuilt/swapped index blocks
`rebind_adjacency_index_required_missing` /
`rebind_adjacency_index_mismatch` and the proof is
excluded, never downgraded; re-mint against the
rebuilt index (both keys kept) is owed after a prune.
Continuity/retention gate the same way. Without `--archive-index` the mint is
the `/1` schema and still names `adjacency_not_proven`;
a verified `/1` proof blocks at the archive consumer
(`rebind_adjacency_unbound_not_actionable`,
`rebind_adjacency_remint_owed`) -- owed-only would be a
permanent opt-out from consumer-checked adjacency.
Per-proof HMAC verification and retired-generation
expiry still judge `/1` honestly.
The index stays unkeyed: omission is detectable only
against the external anchor, owed by name. Rebuilding the index after adding
the recap uses `--rebuild-index --index <old> --out <new>`
on this script: dropped/changed entries refuse unless
`--allow-entry-drop`/`--allow-entry-change` is declared,
and the old index is never overwritten. Minting live
provenance needs more than the recap: capture a **fresh
real bundle after** the recap demo and verify it against
the active demo within the demo gap window; the old
rebind-attested real verdict never mints.

Each bundle is re-verified **at its own capture time**. Archived
bundles are expected to be expired by audit time; expiry is
counted (`expired_at_audit`), not treated as tampering. On top
of the per-bundle verdicts the audit checks what one bundle
cannot see:

- **Demo before real.** The first real live bundle needs a
  complete live demo bundle captured strictly earlier and
  re-verified at its capture. Same-instant, later, contest, or
  rehearsal demo bundles do not satisfy it. Demo proof expires:
  the demo must be within `--max-demo-age-seconds` (default
  7 days) before the first real capture it proves (later
  reals are bound by identity/symbol continuity)
  (`demo_proof_expired`), and is bound by exact symbol
  (`XAUUSD.m` demo does not prove `XAUUSD` real), by quoting
  spec (same name at digits 3 does not prove digits 2;
  absent spec is `demo_proof_unbound:symbol_digits_absent` /
  `symbol_point_absent`, never waived by identity change),
  and by server/login HMAC. The actual demo bundle is supplied to the
  per-bundle verifier, never a demo hash alone. Demo and real accounts legitimately differ
  on a real host, so declare that explicitly with
  `--allow-demo-identity-change` (named in the verdict notes);
  undeclared, an other-server/other-login demo blocks by name,
  and an absent binding field is `demo_proof_unbound:<field>`,
  never a silent pass. A rehearsal-only audit does not exit 0:
  a complete live demo is required unless
  `--allow-rehearsal-only` is passed explicitly.
- **Duplicates and collisions.** The same bundle twice blocks;
  the same manifest or receipt hash bound to a different bundle
  is inconsistent.
- **Continuity.** Login/server HMAC changes inside one
  environment block by name (demo → real legitimately changes
  account). Symbol changes block; continuity/expected-symbol
  compare the base instrument, but demo binding above is
  exact, so a suffix change between demo and real blocks.
  Quoting-spec drift under one exact name blocks too
  (`symbol_spec_changed_in_archive:<symbol>`): digits 2 /
  point 0.01 becoming digits 3 / point 0.001 reprices
  friction 10x and is not the same instrument spec. An
  unknown spec beside known spec for that name blocks
  (`symbol_spec_unknown_in_archive`); declare the expected
  spec with `--expected-symbol-digits` +
  `--expected-symbol-point` (a coherent pair) to bind it
  outright (`symbol_spec_mismatch_expected`).
- **Declared bounds.** `--max-gap-seconds` and
  `--max-retention-seconds` block by name when exceeded. The
  audit is read-only: it never deletes, rotates, or rewrites a
  bundle or the index. Retention is the owner's decision.
- **Index agreement.** Missing bundles, unindexed bundles,
  edited or re-hashed entries that disagree with the bundles
  (path, symbol name/spec, identity HMACs included), broken
  chains, a
  rewritten `honesty_bound` (exact-checked), and backdated or
  future-dated indexes are inconsistent by name. Index keys and
  string values are scanned for raw identity and secret-shaped
  content; findings name the position, never echo the value.
  Legacy entries predating the spec pair (both fields absent)
  dual-accept as unknown spec and are never relabelled; a
  lone digits or point field is no producer shape and is
  inconsistent by name. Spec-present entries are the current
  full shape only (key_id/terminal_build predate spec).
  A legacy/mixed index owes `index_symbol_spec_unbound_legacy`
  + `archive_index_rebuild_owed`; rebuild the index to record
  spec. Entries likewise state both identity-binding
  generations (`identity_binding_version` and, for a real
  entry bound to a demo, `demo_identity_binding_version`,
  0-3 or null); the pair is both-or-neither and present only
  in the current full shape. Generation-less legacy entries
  dual-accept, owe `index_identity_binding_unbound_legacy` +
  rebuild, and are never relabelled v3; a generation that
  disagrees with the presented bundle is inconsistent by
  name (the proof-explained demo-rebind upgrade, null to 3,
  excepted like status). Adjacency refuses a transition or
  relevant intervening entry below v3
  (`rebind_adjacency_identity_binding_unbound`), and a
  post-prune rebuild is not verified until every entry
  states its generations. Null identity version means
  unverified/mismatch (keyless build, wrong-generation
  key): it never counts bound, and a keyless-built index
  audited keyed mismatches on generation alone, never
  silently upgrades. Real+live with demo version null
  means no satisfying demo stated; failed-demo generation
  evidence lives in the verdict, not the entry. Stored
  plans/receipts embedding the old index summary fail
  exact recomputation; remint them. The index schema stays `/1` while the entry shape
  grows, the key_id/terminal_build precedent: strict external
  consumers must accept the added entry fields. Stored
  continuity/health receipts minted before spec binding embed
  the old archive verdict hash/binding and verify
  inconsistent against current recomputation; remint them,
  they never verify complete.
- **Snapshot recomputation.** `--require-snapshot-recompute`
  demands every complete bundle carry its private snapshot and
  verify by full recomputation with the identity key.

Exit codes: 0 archive complete, 3 blocked or inconsistent,
2 usage/unreadable input. Inputs are count-, per-file- and
total-size-capped before loading (1000 bundles, 5 MB each,
64 MB total), regular-file only (a FIFO is named from `lstat`,
never opened), no-follow where supported; duplicate JSON keys,
NaN/Infinity, deep nesting and huge integers are named usage
errors, never tracebacks. On Windows, where `O_NOFOLLOW` is
unavailable, symlinks/reparse points are refused by `lstat`
plus an opened-file identity check — that narrows the race but
does not eliminate it, so keep the archive directory trusted
(ACLs) there.

## Honesty bound

Hashes are unkeyed and `source` is self-declared, so a
hand-forged archive of live-shaped bundles from someone holding
the identity key (or audited without one, binding HMAC named
unverified owed per bundle) can audit consistent without ever
touching a terminal; without the key a forger fails the
receipt binding HMAC. That is tested explicitly.
The audit proves consistency at capture, chronology, continuity,
and index agreement — never capture authenticity.
`live_allowed`, `promotion_authorized`, `sent`,
`external_send` and `deleted` are always False, in verdict and
index alike; a claimed True in a re-hashed index is
inconsistent by name. Fixture/rehearsal evidence is never live
evidence. Live proof remains the host run itself: demo first,
on the Windows terminal, bundles kept and archived.

No-anchor bound: an index `created_at` is self-declared.
Without an external anchor — the head/index hash recorded
somewhere the archive writer cannot rewrite, signed or
timestamped — a re-hashed index can backdate `created_at` to
any instant at/after its last capture and still agree with the
bundles. The verdict states this (`index_anchor.anchored:
false`), names `index_created_at_self_declared_no_anchor`, and
owes `external_index_anchor_owed` whenever an index is
audited; the date itself is not evidence until anchored.
Anchor tooling: `scripts/terminal_index_anchor.py mint
--index <index> --role current|before|audit|retention
--anchor-source git|timestamp_service|email|chat|
operator_record|other_external [--prev-anchor <previous>]
--out <anchor.json>` mints a closed-schema /3 record binding
role/`index_hash`/head/entry_count/`index_created_at`/
`prev_anchor_hash` plus the retention context its role
allows (unverifiable index, unknown source/role,
anchored-at before creation or future, cross-role or
same-index-replay predecessor refuse) for recording
externally; `verify --role <role> [--prev-anchor <previous>]`
judges it against a presented index in that slot, and
`chain --role <role> --anchor <a1> --anchor <a2> ...` judges
the kept sequence (genesis, link, fork, duplicate, replay,
bound-audit replay, unbound discontinuity link). Roles are
consumer slots: `current` live index, `before`
pre-prune/planning index, `audit` index at retention-audit
time, `retention` rebuilt post-prune index. Retention
binding follows a role matrix shaped by temporality:
current/before bind neither hash (a before anchor predates
the plan); an audit anchor binds `plan_hash` (mint
`--retention-plan <plan.json>`, after the plan and before
the audit); a retention anchor binds `plan_hash` +
`audit_hash` + a discontinuity descriptor recomputed from
the before/rebuilt indexes and the audit's
pruned/added/remaining sets (mint `--retention-plan
<plan.json> --retention-audit <audit.json> --before-index
<before-index.json>`, after the audit receipt exists).
Bound values are derived from the documents — hashes
recomputed, schema/plan/index agreement checked — never
typed; minting an unbound audit/retention anchor refuses.
The retention anchor is judged post-receipt (continuity):
presenting it back into the retention audit blocks as
`retention_index_anchor_binds_audit_hash_self_reference`,
and continuity excludes retention inputs from the audit
recompute. Where binding is in play (plan/audit presented),
an unbound /2 audit/retention record blocks as
`index_anchor_retention_binding_unbound_legacy` and
hash-only input blocks as
`index_anchor_retention_binding_unbound_hash_only` —
neither discharges the role owed; standalone, a /2 bound
slot still declares owing `external_anchor_remint_v3_owed`.
A bound anchor presented without its plan/audit context is
`declared_bound_unjudged` and owes
`external_anchor_binding_context_owed`. Verdicts expose
`anchor_hash` and the declared bound hashes so the exact
record judged can be compared against the externally kept
copy; the alert/watch summary carries `binding_status` +
bound hashes, and a binding change or loss at constant
scope events as anchor regression. A /2 or /3 anchor in
the wrong slot, the same anchor (or bare hash) aliased
across slots, or a legacy /1 record in a per-role slot
blocks by name; /1 current still declares with
`external_anchor_remint_v2_owed`. Prefix scope is
current-only (grown append-only, tail counted unanchored,
refresh owed); before/audit/retention judge exact only, a
before/audit anchor minted after the plan/audit blocks as
postdating its bound, and an audit/retention anchor minted
before the plan/audit it binds blocks as predating it. A
bound `prev_anchor_hash` without the predecessor record
presented blocks (`index_anchor_prev_presentation_owed`);
hash-only per-role input outside a bound context is
labelled `declared_hash_only` and owes the record.
Audit/continuity/health/alert/delivery/retention/plan accept
the per-role `--expected-<role>-index-hash`,
`--<role>-index-anchor`, and `--prev-<role>-index-anchor`
flags (current keeps the unprefixed names); per-role owed
(`external_before_index_anchor_owed`, ...) discharges only on
that role's declared match. Declared match is never proven
external keeping — `anchored` stays `false`,
`externality: declared_not_proven`, owed becomes
`external_anchor_provenance_owed` (plus
`external_chain_head_owed` in spirit: a fork is undetectable
without the externally kept head), because a presenter can
compute the hash from a forged index. Mismatch, malformed,
disagreement, or anchor-without-index block inside the
verdict by name, never stderr-after-emit. The delivery
receipt binds a closed per-role anchor summary and the watch
cascade extracts it (forged `anchored: true` inconsistent;
exact→prefix or lost declared match events as anchor
regression, never deduped silence). `anchored: true`
requires verifiable external proof, now built
(`terminal_external_proof.py`, pure-stdlib offline):
an RFC 3161 TimeStampToken whose messageImprint is
SHA-256 over the domain-separated anchor_hash
(`terminal_index_anchor.py imprint`), signed by a
sole-critical-EKU timeStamping leaf chaining to an
operator-pinned root fingerprint, or an RFC 6962
inclusion proof + signed tree head under an
operator-pinned log key (pin = SHA-256 of SPKI).
Pins are operator configuration, never proof data;
unpinned or invalid proof blocks by name and never
falls back to declared match. `proven_at`
(genTime+accuracy, or STH time) is the only trusted
time; `anchored_at` stays self-declared. Revocation
and consistency evidence ride in the proof JSON and
are judged offline: `revocation_crls_b64` CRLs are
checked for every non-root chain certificate at
genTime (revoked-at-genTime, delta, wrong-signer,
AKI/number-missing, and supplied-but-incomplete
coverage all block by name; the operator may require
CRLs with `rfc3161_revocation_required` in trust),
and a `consistency` RFC 6962 proof against a prior
signed tree head is verified for both roots (the
operator may pin that head with
`transparency_prior_sth` or require consistency with
`transparency_consistency_required`). Withheld newer
CRLs and split-view against an unpinned prior head
remain owed by name (`..._revocation_freshness_owed`,
`..._log_consistency_unpinned_owed`); absent evidence
keeps the original unchecked/consistency owed. An
archival CRL sequence claim (`revocation_crl_archive`)
is judged strictly (consecutive numbers, covering
CRL at genTime, path-serial entry persistence --
scope named `path_certificates`, future/scope/gap/
disappeared/mutated entries block) and freshness
discharges only against operator-pinned archival
heads (`rfc3161_crl_archive_pins`: AKI, issuer-name
hash, number, thisUpdate, tbs hash;
`rfc3161_crl_freshness_required` makes pins
mandatory; a tail beyond the pin is judged but
`revocation_checked_as_of` stays at the pin).
Presenter-only sequence evidence keeps freshness
owed. A whole-CRL claim
(`{"sequence": true, "whole_crl": true}`, or trust
`rfc3161_crl_whole_required` forcing it) judges entry
monotonicity for every serial -- disappearance
(certificateHold release excepted), mutation beyond
legitimate hold/invalidity/reason transitions,
backdated or future additions, and IDP partition
splices block -- under strict-no-pruning scope
(`whole_crl_entries_strict_no_pruning`: expiry pruning
blocks too, so whole scope is only claimable over
entry-retaining sequences), with judged bounds per
issuer in `revocation_archive_bounds`. A pruning CA
may instead claim `expired_certs_on_crl_pruning`
(with `whole_crl`) under operator opt-in
`rfc3161_crl_expired_pruning_allowed`: every CRL
must carry expiredCertsOnCRL (2.5.29.60, a
low-water mark -- entries expired before it may be
pruned), gates monotonic and not future;
disappearance is excused only when the gate
advanced, for the path certificate only when its
known expiry precedes the gate, and pruned entries
may never reappear. Scope
`whole_crl_entries_expired_certs_on_crl_gated` is
strictly weaker than strict: for non-path serials
the excuse rests on the CA-signed scope assertion,
and the verdict owes
`..._revocation_expired_pruning_assertion_owed`.
That assertion is bound: an assertion hash covers
the exact judged CRLs (numbers, this/next updates,
gates, tbs hashes, entry counts, IDP/coverage) and
the exact pruned-entry transitions excused (serials
only inside the hash; bounds expose hash +
`pruned_count` only under operator assertion
trust, so gated-unpinned verdicts are unchanged).
Only operator pins
(`rfc3161_crl_expired_pruning_assertion_pins`: AKI,
issuer-name hash, pinned interval/thisUpdates/
gates, IDP hash, assertion hash, minted by
`crl_expired_pruning_assertion_pin` from CRLs the
operator fetched themselves -- never presenter
data; `rfc3161_crl_expired_pruning_assertion_
required` makes pins mandatory) exactly matching
every issuer assertion discharge the assertion
owed (`revocation_expired_pruning_assertion_
status: checked_pinned`). A sequence extending
beyond a pin with a matching pinned subinterval
verifies but keeps the owed
(`checked_unpinned_beyond_pin`); not covering a
pin, a differing covered subinterval,
missing/unmatched pins, a pin without pruning
opt-in, and a pin conflicting with strict
whole-required block by name. Pinning proves the
presented sequence is the operator-archived
sequence over exactly the pinned interval with
exactly the pinned pruned set; it never proves a
pruned serial was expired and never upgrades
gated scope to strict -- a strict-requiring
consumer checks scope, not `owed` alone. An
operator `rfc3161_crl_whole_required` stays
strict; a presenter claim never downgrades it. Gossip heads
(`gossip_sths`, log-signed only) are
cross-checked against the presented head: same size
with a different root blocks as
`external_proof_log_split_view_detected`, smaller/
larger heads need consistency paths in the correct
direction, and split-view discharges only when the
operator pins the presented head itself
(`transparency_gossip_pin`;
`transparency_gossip_required` makes gossip
mandatory), or by a witness quorum:
`witness_cosignatures` from distinct operator-pinned
witness keys (`transparency_witness_pins` +
`transparency_witness_quorum`, quorum must intersect
-- more than half the pins;
`transparency_witness_required` makes it mandatory)
cosigning the exact presented head under a
domain-separated payload binding log_id and
witness_id. Presenter witness labels, the log key
itself, same key under two ids, below-quorum, and
cosigned forks never discharge (fork blocks as split
view detected); quorum discharge assumes pinned
witnesses are honest, consistency-checking, and
non-colluding, and clears only split-view owed.
Witness cosignatures may carry a prior head +
consistency path bound into a v2 payload
(`prior_tree_size`/`prior_root_hash`/
`prior_sth_timestamp_ms`/`consistency_path`,
all-or-none); a quorum of such carriers
(`checked_quorum_consistency`,
`transparency_witness_consistency_required` makes
it mandatory) proves append-only from each
witness's own prior head -- consistency owed stays
named unpinned unless every carrier prior matches
`transparency_prior_sth`.
Trust is shared across kinds/roles; other-kind
mandate keys are ignored in a verdict, so consumers
check kind + owed. A pinned prior head now keeps
`..._log_split_view_owed` (fork after the pin;
deliberate verdict change for that lane). Consumers
gate on `owed`/status, never `verified` alone. Per-role proofs thread through
continuity/health/alert/delivery (and the retention
audit's before/retention slots) as
`--<role>-index-external-proof` plus one shared
operator `--external-trust`; trust supplied with no
proof blocks by name, the same proof presented for
two roles blocks as aliasing, and historical
retention receipts recompute proof-free (proof is
judged at the continuity layer). `proven_at` is the
deadline clock: a before anchor proven only after
the plan, an audit anchor proven only after the
audit, or a bound audit/retention anchor proven
before the document it binds blocks by name
(`*_proven_after_*` / `*_proven_before_*`) and
demotes the verdict (`anchored: false`, externality
back to declared) even when declared `anchored_at`
looks timely. Alert/delivery summaries carry
`anchored: true` only with proven
externality/proven_at/anchor_hash/trust_pin riding
along; the watch cascade validates that closed
shape and events anchored loss, anchor_hash change,
or proven_at moving later as proof regression,
never deduped silence.
Receipts minted before per-role anchors that carry a
before/audit index or a current anchor recompute with the
new per-role owed/shape and verify inconsistent against
the stored body — remint owed, named here rather than
silently excused; no-anchor, no-chain receipts remain
legacy-exact. Likewise, receipts minted before retention
binding that embedded a retention-anchor verdict, or that
are presented with unbound /2 audit/retention anchors
where a plan/audit is in play, block or verify
inconsistent by name — remint the bound /3 anchors in
the order above; audit receipts minted without a
retention anchor (the bound workflow) stay exact through
continuity.
