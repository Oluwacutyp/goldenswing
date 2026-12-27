# Terminal health alert / escalation decision

The health scorecard grades one instant. This layer decides
how loud that grade should be given the run of grades before
it: record only, notify, escalate, or page — and whether the
condition is a duplicate inside its renotify window or an
acknowledged condition that should not re-notify yet.

It decides; it never sends. There is no transport, webhook,
mail, delete, rotate, or rewrite mode and no such flag. Every
receipt carries `sent: false` and `external_send: false`, and
names `owner_transport_to_send_decision` as owed whenever an
owner action is decided. A decision to page is a decision,
not a page.

## Trust, stated exactly

- The **current** (last) health receipt is
  recomputation-verified against the bundles presented. The
  grade, score, weakest components, and condition fingerprint
  that drive the decision come from the recomputation, never
  from the claim. A tampered or re-hashed current receipt is
  inconsistent and pages: evidence forgery is the loudest
  condition there is.
- **Prior** health receipts are historical; the bundles and
  index as they stood at each prior `scored_at` are not
  presented, so priors are consumed as hash-bound declared
  history (`history.trust:
  hash_bound_declared_not_recomputed`): schema, closed
  vocabularies, hash, chronology, duplicate hashes, and
  deleted/sent/live/promotion claims are checked, and an
  invalid prior is named inconsistent and excluded from every
  count. History can only escalate — persistence and score
  drop raise the level — and can never lower the level below
  what the recomputed current grade alone demands. A forged
  healthy prior cannot silence a critical present.
- A **prior alert** receipt and **acknowledgements** are
  declared, hash/field-checked inputs. They can suppress
  *re-notification* inside the renotify window or an
  unexpired ack, but they never change severity or escalation
  level, an ack never suppresses a page unless
  `ack_can_suppress_page` is explicitly set, and a level
  increase breaks through both. Acknowledgements carry only
  an opaque `actor_digest` (64 hex); raw actor strings are
  refused, ack duration is bounded by `ack_max_seconds`, and
  the owner transport that eventually sends must authenticate
  who acked.

## Closed vocabularies and levels

- `status`: `complete` / `blocked` / `inconsistent`.
  `ok` means the evidence is complete, not that nothing is
  wrong: a complete decision can still page.
- `severity`: `none` / `info` / `warning` / `critical`.
- `escalation_level`: 0..3.
- `action`: `no_action` / `record_recovery` /
  `notify_owner` / `escalate_owner` / `page_owner` /
  `suppressed_duplicate` / `acknowledged_suppressed`.

| Current (recomputed) | Level | Escalates when |
| --- | --- | --- |
| healthy, complete | 0 `no_action` (`record_recovery`/info after a non-healthy prior) | — |
| degraded | 1 `notify_owner` | trailing degraded run ≥ `degraded_escalate_after` (default 3) → 2 |
| unknown | 2 `escalate_owner` | trailing unknown run ≥ `unknown_escalate_after` (default 2) → 3 |
| critical / blocked | 2 `escalate_owner` | trailing critical run ≥ `critical_escalate_after` (default 2) → 3 |
| inconsistent / tampered / invalid declared input | 3 `page_owner` | — |

A score drop of at least `score_drop_escalate_bps` (default
2500) from the previous valid prior raises the level by one
(capped at 3) whenever the current grade is not healthy. A
current receipt older than `max_current_receipt_age_seconds`
(default 86400) is blocked, owes a `fresh_health_score`, and
escalates to at least level 2. `require_history` makes a
missing valid prior block by name. Every escalation names its
reason in `reasons`; trailing consecutive counts, persistent
weakest components, and the score delta are printed in
`history` beside the decision they produced.

## Evaluate / verify

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert.py evaluate \
    --health-receipt terminal-archive/health-1.json \
    --health-receipt terminal-archive/health-2.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --plan terminal-archive/retention-plan.json \
    --audit-receipt terminal-archive/retention-audit.json \
    --before-dir terminal-archive-before \
    --before-index terminal-archive-before/index.json \
    --continuity-receipt terminal-archive/continuity.json \
    --archive-verdict terminal-archive/archive-verdict.json \
    --prior-alert terminal-archive/alert.json \
    --ack terminal-archive/ack.json \
    --out terminal-archive/alert.json

python scripts/terminal_health_alert.py verify \
    --receipt terminal-archive/alert.json \
    --health-receipt terminal-archive/health-2.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json
```

Health receipts are oldest-to-latest; the last is the current
receipt. The decision receipt is hash-bound (`alert_hash`);
`verify` recomputes at `decided_at` and compares field by
field. A forged downgrade of severity, level, or action, a
forged suppression, and deleted/sent/live/promotion claims
are inconsistent by name. An authentic blocked, inconsistent,
or paging decision verifies as exactly that.

Exit 0 = no owner action required (`no_action`, recovery,
suppressed duplicate/ack; verified likewise); exit 3 = owner
action decided (notify/escalate/page) or blocked/inconsistent;
exit 2 = usage/unreadable input. Inputs are size-capped,
regular-file, no-follow where supported; duplicate JSON keys
and NaN/Infinity are refused; the identity key is read from
the named environment variable, never argv (abbreviated flags
are refused, so `--identity-key` cannot smuggle a key). A retired key for verify-old bundles is read from
`--prev-identity-key-env` (default
`GS_TERMINAL_PREV_IDENTITY_KEY`), never argv, and
dual-signed rotation proofs are repeatable
`--rebind-proof <path>` JSON inputs; retired keys
verify only, never sign or mint.

## Honesty bound

Unkeyed hashes and self-declared source mean a forged
live-shaped archive + plan + prune + rebuilt index + audit +
continuity + archive verdict + health chain can grade healthy
and decide `no_action` — tested explicitly. This proves
decision consistency over the evidence presented, never
capture authenticity, never that anyone was notified, and
never that a capture will happen next. `live_allowed` /
`promotion_authorized` are always False. Live proof remains
the host run: demo capture and verify on the Windows
terminal, bundles kept/archived on cadence, a real plan →
owner prune → audit cycle, continuity and health over that
living chain, then alert decisions over its real grade
history, delivered by an owner-authenticated transport.


## Carried pattern fixes (onto fixed predecessor)

Receipts carry `claim_scope:
consistency_only_not_capture_authenticity` and
`capture_authenticity_proven: false`; a predecessor or own
receipt claiming otherwise verifies inconsistent by name.
The CLI refuses deeply nested / huge-integer / duplicate-key
JSON by name without echo, bounds integer flags without
echoing unbounded values, refuses `--out` resolving to any
input, a symlinked `--out`, or existing non-report evidence,
and writes via a unique O_EXCL temp file so a planted
predictable `.tmp` symlink is never followed. Named owed
(external anchor, private storage, host capture/transport)
still degrades/blocks rather than reading silently healthy;
fixture is not live and invariants remain false.
