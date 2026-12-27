# Terminal health alert delivery watch-escalation delivery/ack audit

The watch layer classifies change between successive delivery
audit receipts and names an escalation recommendation
(`none` / `monitor` / `escalate_owner` / `page_owner`); it
never sends. This layer is the delivery seam for that
recommendation: given a hash-verified watch receipt, was the
recommended escalation handed to the owner transport, bounded
and deduplicated, and was a page acknowledged inside its SLA?

There is still no transport in this organ. Dispatch is
library-only, through an owner-injected sender callable, and
the CLI contains no sender at all — it audits declared
attempt/ack records and verifies receipts. There is no send,
notify, page, ack, delete, rotate, or rewrite mode and no such
flag in the CLI; inputs are never deleted or rewritten. Every
receipt carries `sent: false`, `external_send: false`, and
`deleted: false` (by this organ), as do
`live_allowed` / `promotion_authorized`.

```python
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery import (
    deliver_health_alert_delivery_watch)

receipt = deliver_health_alert_delivery_watch(
    watch_receipt, owner_sender, authorize=True,
    channel="owner_chat", sender_digest=sender_digest,
    prior_receipts=prior_watch_delivery_receipts)
```

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch_delivery.py audit \
    --watch-receipt terminal-archive/delivery-watch.json \
    --authorize \
    --delivery-record terminal-archive/watch-delivery-record.json \
    --ack terminal-archive/watch-ack.json \
    --prior-receipt terminal-archive/watch-delivery-prior.json \
    --out terminal-archive/watch-delivery.json
python scripts/terminal_health_alert_delivery_watch_delivery.py verify \
    --receipt terminal-archive/watch-delivery.json \
    --watch-receipt terminal-archive/delivery-watch.json
```

Exit 0 = audit complete (escalation delivered-declared with
ack SLA met, duplicate suppressed inside cooldown, or none
required; verified likewise); exit 3 = blocked or
inconsistent; exit 2 = usage/unreadable input. Inputs are
size-capped (5 MB), regular-file, no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity
key is read from the named environment variable, never argv;
only its presence is bound into the receipt, never its value.

## Dispatch rules

The injected sender is called only when **all** of these hold:
the watch receipt hash-verifies, it recommends
`escalate_owner` or `page_owner`, `authorize` is strict
`True` (a non-bool raises; `False` audits
`unauthorized_not_sent` and the sender is never touched), the
watch is inside the sealed age bound (stale audits
`stale_watch_not_sent` owing a fresh watch), and no dedupe
cooldown suppresses it. Payloads carry digests and
closed-vocabulary fields only — watch hash, dedupe key,
fingerprint, recommended action, primary event, events,
escalation level, watched-at, attempt index — never an
address, raw identity, login/server, or message body. The
sender must return exactly
`{"outcome", "provider_message_digest"}`; a raise becomes a
failed attempt and a malformed return an unknown attempt, and
exception/return text is never echoed into the receipt.

Retries stop on delivered/accepted/fixture and are bounded by
the sealed `max_attempts` (default 3, max 5); this organ never
sleeps — a failed attempt with retries left audits
`failed_retry_owed` naming `next_retry_at` for the owner
scheduler, and exhausting the bound audits `dead_letter`
owing manual owner transport action, never a silent drop and
never an unbounded loop.

## Dedupe and cooldown

The dedupe key binds watch hash + recommended action +
condition fingerprint. A prior hash-verified watch-delivery
receipt for the same key inside the sealed
`cooldown_seconds` (default 3600) suppresses a second send
(`suppressed_cooldown`); attempt records presented anyway are
inconsistent (`delivery_during_cooldown`, a duplicate send).
A prior dead letter inside cooldown stays blocked owing
manual action — cooldown never launders a dead letter into
ok. A tampered prior receipt cannot suppress a needed send:
it is inconsistent by name and ignored for cooldown.

## Trust, stated exactly

- **The watch receipt is hash-verified, never trusted.**
  Exact keys, schema, closed event/action vocabularies,
  finding consistency, sealed watch policy,
  deleted/sent/delivery-proven/condition-fixed/live/promotion
  claims, and the `watch_hash` recomputation. An unverified
  watch is inconsistent by name and the sender is never
  touched for it. Records presented without authorization,
  inside cooldown, on a stale watch, or when no escalation
  was recommended are inconsistent, never delivered.
- **Hash-verified is not authentic, declared is not proven.**
  Unkeyed hashes mean a forged live-shaped watch receipt plus
  forged delivered records can audit clean — tested
  explicitly. `delivery_proven` is always `false`; this
  proves consistency over the evidence presented, never that
  a human saw anything. Attempt records are sealed in full
  into the receipt entries, so a receipt is a self-contained
  evidence bundle `verify` can recompute from; supplying
  external records at verify cross-checks them exact.
- **Fixture is not live.** A fixture channel/source record
  never counts as delivery; fixture-only evidence is
  `fixture_only` and blocked however clean its hashes are.
  Accepted-but-unconfirmed is blocked unless the sealed
  policy explicitly allows it, and even then delivery is not
  proven.
- **Ack is not fixed.** `condition_fixed` is always `false`.
  Acknowledgements bind to the dedupe key with a digest-only
  actor; an active ack owes
  `fresh_health_score_to_prove_recovery`, an ack without
  delivery is inconsistent, a page unacked past the sealed
  `page_ack_sla_seconds` (default 1800) is blocked owing
  `owner_acknowledgement`, and a late ack is named
  (`acknowledgement_exceeded_sla`), never forgiven silently.
  Escalate ack SLA applies only when the sealed policy
  requires it.

Thresholds are sealed: the normalized policy (`max_attempts`,
`cooldown_seconds`, `retry_backoff_seconds`,
`max_watch_age_seconds`, `max_delivery_delay_seconds`,
`page_ack_sla_seconds`, `escalate_ack_sla_seconds`,
`ack_max_seconds`, `require_ack_for_escalate`,
`allow_accepted_as_delivered`) and the strict-bool
authorization are bound into the receipt hash. `verify`
recomputes at the receipt's own `audited_at` under its sealed
policy; pinning a different policy or authorization at verify
time is a mismatch, so attempts/cooldown/SLA cannot be
loosened after the fact. A forged
delivered/suppressed/not-required state, a hidden dead letter
or overdue ack, and deleted/sent/live/promotion/
condition-fixed claims are inconsistent by name. An authentic
blocked or inconsistent receipt verifies as exactly that.

`ok` means the recommended escalation was delivered-declared
(and ack SLA met where sealed), was a suppressed duplicate,
or was never required — not that the terminal is healthy, not
that a human saw anything, and not that the condition is
fixed.

## Owed

Owner transport behind the injected sender, owner
acknowledgement / retry / manual action as the state names, a
fresh health score to prove recovery whenever an ack is
active, and the real host run — demo first, bundles and
receipts kept. That host proof, plus Breaker and seam review
of this layer, remains owed; no live or promotion claim is
made here.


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
