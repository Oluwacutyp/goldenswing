# Terminal health alert delivery watch-delivery audit-watch

The watch-delivery layer audits one watch-escalation
delivery/ack decision — hash-verified watch receipt,
owner-injected sender only under strict-bool authorization,
dedupe/cooldown, bounded retry/dead-letter, page-ack SLA,
fixture is not live, ack is not fixed — and emits a
hash-bound audit receipt; it never sends externally. This
layer watches *successive* watch-delivery audit receipts:
given the current receipt and the previous receipt, what
changed, is a bounded retry or a page acknowledgement now
overdue, and does the change itself owe a further escalation
recommendation (`none` / `monitor` / `escalate_owner` /
`page_owner`)?

It is read-only over receipts. There is no send, notify,
page, ack, retry, delete, rotate, or rewrite mode and no
such flag in the CLI; inputs are never deleted or rewritten.
Every receipt carries `sent: false`, `external_send: false`,
and `deleted: false` (by this organ), as do
`live_allowed` / `promotion_authorized` /
`delivery_proven` / `condition_fixed`. An escalation is a
named recommendation owed to the owner transport, never an
action; a retry it names is owed to the owner scheduler,
never slept on or performed here.

```python
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch import (
    watch_health_alert_delivery_watch_delivery)

receipt = watch_health_alert_delivery_watch_delivery(
    current_watch_delivery_receipt,
    previous_watch_delivery_receipt)
```

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch_delivery_watch.py watch \
    --current-receipt terminal-archive/watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-previous.json \
    --out terminal-archive/watch-delivery-watch.json
python scripts/terminal_health_alert_delivery_watch_delivery_watch.py verify \
    --receipt terminal-archive/watch-delivery-watch.json \
    --current-receipt terminal-archive/watch-delivery.json \
    --previous-receipt terminal-archive/watch-delivery-previous.json
```

Exit 0 = watch complete (no further escalation owed by the
change and the current audit is complete; verified
likewise); exit 3 = blocked or inconsistent; exit 2 =
usage/unreadable input. Inputs are size-capped (5 MB),
regular-file, no-follow where supported; duplicate JSON keys
and NaN/Infinity are refused. The identity key is read from
the named environment variable, never argv; only its
presence is bound into the receipt, never its value.

## Watch rules

Both receipts are hash-verified, never trusted: exact keys
(receipt, watch summary, delivery, acknowledgement), schema,
closed state/action/event vocabularies, count and finding
consistency, the sealed delivery policy,
deleted/sent/delivery-proven/condition-fixed/live/promotion
claims, and the `watch_delivery_hash` recomputation are
checked for current *and* previous. A tampered previous
receipt is inconsistent by name and no diff is computed
against it — a forged baseline cannot manufacture a
recovery, hide dead-letter growth, or launder an overdue
ack. Findings are sanitized to the delivery organ's closed
vocabulary and scan findings collapse to classes, so no raw
login, server, address, or message body can echo through a
summary; dedupe key and condition fingerprint are carried
as digests only.

Closed events: `baseline`, `no_change`, `new_finding`,
`finding_resolved`, `dead_letter_growth`, `ack_rate_drop`,
`ack_overdue`, `retry_overdue`, `fixture_as_live`,
`recovered`, `rung_down`. Intrinsic current-receipt events
fire with or without a comparable baseline: fixture posing
as delivery, a page ack still overdue, a `failed_retry_owed`
receipt whose sealed `next_retry_at` is past by more than
the sealed retry grace, and a stale current receipt each
owe escalation by themselves. A fingerprint change resets
to `baseline` (a new condition is not a diff of the old
one) unless policy forbids it, when it is inconsistent.
Thresholds — dead-letter growth/page, ack-rate drop,
current-age bound, retry grace — are sealed into the watch
receipt hash; `verify` recomputes exact under the sealed
policy and a differing caller policy is a mismatch, so
thresholds cannot be quietly loosened after the fact. A
forged `recovered`/`no_change`/`baseline` event and a
hidden dead-letter growth, overdue ack, overdue retry, or
fixture-as-live event are inconsistent by name; an
authentic blocked or inconsistent watch verifies as exactly
that.

## Honesty bounds

Hash-verified is not recomputation-verified and not
authenticity: this organ does not re-derive the delivery
audit from the watch receipt, and unkeyed hashes mean a
forged live-shaped watch-delivery receipt can watch clean —
tested explicitly. Declared delivery is never
`delivery_proven` and never proof a human saw anything; a
suppressed duplicate is not a delivered escalation. Fixture
delivery is not live delivery, however clean its hashes.
Acknowledgement is not recovery and `condition_fixed` is
always false; an appearing ack owes a fresh health score, a
disappearing ack is an `ack_rate_drop`, and a resolved
finding or a `recovered` audit is not a fixed condition.
`ok` means no further escalation is owed by the change and
the current audit is complete — not that the terminal is
healthy, not that delivery was proven, and not that live or
promotion is authorized; forecast, live, and promotion
claims are never made here. Live proof is the real Windows
host run, demo first, bundles and receipts kept.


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
