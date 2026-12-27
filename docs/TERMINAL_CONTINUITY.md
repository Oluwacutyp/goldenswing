# Terminal continuity monitor

The archive audit checks a kept set of bundles, the retention
planner names what may leave, and the retention audit checks an
observed prune matched its plan. This layer answers the ongoing
question between captures: is capture still happening on
cadence, has it gone stale, did the account / server / symbol
identity drift, does demo-before-real chronology still hold as
new bundles land, and does the retention chain still cohere
with the archive as it exists now?

The monitor is read-only and send-free. There is no delete,
rotate, rewrite, or send mode and no such flag. Every receipt
carries `deleted: false`, and the alert plan is a local digest
only: `digest_only: true`, `external_send: false`,
`sent: false`. The monitor composes the digest; delivering it
is the owner's separate, explicit act.

## Monitor

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_continuity.py monitor \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json \
    --audit-receipt terminal-archive/retention-audit.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --audit-index terminal-archive-audit-time-index.json \
    --expected-cadence-seconds 86400 \
    --max-gap-seconds 172800 \
    --stale-after-seconds 172800 \
    --require-retention-chain \
    --out terminal-archive/continuity.json
```

`--current-bundle` / `--before-bundle` (repeatable) may be used
instead of the directories. Directory bundles are walked
recursively and labelled by archive-relative path (explicit
bundles outside the directory as `external:<basename>`),
exactly the labels the archive index binds per entry; a
renamed/swapped bundle mismatches its index by name
(`index_entry_<n>_bundle_path_mismatch`). The identity key
must be at least 32 bytes; shorter keys block by name. `--index` is the current archive
index. `--audit-index` is the index as it stood when the
retention audit ran; it may be omitted only when no capture has
been added since that audit, so the current index is the audit
index. `--before-dir` / `--before-index` are the exact archive
and index the retention plan was made against. The identity key
is read from the named environment variable
(`--identity-key-env`, default `GS_TERMINAL_IDENTITY_KEY`),
never argv. A retired key for verify-old bundles is read from
`--prev-identity-key-env` (default
`GS_TERMINAL_PREV_IDENTITY_KEY`), never argv, and
dual-signed rotation proofs are repeatable
`--rebind-proof <path>` JSON inputs; retired keys
verify only, never sign or mint.

Policy bounds are caller-declared and strictly validated:
`--expected-cadence-seconds`, `--max-gap-seconds` (must be at
least the expected cadence), `--stale-after-seconds`,
`--expected-symbol`, `--expected-symbol-digits` +
`--expected-symbol-point` (coherent pair), `--require-live-demo`,
`--require-retention-chain`, `--allow-symbol-variant-change`,
and `--no-require-index`. With no policy flags the documented
daily defaults apply (86400 / 172800 / 172800, index required).
An incoherent policy is a usage error (exit 2), never silently
adjusted.

## What is checked

- **Archive at capture.** The current archive is re-audited
  (each bundle at its own capture time, index agreement,
  duplicates, chronology inputs). Inconsistent or blocked
  archive findings surface prefixed `archive:`; the archive's
  unlocated identity/symbol/demo findings are superseded by the
  monitor's located versions below, not double-named.
- **Cadence and gaps.** Every inter-capture gap is classified
  `ok` (within 1.5x cadence), `late` (warning), or `exceeded`
  (above `--max-gap-seconds`; blocked, with an estimated
  missing-capture count). A gap above the maximum is
  `explained_by_retention_prune` instead of blocked only when
  a recomputation-verified retention audit proves the owner
  pruned captures inside it whose before-archive timestamps
  subdivide it into sub-gaps within the maximum. A partially
  explained gap stays blocked. The capture stream is not
  blamed for the owner's own retention, and retention is not
  used as a blanket excuse.
- **Staleness.** Age of the newest capture past the expected
  cadence is a `capture_late` warning; past
  `--stale-after-seconds` it blocks as `capture_stale` with
  `fresh_host_capture_owed`. The receipt names the next
  expected capture, the stale deadline, and overdue seconds.
- **Identity drift, located.** Per-environment login/server
  HMAC transitions and symbol base/variant transitions are
  named by entry sequence (`account_identity_drift:demo:
  entry_0->entry_1`). Raw login/server never appears; hashes
  and sequences only. A symbol variant change (`XAUUSD` to
  `XAUUSD.m`) blocks unless `--allow-symbol-variant-change`
  downgrades it to a warning.
- **Demo-to-real chronology continuity.** First complete live
  demo, first real live bundle, their delta, demo bundles
  before first real, and environment runs are reported, with
  the archive's demo re-verification scope, binding
  (`symbol+symbol_spec+server_hmac+login_hmac`), demo age, and maximum
  demo age. An expired, unbound, mismatched, or hash-only demo
  proof blocks by name (`archive:entry_<n>:demo_proof_*`); a
  hash alone is never demo proof. A real
  bundle with no strictly earlier complete live demo blocks as
  `demo_before_first_real_continuity_broken`. Proof level
  dropping below live after a complete live bundle is a
  warning, named by sequence.
- **Retention chain against the present.** Plan/audit hash and
  claim coherence (deleted / executed / live / promotion
  claims are inconsistent), audit `plan_hash` agreement,
  status/phase coherence. The audit's remaining set must still
  be present: a remaining bundle missing now is inconsistent
  (the archive shrank after the audit with no new plan).
  Captures added after the audit are counted as continuity
  progress; a bundle predating the audit but absent from its
  remaining set is inconsistent. The audit is recomputed over
  its audit-time subset when the before archive and audit-time
  index are supplied; missing recomputation inputs block by
  name (`retention_audit_recompute_owed_before_archive`,
  `retention_audit_recompute_owed_audit_index`) — a receipt is
  never trusted merely because it hashes correctly.
- **Digest-only alert plan.** Alerts carry severity
  (`info` / `warning` / `critical`), code, entry sequences, and
  seconds, sorted most-severe first, with `highest_severity`,
  next expected capture, and stale deadline. Nothing is sent.

## Verify

```bash
python scripts/terminal_continuity.py verify \
    --receipt terminal-archive/continuity.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json \
    --audit-receipt terminal-archive/retention-audit.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --audit-index terminal-archive-audit-time-index.json
