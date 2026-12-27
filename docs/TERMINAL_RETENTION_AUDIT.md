# Terminal snapshot retention audit

The retention planner names protected / keep / prune_candidate
bundles and deletes nothing; the owner deletes the named
candidates personally and rebuilds the archive index. This
layer audits that second half: did what actually left the
archive match the plan exactly, did the protected anchors and
legal holds survive, was the index really rebuilt over the
remaining set, and does demo-first chronology still hold?

The audit is read-only. There is no delete, rotate, or rewrite
mode and no such flag, and no code path that removes or edits
a bundle, index, or plan. Every receipt carries
`deleted: false` — the audit deleted nothing; the observed
pruned set is reported separately as hashes.

## Audit

Keep a copy of the archive as it was when the plan was made
(the *before* set, with the exact index the plan was made
against), then, after executing the plan and rebuilding the
index:

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_retention_audit.py audit \
    --plan terminal-archive/retention-plan.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --current-dir terminal-archive \
    --current-index terminal-archive/index.json \
    --out terminal-archive/retention-audit.json
```

`--before-bundle` / `--current-bundle` (repeatable) may be
used instead of the directories. `--before-index` must be the
exact index the plan was made against; without it, a plan that
used an index cannot be recomputed and the audit blocks
(`before_index_missing_plan_recompute_owed`) rather than
guessing. Policy flags (`--max-age-seconds`,
`--keep-minimum-per-environment`,
`--keep-minimum-per-proof-level`, `--legal-hold`) default to
the plan's declared policy; supplying a different policy
surfaces as a plan mismatch. The identity key is read from the
named environment variable (`--identity-key-env`, default
`GS_TERMINAL_IDENTITY_KEY`), never argv.

## What is checked

- **Plan re-verification.** The plan is recomputed from the
  before bundles, before index, and policy at its own
  `planned_at` and compared field by field. A re-hashed plan
  that reclassifies a protected bundle, promotes a candidate
  to actionable, or claims deletion / live / promotion is
  inconsistent by name.
- **Pruned set matches the plan exactly.** The observed pruned
  set is the multiset difference before-minus-current by
  bundle hash. Phases are named, never blurred:
  - `not_executed` — every candidate still present; blocked,
    `owner_execution_owed` + `index_rebuild_owed_after_prune`.
  - `partially_executed` — a proper subset pruned; blocked
    with the fraction (`prune_partially_executed:1/2`).
  - `executed_exact` — pruned set equals the candidate set.
  - `no_candidates` — the plan named nothing and nothing left.
  Pruning beyond the candidate set is inconsistent by hash:
  `protected_bundle_missing:<hash>`,
  `keep_bundle_missing:<hash>`,
  `legal_hold_missing:<hash>`,
  `unplanned_bundle_missing:<hash>`. Pruning candidates that
  were never actionable (a blocked plan) is inconsistent
  (`prune_executed_without_actionable_plan`) even when the set
  matches. Bundles added since the plan block by hash
  (`unexpected_bundle_added_since_plan:<hash>`,
  `new_retention_plan_owed`).
- **Protected anchors present.** Every protected and keep
  entry, the first complete live demo, the first real live
  bundle, and every legal hold must be in the current set. A
  missing first demo while a first real bundle remains is
  named `demo_first_chronology_broken_post_prune`, not merely
  a missing file.
- **Index rebuild verified, not assumed.** After an exact
  prune the current index must be present, must agree exactly
  with the remaining bundles, and must not predate the plan —
  an index created before the plan cannot be the rebuild the
  plan owed (`index_rebuild_predates_plan`, blocked). A
  missing rebuilt index blocks
  (`index_rebuild_owed_after_prune`); a stale or disagreeing
  one is inconsistent.
- **Remaining set re-audited.** The current archive is
  re-verified at capture, compared with the plan's simulated
  after-prune set, and demo-first chronology post-prune must
  match the simulation.

Verdicts keep the lane's three values — `complete`,
`blocked`, `inconsistent` — and are never blurred: an exact
prune under a blocked plan is inconsistent, a partial prune
is blocked, and only an exact (or empty) prune under an
authentic complete plan, with anchors, holds, chronology,
and a verified rebuilt index, audits complete.

## Verify a receipt

```bash
python scripts/terminal_retention_audit.py verify \
    --receipt terminal-archive/retention-audit.json \
    --plan terminal-archive/retention-plan.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --current-dir terminal-archive \
    --current-index terminal-archive/index.json
```

The receipt is hash-bound (`audit_hash`) and recomputed from
the same inputs at its own `audited_at`, compared field by
field. A re-hashed forgery promoting a blocked receipt to
complete (`audit_status_promoted_to_complete_over_blocked`),
claiming an exact execution that did not happen
(`audit_phase_forged:...`), claiming a verified index rebuild
(`index_rebuild_claim_forged`), or claiming deleted / live /
promotion is inconsistent by name. An authentic blocked or
inconsistent receipt verifies as exactly that.

Exit codes: `0` audit complete / receipt verified complete,
`3` blocked or inconsistent, `2` usage or unreadable input.
Inputs are size-capped, regular-file, no-follow where
supported; duplicate JSON keys and NaN/Infinity are refused.

## Honesty bound

Unkeyed hashes and a self-declared `source` mean a hand-forged
archive, plan, prune, and rebuilt index can audit *complete*
without ever touching a terminal — tested explicitly. This
proves consistency at capture, chronology, continuity, index
agreement, policy selection, and that the observed prune
matches the named plan; never capture authenticity, and never
that the owner personally performed the deletion.
`live_allowed` / `promotion_authorized` are always `false`.
Live proof remains the host run itself, demo first, bundles
kept and archived.

## Input / output hardening

Garbage JSON — deeply nested arrays, integers past the
conversion digit limit — is named `malformed_json` exit 2,
never a traceback. `--out` resolving to any input (plan,
before/current bundle or index, receipt, or an existing file
inside `--before-dir`/`--current-dir`), to a symlink, or to
any existing file that is not a prior report of this tool is
refused (`out_resolves_to_input` / `out_is_symlink` /
`out_resolves_to_existing_non_report`, exit 2) before loading,
with the evidence byte-identical after; output is written via
a unique O_EXCL temp file in the destination directory, so a
planted predictable `<out>.tmp` symlink is never followed.
Duplicate-key errors never echo caller key names; output JSON
refuses non-finite values (`allow_nan=False`).

## Carried predecessor schemas (#15-#18)

Bundles are the bound receipt/manifest pair (manifest
`producer_receipt_hash`; receipt `manifest_hash` /
`manifest_binding_hash` / `receipt_binding_hmac`; identity
key at least 32 bytes), and each index binds its entries to
`bundle_path` plus login/server HMACs under the current
`honesty_bound`. The audit threads the actual before/current
labels (archive-relative, recursively, or
`external:<basename>`) through `before_bundle_paths` /
`current_bundle_paths` into plan recomputation and the
current-archive audit, so a renamed or swapped bundle
mismatches its index by name. Demo proof expiry/binding
terms carry through unchanged: `--max-demo-age-seconds`
(archive default 7 days) and `--allow-demo-identity-change`
for a declared demo/real account change. Re-running over a
prior audit receipt inside `--current-dir` is allowed;
bundles and indexes there remain refused `--out` inputs.
