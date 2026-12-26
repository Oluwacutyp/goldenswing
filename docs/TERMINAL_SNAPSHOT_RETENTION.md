# Terminal snapshot archive retention

PR #17 audits the kept archive and names retention bounds when
exceeded. This layer plans what may eventually be pruned — and
only plans. There is no delete mode, no delete flag, and no
code path that removes a bundle: every plan and every entry
carries `deleted: false`, execution is refused by the planner,
and the named owner action is the only route from plan to
pruned archive.

## Plan

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_snapshot_retention.py plan \
    --archive-dir terminal-archive \
    --index terminal-archive/index.json \
    --max-age-seconds 7776000 \
    --keep-minimum-per-environment 2 \
    --keep-minimum-per-proof-level 2 \
    --legal-hold <bundle_hash> \
    --out terminal-archive/retention-plan.json
```

The policy is declared by the caller and strictly validated:
`--max-age-seconds` is required, keep-minimums default to 1,
legal holds are bundle hashes, and unknown keys, booleans, or
non-positive integers are refused (exit 2) rather than guessed.

Each bundle is classified with named reasons:

- **`protected`** — the first complete live demo, the first
  real live bundle, the latest bundle per environment, any
  inconsistent bundle (evidence of tampering is retained,
  never tidied away), caller-declared legal holds, the
  keep-minimum newest per environment and per proof level,
  and anything within `--max-age-seconds` (future-dated or
  unparseable captures included).
- **`keep`** — honestly blocked or unclassifiable bundles.
  Owner review, not a prune candidate.
- **`prune_candidate`** — old, complete at capture, and no
  protection applies. A duplicate copy is named as such.

## The index gate

A candidate is **actionable** only when the supplied archive
index agrees exactly with the bundles and the archive audit is
complete. A missing index (`index_missing_candidates_not_actionable`),
a mismatched index, or a blocked/inconsistent archive leaves
candidates named but not actionable and the plan
blocked/inconsistent. A legal hold naming a hash that is not
in the archive also blocks by name — the hold may already
have been lost, and that is the owner's to resolve first.

## After-prune consequences, simulated first

The plan re-audits the remaining set at capture before anyone
acts: `after_prune.simulated_audit` carries that verdict,
`demo_first_chronology_preserved` proves the first complete
live demo and first real live bundle survive with the
demo-first gate intact, and `continuity_anchors` records the
first/latest remaining bundle per environment. If pruning the
named candidates would break a complete archive, actionability
is withdrawn. The owed owner actions are stated in the plan:
delete the named candidate bundles personally, rebuild the
archive index, and re-audit against the rebuilt index
(`index_rebuild_owed_after_prune`, `owner_execution_owed`).

## Verify a plan

```bash
python scripts/terminal_snapshot_retention.py verify \
    --archive-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json
```

Verification recomputes the plan from the bundles, index, and
policy at the plan's own `planned_at` and compares it field by
field. A re-hashed forgery that reclassifies a protected
bundle (`protected_entry_reclassified`), promotes a candidate
to actionable, or claims deletion, live, or promotion is
inconsistent by name. A matching but blocked plan verifies
blocked — authentic, not actionable.

Exit codes: 0 plan complete / verified complete, 3 blocked or
inconsistent, 2 usage/unreadable input. Inputs are
size-capped, regular-file, no-follow; duplicate JSON keys and
NaN/Infinity are refused. The plan contains hashes and
verdicts only, never raw snapshot, login, or server.

## Honesty bound

Hashes are unkeyed and `source` is self-declared, so a
hand-forged archive of live-shaped bundles can plan complete
without ever touching a terminal. That is tested explicitly.
The planner proves consistency at capture, chronology,
continuity, index agreement, and that the named candidates are
the ones the declared policy selects — never capture
authenticity. `live_allowed` and `promotion_authorized` are
always False. Live proof remains the host run itself: demo
first, on the Windows terminal, bundles kept and archived.
