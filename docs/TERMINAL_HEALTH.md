# Terminal health scorecard

The archive audit checks a kept set of bundles, the retention
planner names what may leave, the retention audit checks an
observed prune matched its plan, and the continuity monitor
measures cadence, staleness, drift, demo-to-real chronology,
and retention-chain coherence against the present. This layer
is the scorecard an owner reads first: it consumes the
continuity receipt, the archive verdict, and the
retention-audit receipt, recomputes every one of them from the
bundles actually presented, and grades six named components in
one closed vocabulary.

The scorecard is read-only and send-free. There is no delete,
rotate, rewrite, or send mode and no such flag. Every receipt
carries `deleted: false`, `sent: false`, and
`external_send: false`.

## Closed vocabularies

- `status`: `complete` / `blocked` / `inconsistent` — the
  evidence verdict, as in every predecessor organ.
- `health_grade` and every component `grade`: `healthy` /
  `degraded` / `critical` / `unknown`. No other grade exists;
  a receipt claiming one outside the vocabulary verifies
  inconsistent by name.

`ok` means the evidence is complete; it does not mean
healthy. A complete-but-late stream grades `degraded` with
`ok: true`. `healthy` requires every component known and
healthy *and no named owed item outstanding*: an unsupplied
retention chain, a single capture with no inter-capture gap
to score, or a complete chain still owing an external index
anchor / private snapshot storage / host live capture grades
`degraded` by named owed (`owed:<item>` warnings) rather than
silently healthy. Every receipt carries `claim_scope:
consistency_only_not_capture_authenticity` and
`capture_authenticity_proven: false`. Blocked or
inconsistent evidence grades `critical`, except that no timed
capture at all grades `unknown` — there is nothing to grade.

## Score

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health.py score \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json \
    --audit-receipt terminal-archive/retention-audit.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --audit-index terminal-archive-audit-time-index.json \
    --continuity-receipt terminal-archive/continuity.json \
    --archive-verdict terminal-archive/archive-verdict.json \
    --require-retention-chain \
    --require-continuity-receipt --require-archive-verdict \
    --out terminal-archive/health.json
```

`--current-bundle` / `--before-bundle` (repeatable) may be used
instead of the directories. Policy flags are the continuity
policy (`--expected-cadence-seconds`, `--max-gap-seconds`,
`--stale-after-seconds`, `--expected-symbol`,
`--expected-symbol-digits` + `--expected-symbol-point`,
`--require-live-demo`, `--require-retention-chain`,
`--allow-symbol-variant-change`, `--no-require-index`) plus
`--require-continuity-receipt` and `--require-archive-verdict`.
The identity key is read from the named environment variable
(`--identity-key-env`, default `GS_TERMINAL_IDENTITY_KEY`),
never argv. A retired key for verify-old bundles is read from
`--prev-identity-key-env` (default
`GS_TERMINAL_PREV_IDENTITY_KEY`), never argv, and
dual-signed rotation proofs are repeatable
`--rebind-proof <path>` JSON inputs; retired keys
verify only, never sign or mint. An incoherent policy is a usage error (exit 2),
never silently adjusted. Every policy seconds bound
(cadence, max gap, stale-after) is capped at
`MAX_POLICY_SECONDS` (five leap years); an over-cap bound is
refused by name (`policy_<name>_exceeds_max_seconds`) instead
of overflowing downstream time arithmetic, and a forged
receipt carrying one verifies inconsistent
(`receipt_policy_invalid:...`), never crashes verify.

## Consumed verdicts are recomputed, never trusted

- **Continuity receipt / archive verdict.** Always recomputed
  from the bundles at the scored instant. A supplied verdict
  is consumed only if it equals that recomputation field for
  field: the scorecard is a snapshot at one instant, so a
  stale verdict (another `monitored_at` / `audited_at`) or a
  forged one mismatches by name
  (`continuity_receipt_mismatch_recomputed_at_scored_at`,
  `archive_verdict_mismatch_recomputed_at_scored_at`) instead
  of being averaged in. Generate both verdicts at the instant
  you score, or omit them and let the scorecard recompute.
  With the `--require-*` flags, a missing verdict blocks by
  name. Deleted / sent / external-send / live / promotion
  claims, an upgraded `claim_scope`, or
  `capture_authenticity_proven: true` inside a supplied
  verdict are inconsistent by name. Directory bundles are
  walked recursively and labelled by archive-relative path
  (explicit bundles outside as `external:<basename>`), the
  labels the index binds; the identity key must be at least
  32 bytes.
- **Retention-audit receipt.** Historical, so consumed the
  way continuity consumes it: recomputed over its audit-time
  subset when the before archive and audit-time index are
  supplied, remaining set checked against the present, missing
  recomputation inputs blocked by name. The scorecard reports
  `consumed_verdicts.retention_audit.agrees: true` only when
  that recomputation verifies complete.

## Components: scores named, not invented

Every component carries `grade`, `score_bps` (0–10000, or
`null` when unknown), a `score_basis` string naming the exact
formula, and a `basis` object with the counted inputs. There
are no weights anywhere: the overall `score_bps` is the
minimum known component score, with `weakest_components`
named.

| Component | Score basis | Degraded | Critical |
|---|---|---|---|
| `archive_integrity` | `complete_at_capture*10000//bundles` (0 if archive inconsistent) | named owed outstanding (anchor / private storage / host capture) | archive blocked/inconsistent |
| `cadence` | `(gaps_ok+gaps_explained_by_retention_prune)*10000//gaps` | late or prune-explained gap | exceeded gap |
| `staleness` | 10000 fresh; `10000*(stale_after-age)//(stale_after-cadence)` late; 0 stale | late past cadence | stale past `stale_after_seconds` |
| `identity_drift` | named checks passed `*10000//6` (login stable, server stable, symbol base stable, symbol variant unchanged, terminal build no downgrade, terminal build known on all bundles) | variant change explicitly allowed; terminal-build downgrade or unknown build (upgrade-only stays healthy, transition named in basis/warnings) | login/server/base drift, variant drift not allowed, or quoting-spec drift/unknown/mismatch (`archive:symbol_spec_*`, hard drift; the 6-check score does not include spec, the critical grade overrides it) |
| `demo_real_chronology` | named checks passed `*10000//4` (demo-first satisfied or not required, no proof downgrade, live demo present when required/real, demo bound and unexpired) | proof downgrade, or required live demo missing | real without strictly earlier complete live demo |
| `retention_chain` | named checks passed `*10000//6` (plan present, audit present, plan/audit hash agree, remaining all present, audit recompute verified complete, audit status complete) | — | any check failing, or required chain absent |