```

Verification recomputes the receipt at its own `monitored_at`
and compares field by field. Policy flags default to the
receipt's declared policy; supplying a different policy
surfaces as a mismatch. A re-hashed promotion of a blocked
receipt to complete, a forged explained-gap claim, an
alert-sent claim, and deleted/live/promotion claims are
inconsistent by name. An authentic blocked or inconsistent
receipt verifies as exactly that — authentic, not complete.

Receipts minted before `allow_demo_identity_change` joined
the policy carry the exact old policy key set. Those verify
**blocked** named
`receipt_legacy_policy_allow_demo_identity_change_unbound`
-- never complete, never tamper for the missing key alone
(pre-key semantics had no waiver, so recompute under
`allow=false` is exact; a stripped-and-rehashed new receipt
lands in the same blocked class). Re-mint from the bundles
to clear it; declaring `--allow-demo-identity-change`
against a legacy receipt mismatches by name. Stored
alert/delivery/watch receipts minted from a legacy health
receipt predate this class and verify inconsistent by
mismatch -- re-mint the chain from the bundles, never
upgrade a stored receipt.

Exit codes: `0` continuity complete / receipt verified
complete, `3` blocked or inconsistent, `2` usage or unreadable
input. Inputs are size-capped (5 MB), regular-file, no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. Plan, audit receipt, indexes, receipt, and `--out`
inside a bundle directory are excluded from the bundle set.

## Honesty bound

Hashes are unkeyed and `source` is self-declared, so a
hand-forged archive, retention plan, prune, rebuilt index, and
audit receipt of live-shaped bundles can monitor *complete*
without ever touching a terminal — tested explicitly. Every
receipt carries `claim_scope:
consistency_only_not_capture_authenticity` and
`capture_authenticity_proven: false`; a re-hashed receipt
claiming otherwise verifies inconsistent by name. Named owed
items from the archive (`external_index_anchor_owed`,
`private_snapshot_storage_owed`, `host_live_capture_owed`)
are propagated, and `archive.index_anchor.anchored` is
`false` — the index `created_at` is self-declared. This
proves consistency at capture, chronology, continuity, cadence,
identity-drift location, and retention-chain coherence only,
never capture authenticity and never that a capture will happen
next. Live proof remains the host run itself, demo first,
bundles kept, captures continuing on cadence.
`live_allowed` / `promotion_authorized` are always `false`.

## Input / output hardening

Garbage JSON — deeply nested arrays, integers past the
conversion digit limit — is named `malformed_json` exit 2,
never a traceback. `--out` resolving to any input (bundle,
index, plan, audit receipt, before/audit index, receipt, or
an existing file inside `--current-dir`/`--before-dir`), to a
symlink, or to any existing file that is not a prior report of
this tool is refused (`out_resolves_to_input` /
`out_is_symlink` / `out_resolves_to_existing_non_report`,
exit 2) before loading, with the evidence byte-identical
after; output is written via a unique O_EXCL temp file in the
destination directory, so a planted predictable `<out>.tmp`
symlink is never followed. Duplicate-key and unknown-policy
errors name counts/paths only, never echo caller key names;
output JSON refuses non-finite values (`allow_nan=False`).

Every policy seconds bound (cadence / max gap / stale-after)
is capped at `MAX_POLICY_SECONDS = 158112000` (five leap
years); an over-cap bound is refused by name
(`policy_<name>_exceeds_max_seconds:158112000`, CLI exit 2)
instead of overflowing `timedelta` arithmetic, and a forged
receipt carrying such a policy verifies inconsistent
(`receipt_policy_invalid:...exceeds_max_seconds`), never
crashes. Deadlines past the representable datetime range are
`null`, not an `OverflowError`.
