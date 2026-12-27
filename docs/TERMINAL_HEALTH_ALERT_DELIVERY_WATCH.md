# Terminal health alert delivery audit-watch / escalation audit

The delivery layer audits one alert decision's declared
delivery/ack evidence and emits a hash-bound audit receipt;
it never sends. This layer watches successive delivery
audit receipts: given the current receipt and the previous
receipt, what changed, and does the change itself owe
escalation? It is read-only over receipts. There is no
send, notify, page, ack, delete, rotate, or rewrite mode
and no such flag in the CLI; escalation is a named
recommendation (`none` / `monitor` / `escalate_owner` /
`page_owner`) in a hash-bound watch receipt, never an
action. Every watch receipt carries `sent: false`,
`external_send: false`, and `deleted: false` (by this
organ), and inputs are never deleted or rewritten.

```sh
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_health_alert_delivery_watch.py watch \
    --current-receipt terminal-archive/delivery-audit-2.json \
    --previous-receipt terminal-archive/delivery-audit-1.json \
    --out terminal-archive/delivery-watch.json
python scripts/terminal_health_alert_delivery_watch.py verify \
    --receipt terminal-archive/delivery-watch.json \
    --current-receipt terminal-archive/delivery-audit-2.json \
    --previous-receipt terminal-archive/delivery-audit-1.json
```

Exit 0 = watch complete (no escalation owed and the
current audit is complete; verified likewise); exit 3 =
blocked or inconsistent; exit 2 = usage/unreadable input.
Inputs are size-capped (5 MB), regular-file, no-follow
where supported; duplicate JSON keys and NaN/Infinity are
refused. The identity key is read from the named
environment variable, never argv; only its presence is
bound into the receipt, never its value.

## Trust, stated exactly

- **Both receipts are hash-verified, never trusted.**
  Exact keys, schema, closed vocabularies, internal
  count/finding consistency, deleted/sent/delivery-proven/
  condition-fixed/live/promotion claims, and the
  `delivery_audit_hash` recomputation are checked for the
  current *and* the previous receipt. A tampered previous
  receipt is inconsistent by name and no diff is computed
  against it: a forged baseline cannot manufacture a
  recovery, and a tampered current receipt is a
  `rung_down`, never a quiet pass. Finding strings are
  sealed to the delivery organ's vocabulary (nested
  alert-verify and structural scan findings collapse to a
  named class), so a forged receipt cannot echo arbitrary
  text through the watch receipt.
- **Hash-verified is not authentic.** This organ does not
  re-derive the delivery audit from the health chain (that
  is `verify_health_alert_delivery`), and unkeyed hashes
  mean a forged live-shaped delivery receipt can watch
  clean — tested explicitly. The watch proves change
  consistency over the receipts presented, nothing more.
  `live_allowed` / `promotion_authorized` are always
  `false`.
- **Fixture is not live, still.** A current receipt in
  `fixture_only` state (or carrying the
  fixture-is-not-live finding) raises `fixture_as_live`
  with or without a comparable baseline; fixture records
  never count as delivery in any metric.
- **Ack is not fixed, still.** `condition_fixed` is always
  `false`. An appearing ack is named as not recovery and
  owes `fresh_health_score_to_prove_recovery`; a
  disappearing ack on a still-required alert is an
  `ack_rate_drop` event, not a resolution. Ack rate is
  per-alert (10000 bps present, 0 absent, undefined when
  no delivery was required).
- **Dead letters** are the valid owner-transport
  failed/bounced count. Growth at or past the sealed
  threshold is `dead_letter_growth` even if a later
  attempt delivered and the current audit completed.
- A fingerprint change resets to `baseline` (a new
  condition is not a diff of the old one) with the reset
  named as a warning, unless policy forbids it, when it is
  inconsistent. Broken chronology (previous not strictly
  before current, unless the receipts are identical) is
  inconsistent and never dressed as `no_change`. A current
  receipt older than the sealed age bound is blocked
  owing `fresh_delivery_audit`.

## Events and sealed thresholds

Closed event vocabulary: `baseline`, `no_change`,
`new_finding`, `finding_resolved`, `dead_letter_growth`,
`ack_rate_drop`, `fixture_as_live`, `recovered`
(previous not complete, current complete), `rung_down`
(status, delivery state, or escalation level worsened,
current receipt stale, or current receipt unverified).
`no_change` means no watch threshold crossed and no
finding changed; metric deltas are still recorded.

Thresholds are sealed: the normalized policy
(`dead_letter_growth_threshold` default 1,
`dead_letter_page_threshold` default 3,
`ack_rate_drop_threshold_bps` default 5000,
`max_current_age_seconds` default 86400,
`require_previous`, `allow_fingerprint_change_baseline`)
is bound into the watch receipt hash. `verify` recomputes
at the receipt's own `watched_at` under its sealed policy;
pinning a different policy at verify time is a mismatch,
so thresholds cannot be quietly loosened after the fact.
A forged `recovered`/`no_change`/`baseline`/
`finding_resolved` event, a hidden escalating event, and
deleted/sent/live/promotion/condition-fixed claims are
inconsistent by name. An authentic blocked or
inconsistent watch verifies as exactly that.

`ok` means no escalation is owed by the change and the
current audit is complete — not that the terminal is
healthy, not that a human saw anything, and not that the
condition is fixed.

## Owed

Owner transport to send any recommended escalation,
owner acknowledgement / transport retry / review as the
events name, a fresh health score to prove recovery
whenever an ack is active, and the real host run — demo
first, bundles and receipts kept. That host proof, plus
Breaker and seam review of this layer, remains owed; no
live or promotion claim is made here.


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