Unknown components (no bundles, no gaps, no timed capture, no
retention chain supplied) score `null` with the reason in
`score_basis`; they are excluded from the minimum but keep
the overall grade from `healthy`.

## Verify

```bash
python scripts/terminal_health.py verify \
    --receipt terminal-archive/health.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json \
    --audit-receipt terminal-archive/retention-audit.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --audit-index terminal-archive-audit-time-index.json \
    --continuity-receipt terminal-archive/continuity.json \
    --archive-verdict terminal-archive/archive-verdict.json
```

Verification recomputes the scorecard at its own `scored_at`
and compares field by field. Policy flags default to the
receipt's declared policy; supplying a different policy
surfaces as a mismatch. A re-hashed promotion to complete, a
forged `healthy` grade, an inflated score, a forged
consumed-verdict agreement, a grade/component outside the
closed vocabularies, and deleted/sent/live/promotion claims
are inconsistent by name. An authentic blocked, inconsistent,
or degraded receipt verifies as exactly that — authentic, not
healthy.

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
A new score consuming a legacy continuity
receipt blocks the same way (`continuity_receipt_remint_owed`,
`agrees: false`), and an alert over a legacy current health
receipt is never a quiet level 0
(`health_receipt_remint_owed`).

Receipts minted before terminal build joined the
`identity_drift` checks carry the exact 4-check component
shape (no `terminal_build` basis, `//4` score, upgrade
warnings degraded the overall grade) and a continuity hash
from before continuity named per-environment build
downgrades/unknown/latest-known/latest-bundle/environmentless.
Those verify **blocked** named
`receipt_legacy_health_identity_drift_unbound` -- never
complete, never tamper for the old shape alone; every field
must match the reconstructed old shape, excusing only the
embedded continuity hash and consumed continuity recomputed
hash. The verdict grade/score are always the recomputed
current values, so a legacy drift-healthy/full-marks receipt
over a build downgrade reads degraded at the current score,
never current healthy. Re-mint from the bundles to clear it;
an alert over one is never quiet and never ack/dedupe
suppressed (`health_receipt_remint_owed`), and delivery
names the class with `receipt_remint_owed`. A supplied
pre-growth continuity receipt (exact old identity shape)
blocks the same way named
`receipt_legacy_continuity_identity_unbound` in continuity
verify, in a fresh health score consuming it
(`continuity_receipt_remint_owed`, `agrees: false`), and
when supplied alongside its mint-time legacy health
receipt. Excused continuity hashes must cohere (embedded
== consumed recomputed == supplied when present). The
verify verdict carries no `owed` field (legacy-policy
precedent): remint is named by the blocked finding here
and as owed downstream in alert/delivery. Legacy-shape
alert priors are historical -- no remint owed -- but
crossing the drift-rule boundary breaks persistence,
nulls the score delta, and never reads as recovery.

Exit codes: `0` evidence complete / receipt verified complete
(the grade may still be `degraded` — read it), `3` blocked or
inconsistent, `2` usage or unreadable input. Inputs are
size-capped (5 MB), regular-file, no-follow where supported;
duplicate JSON keys (key never echoed) and NaN/Infinity are
refused, as are deeply nested JSON and integers beyond the
conversion digit limit — named `malformed_json` exit 2, never
a traceback; policy flag values are bounded without echo.
Plan, audit receipt, indexes, continuity receipt, archive
verdict, receipt, and `--out` inside a bundle directory are
excluded from the bundle set. `--out` resolving to any input
(bundle, index, plan, receipt, or verdict, by resolved path
or same file), to a symlink, or to an existing file that is
not a prior report of this tool is refused by name
(`out_resolves_to_input` / `out_is_symlink` /
`out_resolves_to_existing_non_report`, exit 2) so the
read-only scorecard cannot destroy its own evidence; the
output itself is written through a unique O_EXCL temp file
in the destination directory with fsync, so a pre-planted
predictable `<out>.tmp` symlink is never followed.

## Honesty bound

Hashes are unkeyed and `source` is self-declared, so a
hand-forged archive, retention plan, prune, rebuilt index,
audit receipt, continuity receipt, and archive verdict of
live-shaped bundles can score *complete* at full marks
without ever touching a terminal — tested explicitly, and
named owed still degrades the grade. This proves consistency at
capture, chronology, continuity, cadence, identity-drift
location, and retention-chain coherence only, never capture
authenticity and never that a capture will happen next. Live
proof remains the host run itself, demo first, bundles kept,
captures continuing on cadence.
`live_allowed` / `promotion_authorized` are always `false`.
