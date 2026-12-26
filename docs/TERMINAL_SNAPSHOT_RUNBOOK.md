# Terminal Snapshot Runbook — demo first, read-only, verify the bundle

Evidence lane only. A complete live bundle proves a terminal
snapshot was captured consistently and freshly; it never sets
`live_allowed` or `promotion_authorized`. Forecast/execution
gates own any trading decision. Where this runbook disagrees
with `OWNER_RULINGS.md`, the rulings win.

## Sequence

1. **Host preflight.** On the Windows host, open the MT5
   terminal and log in **by hand, demo first**. No script in
   this lane takes, asks for, or sends credentials; capture
   attaches to the already logged-in terminal. Account
   environment derives from `trade_mode` (0 demo / 1 contest /
   2 real) and is never blurred.
2. **Identity key from the environment only.** Set
   `GS_TERMINAL_IDENTITY_KEY` to a long random secret in the
   host environment. It HMAC-binds login/server in the
   manifest. It is never an argv value and never written into
   the bundle. Without it the manifest blocks named
   (`identity_key_missing`).
3. **Declare the broker-server UTC offset.** MT5 tick times
   are server wall time. Pass the server's offset from UTC via
   `--server-utc-offset-seconds`; a wrong offset blocks as
   tick stale/future instead of passing silently.
4. **Read-only capture (demo).**

   ```powershell
   python scripts\terminal_snapshot.py --symbol XAUUSD `
       --initialize --server-utc-offset-seconds <declared-offset> `
       --out terminal-manifest-demo.json `
       --receipt-out terminal-receipt-demo.json --require-live
   ```

   Only read-only MT5 calls are reachable; the receipt lists
   every call made and `trade_calls_made` must be 0. The raw
   snapshot (login/server) is written only with explicit
   `--snapshot-out`; keep it private.
5. **Verify the demo bundle before trusting it.**

   ```powershell
   python scripts\terminal_snapshot_runbook.py `
       --manifest terminal-manifest-demo.json `
       --receipt terminal-receipt-demo.json `
       --expected-environment demo --require-live
   ```

   Require `status=complete`, `proof_level=live_terminal`,
   `environment=demo`. Add `--snapshot <path>` with the same
   identity key in the environment for full recomputation;
   without it the verdict scope is named
   `manifest_receipt_consistency_only` and recomputation is
   owed, not claimed.
6. **Real only after demo.** Capture the real-environment
   bundle the same way, then verify it **with the demo bundle
   supplied**; the verifier re-verifies the demo bundle, it
   does not trust a hash alone (a hash-only claim is reported
   `demo_bundle_reverify_owed`).

   ```powershell
   python scripts\terminal_snapshot_runbook.py `
       --manifest terminal-manifest-real.json `
       --receipt terminal-receipt-real.json `
       --demo-manifest terminal-manifest-demo.json `
       --demo-receipt terminal-receipt-demo.json `
       --expected-environment real --require-live
   ```

7. **Expiry.** A bundle is fresh for 900 seconds. Re-capture
   instead of reusing a stale bundle; the verifier blocks
   expired bundles named (`manifest_expired`).

## Verdicts

- `complete` — internally consistent; proof level is
  `rehearsal` (fake terminal, never live) or `live_terminal`.
  With `--require-live`, only `live_terminal` exits 0.
- `blocked` — honestly blocked, stale, or gated (producer
  findings, wrong environment, demo-first unmet, require-live
  unmet), each named.
- `inconsistent` — tampered or self-contradicting: hash
  mismatch, manifest/receipt disagreement, forbidden or
  out-of-order calls, trade calls, raw identity or
  secret-shaped keys outside the private snapshot, snapshot
  recomputation mismatch, or any live/promotion claim.

Exit codes: `0` complete (and live if required), `3` blocked
or inconsistent, `2` usage / unreadable input (size-capped,
regular-file, no-follow where supported; duplicate JSON keys
and NaN/Infinity refused).

## Honesty bound

Manifest/receipt hashes are unkeyed checksums and `source` is
self-declared: a hand-forged bundle can be *consistent* without
touching a terminal. The verifier proves consistency,
freshness, read-only call shape, demo-first ordering, and —
with snapshot + identity key — recomputation. It cannot prove
capture authenticity. Live proof remains the host run itself:
demo first, on the Windows terminal, bundle kept. Until that
run happens, live capture is unproven.
