# Terminal health alert delivery audit-watch escalation delivery audit-watch

The audit-watch escalation delivery layer (PR #31) audits one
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
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery)

receipt = watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
    current_delivery_receipt, previous_delivery_receipt)
```

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py watch \
    --current-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-previous.json \
    --out terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py verify \
    --receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json \
    --current-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-previous.json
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
watch-delivery-watch-delivery-watch-delivery binding and
the bound
`suppression_repeat` / `dedupe_changed` signals, delivery,
acknowledgement), schema,
closed event/action/state vocabularies, count and finding
consistency, the sealed delivery policy,
deleted/sent/delivery-proven/condition-fixed/live/promotion
claims, and the `watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash`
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
