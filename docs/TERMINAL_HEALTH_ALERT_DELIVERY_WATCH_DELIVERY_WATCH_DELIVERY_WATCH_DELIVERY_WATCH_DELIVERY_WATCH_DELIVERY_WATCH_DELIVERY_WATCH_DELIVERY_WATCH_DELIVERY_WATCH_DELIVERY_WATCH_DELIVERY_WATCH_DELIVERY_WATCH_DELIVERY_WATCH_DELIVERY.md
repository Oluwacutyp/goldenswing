# Terminal health alert delivery audit-watch escalation delivery+ack audit

The audit-watch layer (PR #46) watches successive
audit-watch escalation delivery audit receipts and names an escalation recommendation
(`none` / `monitor` / `escalate_owner` / `page_owner`) for
the change itself — dead-letter growth, ack-rate drop,
overdue page ack, overdue bounded retry, fixture posing as
live, repeating cooldown suppression
(`suppression_repeat`: suppression is not delivery),
rung-down posture; it never sends. This layer is the
delivery seam for that recommendation: given a hash-verified
audit-watch receipt, was the recommended escalation
actually handed to the owner transport, bounded and
deduplicated, and was a page acknowledged inside its SLA?

There is no transport here and no send, notify, page, ack,
retry, delete, rotate, or rewrite mode or flag in the CLI;
inputs are never deleted or rewritten. The only dispatch
path is library-only, an owner-injected sender callable
called with digests and closed-vocabulary fields only (no
address, no raw identity, no login/server, no message
body), only when the watch recommends
`escalate_owner`/`page_owner`, only under strict-bool
`authorize=True`, only inside the sealed watch-age bound,
and never inside a dedupe cooldown. Every receipt carries
`sent: false`, `external_send: false`, and `deleted: false`
(by this organ), as do `live_allowed` /
`promotion_authorized` / `delivery_proven` /
`condition_fixed`.

```python
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    deliver_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch)

receipt = deliver_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch(
    audit_watch_receipt, owner_sender,
    authorize=True, sender_digest=sender_digest)
```

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py audit \
    --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json \
    --authorize \
    --delivery-record terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-record.json \
    --ack terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-ack.json \
    --prior-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-prior.json \
    --out terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json
python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py verify \
    --receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
    --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json
```

Exit 0 = audit complete (escalation delivered-declared and
ack SLA met, suppressed duplicate, or none required;
verified likewise); exit 3 = blocked or inconsistent; exit
2 = usage/unreadable input. Inputs are size-capped (5 MB),
regular-file, no-follow where supported; duplicate JSON keys
and NaN/Infinity are refused. The identity key is read from
the named environment variable, never argv; only its
presence is bound into the receipt, never its value.

## Delivery rules

The watch receipt is hash-verified, never trusted: exact
keys (receipt, current/previous summaries incl.
comparable/current binding and the bound
`watch_suppression_repeat` / `watch_dedupe_changed`
signals, metrics incl.
attempt/fixture/dedupe deltas, escalation), schema, closed event/action/state
vocabularies, sanitized summary findings, finding
consistency, the sealed watch policy,
deleted/sent/delivery-proven/condition-fixed/live/promotion
claims, and the `watch_hash` recomputation. An unverified
watch is inconsistent by name and the sender is never
touched for it — a tampered watch cannot manufacture a
page, and a forged recovered/no-change watch fails
verification instead of suppressing one. Dedupe identity is
domain-separated by schema and bound to the watch hash
and the current delivery receipt hash, so an earlier layer's ack,
prior receipt, or record never acks, suppresses, or
delivers this escalation. A prior hash-verified receipt for
the same dedupe key inside the sealed cooldown suppresses a
second send; records presented anyway are inconsistent, a
tampered prior cannot suppress a needed send, and a prior
dead letter inside cooldown stays blocked owing manual
owner action. Retries are bounded by the sealed
`max_attempts`; exhaustion is a dead letter owing manual
owner transport action, and a failed attempt names its
`next_retry_at`, owed to the owner scheduler, never slept
on here. Thresholds — attempts, cooldown, backoff, watch
age, delivery delay, page/escalate ack SLA — are sealed
into the receipt; `verify` recomputes exact under the
sealed policy and authorization, and a forged
delivered/suppressed/not-required state or a hidden dead
letter, overdue ack, or suppression-repeat block is
inconsistent by name. An authentic
blocked or inconsistent receipt verifies as exactly that.

## Honesty bounds

Hash-verified is not authenticity and declared delivery is
not proven delivery: unkeyed hashes mean a forged
live-shaped watch receipt plus forged delivered records can
audit clean — tested explicitly. `delivery_proven` is
always false and declared delivery is never proof a human
saw anything. Fixture delivery is not live delivery,
however clean its hashes, and a `fixture_as_live` watch
delivered only to a fixture channel stays blocked, not
laundered. A `suppression_repeat` watch owes owner review
by name: delivering this layer's escalation does not
retroactively deliver the suppressed one, and a further
cooldown suppression at this layer stays blocked, never
laundered into ok; a dedupe-key rotation bound in the watch
metrics is warned by name, never a silent re-baseline.
Acknowledgement is not recovery and
`condition_fixed` is always false; an active ack owes a
fresh health score, and a page acked late or unacked past
the sealed SLA is named, not forgiven. `ok` means the
escalation evidence is complete — not that the terminal is
healthy, not that delivery was proven, and not that live or
promotion is authorized; forecast stays blocked and
readiness/causal/evidence is never promotion or live;
claims are never made here. Live proof is the real Windows
host run, demo first, bundles and receipts kept.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused).
   The payload is digest-only: dedupe key, watch hash, fingerprint,
   recommended action, primary event, attempt index and sender
   digest. No address, raw login, server name, identity key or message
   body ever crosses the seam, and sender exceptions or malformed
   returns are recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded loop; the next retry time is named and owed to the
   owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded retry loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.
9. Finding names at this layer exceed the inherited 160-character
   closed-shape bound (longest 172), so the bound is widened to a
   still-capped 256 characters with the same closed charset; without
   this, this layer's own prior receipts would read inconsistent and
   cooldown/dedupe would break. The charset does not widen.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded retry loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.
9. Finding names at this layer (longest 188, the
   required-escalation-undelivered finding) stay inside the
   still-capped 256-character closed-shape bound widened in
   the PR #43/PR #46 layers; the charset does not widen and
   the cap does not move.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #46 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded retry loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.
9. Finding names at this layer (longest 203, the
   required-escalation-undelivered finding) stay inside the
   still-capped 256-character closed-shape bound widened in
   the PR #43/PR #46 layers; the charset does not widen and
   the cap does not move.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Operator runbook (this layer)

1. Produce or refresh the PR #48 audit-watch receipt first and keep it
   byte-for-byte; this organ hash-verifies it and never trusts a
   re-typed summary. A tampered watch receipt is inconsistent by name
   and the injected sender is never touched, so a forged recovered or
   no-change watch cannot suppress a needed page and a forged
   escalating watch cannot manufacture one without failing
   verification. Exact keys, closed event/action/state vocabularies,
   bound `watch_suppression_repeat` / `watch_dedupe_changed` signals,
   metrics and the sealed watch policy are all recomputed; the watch
   hash is consistency, never trust.
2. Dispatch is library-only through an owner-injected sender callable
   under strict-bool `authorize=True` (truthy non-bools are refused,
   and the authorization is sealed into the receipt). The payload is
   digest-only: dedupe key, watch hash, fingerprint, recommended
   action, primary event, attempt index and sender digest. No
   address, raw login, server name, identity key or message body ever
   crosses the seam, and sender exceptions or malformed returns are
   recorded by closed vocabulary, never echoed.
3. Dedupe identity is domain-separated by this layer's schema and
   bound to the watch hash plus the current delivery receipt hash, so
   an ack or record from an earlier layer never counts here. A prior
   hash-verified receipt for the same dedupe key inside the sealed
   cooldown suppresses a second send; a tampered prior receipt cannot
   suppress a needed send, and a prior dead letter inside cooldown
   stays blocked owing manual owner action -- cooldown never
   launders a dead letter into ok.
4. Retries are bounded by the sealed `max_attempts`; the organ never
   sleeps. Exhaustion is a named dead letter, not a silent drop and
   not an unbounded retry loop; the next retry time is named and owed to
   the owner scheduler.
5. A page must be acknowledged inside the sealed page-ack SLA; late
   or overdue acks are named, not forgiven, and an ack without a
   delivered record is inconsistent. An ack is never proof the
   condition is fixed: `condition_fixed` is always False and an
   active ack owes a fresh health score.
6. `suppression_repeat` in the bound watch owes owner review by name
   even when this layer delivers cleanly. Delivering this escalation
   does not retroactively deliver the suppressed one, and a further
   cooldown suppression at this layer is blocked, never laundered
   into ok; `verify` names the hidden suppression block
   (`finding_hidden_suppression_repeat`) if it is removed and the
   receipt rehashed. Suppression is not delivery.
7. Fixture channels and fixture transport sources never count as
   live delivery, including when the watch event is
   `fixture_as_live`; fixture-only evidence stays blocked however
   clean its hashes are. Accepted-unconfirmed is blocked unless the
   sealed policy explicitly allows it, and still is not proven.
8. Thresholds (attempts, cooldown, retry backoff, watch age,
   delivery delay, ack SLAs) are sealed into the receipt; `verify`
   recomputes exact under the sealed policy and authorization, so
   bounds cannot be loosened after the fact.
9. Finding names at this layer (longest 203, the
   required-escalation-undelivered finding) stay inside the
   still-capped 256-character closed-shape bound widened in
   the PR #43/PR #44 layers; the charset does not widen and
   the cap does not move.

## CLI contract

The CLI has no sender at all and no send/notify/page/ack/retry/
delete/rotate/rewrite mode or flag. `audit` grades declared
attempt/ack records against the hash-verified watch receipt;
`verify` recomputes a receipt exact. Exit 0 = complete, exit 3 =
blocked or inconsistent, exit 2 = usage or unreadable input. Inputs
are size-capped regular files opened no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused. The identity key
is read only from the named environment variable, never argv, and
only its presence is bound into the receipt; no raw login or server
identity is echoed in any output, error or finding.

## Honesty bounds

Unkeyed sha256 is consistency, not authenticity: a forged
live-shaped watch receipt plus forged delivered records can audit
clean, and that is tested explicitly rather than hidden.
`delivery_proven`, `sent`, `external_send`, `deleted`,
`live_allowed`, `promotion_authorized` and `condition_fixed` are
always False in every output. Forecast stays blocked; evidence is
never promotion and never live. Live proof remains the real Windows
host run, demo first, with bundles and receipts kept; nothing in
this layer claims that proof.

## Dead-letter growth signal (this layer)

`dead_letter_growth_present` is bound into the watch summary
present-or-null: `True`/`False` only when the hash-verified
watch metrics carry an integer `dead_letter_delta`, and
`null` when there is no comparable delta (baseline or
incomparable receipts) -- never zero-filled as no growth.
The `dead_letter_growth` event and a positive delta must
agree; either one alone is inconsistent by name and the
sender is never touched. Growth present on a required
escalation owes owner review by name even when this layer
delivers cleanly, and a cooldown suppression over growing
dead letters stays blocked
(`dead_letter_growth_requires_owner_review`), never
laundered into ok; `verify` names the hidden block if it is
removed and the receipt rehashed. Growth is not delivery,
ack is not fixed, and all invariants remain False:
`condition_fixed`, `delivery_proven`, `sent`,
`external_send`, `deleted`, `live_allowed`,
`promotion_authorized`.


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
