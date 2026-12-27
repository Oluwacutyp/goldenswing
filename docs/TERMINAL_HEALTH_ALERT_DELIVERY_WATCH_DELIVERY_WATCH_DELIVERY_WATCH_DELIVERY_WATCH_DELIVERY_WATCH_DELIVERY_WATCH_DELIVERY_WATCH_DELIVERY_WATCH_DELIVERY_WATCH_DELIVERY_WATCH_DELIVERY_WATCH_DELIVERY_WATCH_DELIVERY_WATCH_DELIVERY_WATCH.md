# Terminal health alert delivery audit-watch escalation delivery audit-watch

The audit-watch escalation delivery layer (PR #49) audits one
audit-watch escalation delivery/ack decision — hash-verified
watch receipt, owner-injected sender only under strict-bool
`authorize=True`, dedupe/cooldown, bounded retry/dead-letter,
page-ack SLA. This layer watches successive such receipts:
what changed, is a retry or page acknowledgement now
overdue, is cooldown suppression repeating so it masks
whether the escalation ever landed, and does the change
itself owe a further escalation recommendation
(`none` / `monitor` / `escalate_owner` / `page_owner`)?

There is no transport and no sender here, injected or
otherwise, and no send, notify, page, ack, retry, delete,
rotate, or rewrite mode or flag in the CLI; inputs are never
deleted or rewritten. Escalation is a named recommendation
in a hash-bound watch receipt, never an action. Every
receipt carries `sent: false`, `external_send: false`, and
`deleted: false` (by this organ), as do `live_allowed` /
`promotion_authorized` / `delivery_proven` /
`condition_fixed`. Forecast stays blocked unless its own
measured gates pass; nothing here claims forecast
readiness, causal evidence, live, or promotion.

```python
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery)

receipt = watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
    current_delivery_receipt, previous_delivery_receipt)
```

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py watch \
    --current-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-previous.json \
    --out terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py verify \
    --receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json \
    --current-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-previous.json
```

Exit 0 = watch complete (no further escalation owed and
current audit complete; verified likewise); exit 3 =
blocked or inconsistent; exit 2 = usage/unreadable input.
Inputs are size-capped (5 MB), regular-file, no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read from the named
environment variable, never argv; only its presence is
bound into the receipt, never its value, and no raw login
or server is ever echoed — findings are sanitized to the
delivery organ's closed vocabulary.

## Watch rules

Both receipts are hash-verified, never trusted: exact keys
(receipt, watch summary including its comparable/current
watch-delivery-watch-delivery-watch-delivery-
watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery binding and the bound
`suppression_repeat` / `dedupe_changed` signals, delivery,
acknowledgement), schema,
closed event/action/state vocabularies, count and finding
consistency, the sealed delivery policy,
deleted/sent/delivery-proven/condition-fixed/live/promotion
claims, and the `watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash`
recomputation. A tampered current or previous receipt is
inconsistent by name and no diff is computed against it — a
forged baseline cannot manufacture a recovery, hide
dead-letter growth, or launder an overdue ack or a
repeating suppression. Events: `baseline`, `no_change`,
`new_finding`, `finding_resolved`, `dead_letter_growth`,
`ack_rate_drop`, `ack_overdue`, `retry_overdue`,
`fixture_as_live`, `suppression_repeat` (two comparable
successive `suppressed_cooldown` receipts for one
fingerprint, or a current receipt carrying the delivery
organ's `suppression_repeat_requires_owner_review` block —
suppression is not delivery, so it escalates for owner
review instead of reading as quiet; a delivered receipt
whose bound watch was a suppression repeat still owes
owner review by name, and the bound flag must agree with
the bound watch events), `recovered`,
`rung_down`. Metrics bind dead-letter/ack-rate deltas, new
and resolved findings, receipt age/gap, retry overdue,
attempt and fixture-count deltas, and whether the dedupe
key changed under an unchanged fingerprint (warned by name,
never a silent re-baseline). Thresholds — dead-letter
growth/page, ack-rate drop, current age, retry grace,
require-previous, fingerprint-change baseline — are sealed
into the receipt; `verify` recomputes exact under the
sealed policy, and a forged recovered/no-change/baseline
event or a hidden dead-letter growth, overdue ack/retry,
fixture-as-live, or suppression repeat is inconsistent by
name. An authentic blocked or inconsistent watch verifies
as exactly that.

## Honesty bounds

Hash-verified is not recomputation-verified and not
authenticity: unkeyed hashes mean a forged live-shaped
delivery receipt can watch clean — tested explicitly.
`delivery_proven` is always false and declared delivery is
never proof a human saw anything. Fixture delivery is not
live delivery, however clean its hashes, and fixture-count
growth is bound, not laundered. Acknowledgement is not
recovery and `condition_fixed` is always false; an
appearing ack owes a fresh health score, and a page acked
late or unacked past the sealed SLA is named, not forgiven.
`ok` means no further escalation is owed by the change and
the current audit is complete — not that the terminal is
healthy, not that delivery was proven, and not that live
or promotion is authorized. Real Windows host demo-first
proof remains owed — name it, don't claim it: live proof
is the real Windows host run, demo first, bundles and
receipts kept.

## Operator runbook (this layer)

1. Produce successive PR #33 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #35 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #37 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #39 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #41 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #43 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet. There is no sender here at all:
   a tampered receipt cannot trigger, suppress, or redirect
   any dispatch, because this organ dispatches nothing.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.
6. Finding names at this layer exceed the inherited
   160-character closed-shape bound (longest 172, the
   required-escalation-undelivered finding), so the bound is
   widened to a still-capped 256 characters with the same
   closed charset, matching the PR #43 delivery organ;
   without this, this layer's own findings would read
   inconsistent. The charset does not widen.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #45 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet. There is no sender here at all:
   a tampered receipt cannot trigger, suppress, or redirect
   any dispatch, because this organ dispatches nothing.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.
6. Finding names at this layer (longest 187, the
   required-escalation-undelivered finding) stay inside the
   still-capped 256-character closed-shape bound widened in
   the PR #43/PR #44 layers; the charset does not widen and
   the cap does not move.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.

## Operator runbook (this layer)

1. Produce successive PR #49 delivery receipts and keep them
   byte-for-byte; this organ hash-verifies current and previous
   receipts and never trusts a re-typed summary. A tampered
   receipt is inconsistent by name and no diff is computed
   against it, so a forged baseline cannot manufacture a
   recovery, hide dead-letter growth, or launder an overdue
   ack or a repeating suppression. The bound
   `suppression_repeat` flag must agree with the bound watch
   events; a forged flag that hides the repeat is
   inconsistent, not quiet. There is no sender here at all:
   a tampered receipt cannot trigger, suppress, or redirect
   any dispatch, because this organ dispatches nothing.
2. This organ is read-only over receipts: no sender, injected
   or otherwise, and no send/notify/page/ack/retry/delete/
   rotate/rewrite path. Escalation is a named recommendation
   (`none` / `monitor` / `escalate_owner` / `page_owner`) in a
   hash-bound watch receipt, owed to the owner transport; a
   named retry is owed to the owner scheduler, never slept on
   or performed here.
3. Closed events only: `baseline`, `no_change`,
   `new_finding`, `finding_resolved`, `dead_letter_growth`,
   `ack_rate_drop`, `ack_overdue`, `retry_overdue`,
   `fixture_as_live`, `suppression_repeat`, `recovered`,
   `rung_down`. `suppression_repeat` fires on two comparable
   successive `suppressed_cooldown` receipts for one
   fingerprint or on a current receipt carrying the delivery
   organ's `suppression_repeat_requires_owner_review` block;
   a delivered receipt whose bound watch was a
   `suppression_repeat` still owes owner review -- delivering
   this layer does not retroactively deliver the suppressed
   one. Suppression is not delivery.
4. Thresholds (dead-letter growth, ack-rate drop, retry/ack
   grace, staleness) are sealed into the watch receipt;
   `verify` recomputes exact under the sealed policy unless
   the caller pins one, in which case any difference is a
   mismatch. Bounds cannot be loosened after the fact.
5. Fixture is not live: a `fixture_only` current receipt
   raises `fixture_as_live` however it compares. Ack is not
   fixed: `condition_fixed` is always False, an appearing ack
   owes a fresh health score, and an overdue page ack is
   named, not forgiven because time passed.
6. Finding names at this layer (longest 202, the
   required-escalation-undelivered finding) stay inside the
   still-capped 256-character closed-shape bound widened in
   the PR #43/PR #44 layers; the charset does not widen and
   the cap does not move.

## CLI contract

The CLI has no sender and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `watch` grades current
vs previous hash-verified delivery receipts; `verify`
recomputes a watch receipt exact. Exit 0 = complete, exit 3
= blocked or inconsistent, exit 2 = usage or unreadable
input. Inputs are size-capped regular files opened no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read only from the named
environment variable, never argv, and only its presence is
bound into the receipt; no raw login or server identity is
echoed in any output, error or finding -- findings are
sanitized to the delivery organ's closed vocabulary.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped pair of delivery receipts can watch clean, and
that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and
`condition_fixed` are always False in every output.
Forecast stays blocked; evidence is never promotion and
never live. Live proof remains the real Windows host run,
demo first, with bundles and receipts kept; nothing in this
layer claims that proof.

## Reading a watch receipt

`status` is `complete` only when no further escalation is
owed and the current delivery audit is itself complete;
`blocked` means a named event or owed action stands, and
`inconsistent` means a receipt failed hash verification,
exact-key, closed-vocabulary, count/finding consistency, or
sealed-policy checks and must not be diffed or trusted at
all. `metrics` binds only digests, counts, states and times
-- never a raw login, server, address or message body --
and `owed` names the owner actions in closed vocabulary:
owner review of a repeating suppression, manual owner
transport action on a dead letter, a fresh health score
after an ack, or a fresh delivery audit when the current
receipt is stale past the sealed bound. A `baseline` receipt
(no comparable previous) is not `no_change`, a fingerprint
change is not a diff of the old condition, and `recovered`
means only that the previous audit was not complete and the
current one is -- never that the terminal condition is
fixed, that delivery was proven, or that a human saw
anything. Keep current, previous and watch receipts
together; `verify` needs all three to recompute exact.


Bound dead-letter growth present-or-null: `watch_dead_letter_growth_present` is bound in summaries and metrics exactly as carried (True/False only with a comparable delta, null otherwise, never zero-filled); malformed or event-disagreeing values are inconsistent by name, and True owes owner review. Invariants condition_fixed/delivery_proven/sent/external_send/deleted/live_allowed/promotion_authorized are always False; ack is not fixed, fixture is not live, unkeyed sha256 is consistency not authenticity, forecast blocked.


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
