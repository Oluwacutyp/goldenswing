# Terminal health alert delivery / ack audit

The alert layer decides how loud a health grade should be
and names `owner_transport_to_send_decision` as owed. This
layer audits what happened next: given the decision receipt,
the same health chain it was decided from, and the owner
transport's declared delivery records and acknowledgements,
was a required notification delivered, how late, and was a
page acknowledged in time?

It audits; it never sends. There is no transport, webhook,
mail, delete, rotate, or rewrite mode and no such flag in
the CLI. The only dispatch path is library code:
`dispatch_via_injected_sender` hands a digest-only payload
(alert hash, fingerprint, severity, level, action,
`payload_digest` — no address, no raw identity, no message
body) to a sender callable the owner injects, and turns its
closed-vocabulary return into a hash-bound delivery record.
A sender that raises becomes a `failed` record; a malformed
return becomes `unknown`; exception text and raw addresses
are never echoed. Dispatch for a decision that required no
delivery is refused before the sender is touched. Every
audit receipt carries `sent: false` and
`external_send: false` (by this organ).

## Trust, stated exactly

- The **alert decision is recomputed**, never trusted:
  `verify_health_alert` re-derives it from the health
  receipts and bundles, and the action / level / fingerprint
  that decide whether delivery was required come from that
  recomputation. A tampered decision is inconsistent and no
  delivery record can satisfy it. An authentic *blocked*
  decision (e.g. a page from blocked evidence) is named as a
  warning, not propagated: this audit grades delivery
  evidence, and such a page can still be delivered and acked
  completely.
- **Delivery records and acknowledgements are hash-bound
  declared inputs** (`delivery.trust:
  hash_bound_declared_not_proven`). Schema, exact keys,
  closed vocabularies, hash, chronology (not before the
  decision, not in the future), duplicate record/provider
  digests, digest-only sender/actor, and
  deleted/delivery-proven/live/promotion claims are checked;
  an invalid record is named inconsistent and excluded from
  every count. A declared `delivered` is consistency over
  the records presented, never proof a human saw anything:
  `delivery_proven` is always `false`.
- **Fixture is not live.** A record on the `fixture`
  channel / `fixture` transport source can never satisfy a
  required delivery, however green its outcome; the builder
  refuses a fixture channel posing as owner transport.
  Fixture-only delivery of a required alert is blocked as
  `fixture_delivery_is_not_live_delivery`.
- **Ack is not fixed.** An acknowledgement records that an
  opaque `actor_digest` claimed the condition; it never
  clears it. `acknowledgement.condition_fixed` is always
  `false`, an active ack on a live condition owes
  `fresh_health_score_to_prove_recovery`, an expired ack
  owes an owner renotification decision, and an ack of an
  alert with no declared delivery is an evidence conflict
  (`acknowledgement_without_delivery`).
- **Accepted is not delivered.** Provider-accepted/unknown
  outcomes block owing `delivery_confirmation`, unless
  `allow_accepted_as_delivered` is explicitly set (then it
  completes with the policy named in warnings). Failed /
  bounced attempts block owing `owner_transport_retry`; no
  record at all blocks owing `owner_transport_delivery`.
  Delivery later than `max_delivery_delay_seconds`
  (default 900) completes with a `delivery_exceeded_sla`
  warning.
- **Ack SLA.** A page (level 3) unacknowledged once
  `page_ack_sla_seconds` (default 1800) passes is blocked
  owing `owner_acknowledgement`, however green the delivery
  record; a late ack warns. Escalations (level 2) get the
  same treatment only under `require_ack_for_escalate`
  (`escalate_ack_sla_seconds`, default 3600).
- Delivery declared for a decision that required none
  (`no_action`, recovery, suppressed duplicate/ack) is
  inconsistent — the transport sent what the decision said
  not to send. A fixture record there is only a warning,
  because a fixture send reaches nobody.

## Closed vocabularies

- `status`: `complete` / `blocked` / `inconsistent`.
  `ok` means the delivery evidence is complete, not that
  the terminal is healthy.
- `delivery.state`: `not_required` / `suppressed_not_sent` /
  `delivered_declared` / `accepted_unconfirmed` / `failed` /
  `undelivered` / `fixture_only` / `inconsistent`.
- `channel`: `owner_email` / `owner_sms` / `owner_push` /
  `owner_chat` / `fixture`; `transport_source`: `fixture` /
  `owner_declared` / `unknown`; `outcome`: `delivered` /
  `accepted` / `failed` / `bounced` / `unknown`.

## Audit / verify

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery.py audit \
    --alert-receipt terminal-archive/alert.json \
    --health-receipt terminal-archive/health-2.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --delivery-record terminal-archive/delivery-1.json \
    --ack terminal-archive/ack.json \
    --out terminal-archive/delivery-audit.json

python scripts/terminal_health_alert_delivery.py verify \
    --receipt terminal-archive/delivery-audit.json \
    --alert-receipt terminal-archive/alert.json \
    --health-receipt terminal-archive/health-2.json \
    --current-dir terminal-archive \
    --index terminal-archive/index.json \
    --delivery-record terminal-archive/delivery-1.json
```

Health receipts are oldest-to-latest, as for the decision;
`--prior-alert` / `--alert-ack` carry the declared inputs
the decision itself was made with, so recomputation is
exact. The audit receipt is hash-bound
(`delivery_audit_hash`); `verify` recomputes at
`audited_at` and compares field by field. A forged
delivered state, a forged acknowledgement, a
condition-fixed claim, and deleted/sent/live/promotion
claims are inconsistent by name. An authentic blocked or
inconsistent audit verifies as exactly that.

Exit 0 = delivery evidence complete (delivered as required,
or none required; verified likewise); exit 3 = blocked or
inconsistent (undelivered, fixture-only, failed, unacked
page, tampered evidence); exit 2 = usage/unreadable input.
Inputs are size-capped, regular-file, no-follow where
supported; duplicate JSON keys and NaN/Infinity are refused;
the identity key is read from the named environment
variable, never argv (abbreviated flags are refused, so
`--identity-key` cannot smuggle a key).

## Honesty bound

Unkeyed hashes and self-declared source mean a forged
live-shaped chain can decide `no_action` and a forged
owner-declared record can claim `delivered` — both tested
explicitly. This proves delivery consistency over the
evidence presented, never capture or transport authenticity,
never that a human read the alert, and never that the
condition is fixed. `live_allowed` /
`promotion_authorized` are always False. Live proof remains
the host run: demo capture and verify on the Windows
terminal, bundles kept/archived on cadence, health and alert
decisions over that living chain, delivered by an
owner-authenticated transport whose records and acks this
audit then grades.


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
