# Terminal Snapshot Runbook — demo first, read-only, verify the bundle

Evidence lane only. A complete live bundle is **consistency
only**: it shows the kept manifest/receipt (and snapshot, when
supplied) agree with each other and are fresh. It does **not**
prove a terminal snapshot was captured -- the hashes are
unkeyed and `source` is self-declared, so a rehashed forgery
by someone holding the identity key (or verified without one,
named `receipt_binding_hmac_unverified` owed) can be complete;
without the key a forger fails the receipt binding HMAC check (`claim_scope=
consistency_only_not_capture_authenticity`,
`capture_authenticity_proven=false` in every verdict). It never
sets `live_allowed`, `promotion_authorized`, `sent`,
`external_send`, or `deleted`. Forecast/execution gates own any
trading decision. Where this runbook disagrees with
`OWNER_RULINGS.md`, the rulings win.

## Sequence

1. **Host preflight.** On the Windows host, open the MT5
   terminal and log in **by hand, demo first**. No script in
   this lane takes, asks for, or sends credentials; capture
   attaches to the already logged-in terminal. Account
   environment derives from `trade_mode` (0 demo / 1 contest /
   2 real) and is never blurred.
2. **Identity key from the environment only.** Set
   `GS_TERMINAL_IDENTITY_KEY` to a long (>=32-byte) random
   secret in the
   host environment. The verifier only accepts identity-key
   variable names matching `GS_*_IDENTITY_KEY`; any other
   `--identity-key-env` name is refused exit 2. It HMAC-binds
   login/server in the manifest. It is never an argv value and
   never written into the bundle. Without it the manifest
   blocks named (`identity_key_missing`). After a key
   rotation, `--prev-identity-key-env` (default
   `GS_TERMINAL_PREV_IDENTITY_KEY`) verifies old-generation
   bundles verify-old only. Rotation day: a demo captured
   under the retired generation may prove a real bundle
   under the active generation only with a dual-signed
   demo rebind proof (`--rebind-proof <path>`, repeatable,
   max 16; `make_demo_key_rebind_proof` binds the exact
   demo/real bundle hashes and identity HMACs, both
   environments named) plus `--allow-demo-identity-change`
   declared separately. The verdict scope is
   `demo_bundle_reverified_rebind_attested`, an
   active-generation demo capture stays owed, and archive
   current-evidence / live-provenance minting still
   require that re-capture. A non-covering proof blocks
   by name; same-environment transition proofs never
   cover demo-first.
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

   Require `status=complete` (consistency only, see above),
   `proof_level=live_terminal`, `environment=demo`. Add
   `--snapshot <path>` with the same identity key in the
   environment for full recomputation; without it the verdict
   scope is named `manifest_receipt_consistency_only` and
   recomputation is owed, not claimed. The receipt symbol must
   match the manifest symbol **exactly** (`XAUUSD` is not
   `XAUUSD.m` or `XAUUSD-USD`), capture calls must follow the
   producer order without repeats, and findings are capped and
   never echo secret/identity values (raw `login`/`server` keys
   outside the private snapshot are refused case-insensitively).
6. **Real only after demo.** Capture the real-environment
   bundle the same way, then verify it **with the demo bundle
   supplied**; the verifier re-verifies the demo bundle. A demo
   hash alone **blocks** exit 3
   (`demo_proof_hash_only_not_proof`) -- a random 64-hex string
   is not a demo. The demo bundle must be captured **before**
   the real bundle and no more than 86400s before it (freshness
   is judged demo-to-real, so a legit demo older than the 900s
   bundle expiry still counts, an ancient or later one does
   not), and it must bind to the real bundle: same exact
   symbol, same `server_hmac`, same `login_hmac`. A different
   symbol/server/login, or a missing binding field, blocks by
   name. The manifest/receipt pair binding is exact: the
   manifest carries `producer_receipt_hash`, the receipt
   carries `manifest_hash`, `manifest_binding_hash` and
   `receipt_binding_hmac` (checked when a valid >=32-byte
   identity key is supplied; a short key blocks named
   `identity_key_too_short`, no key names the HMAC unverified
   owed). The identity binding HMAC (v2) also binds
   source, captured_at, and producer_receipt_hash, so a
   non-key-holder identity splice across captures fails
   by name; v1 bindings dual-accept as owed
   (`identity_binding_v1_source_capture_receipt_unbound`)
   and are never retention-actionable. A demo/real pair whose logins legitimately differ
   blocks named here unless the caller explicitly declares
   the identity change (`allow_demo_identity_change`, the
   archive layer's `--allow-demo-identity-change`), which is
   named in `owed` and the demo scope -- never silent, and
   exact symbol/chronology still bind. The demo must be
   strictly earlier than the real capture (same-instant
   blocks `demo_not_strictly_before_real`). The demo gap
   window defaults to 86400s; a caller-declared wider window
   (the archive's 7-day/continuity declarations) is echoed
   as `demo_first.max_gap_seconds` and remains archive
   evidence only. Every scope binds the exact demo into the
   signed verdict (`demo_bundle_hash`, `demo_captured_at`,
   `demo_key_id`); live-provenance minting requires that
   exact shape, gap/max-gap within the 86400s runbook
   window, the gap recomputing from the two capture
   instants, the demo on the active key generation, and
   owed/scope agreement on any declared identity change.
   Legacy verdicts without the bound demo fields refuse
   minting -- re-verify, never relabel.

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

- `complete` — internally consistent only, never proof of
  capture; proof level is `rehearsal` (fake terminal, never
  live) or `live_terminal`. With `--require-live`, only
  `live_terminal` exits 0.
- `blocked` — honestly blocked, stale, or gated (producer
  findings, wrong environment, demo-first unmet, require-live
  unmet), each named.
- `inconsistent` — tampered or self-contradicting: hash
  mismatch, manifest/receipt disagreement, forbidden or
  out-of-order calls, trade calls, raw identity or
  secret-shaped keys outside the private snapshot, snapshot
  recomputation mismatch, or any live/promotion claim.

Exit codes: `0` complete (and live if required), `3` blocked
or inconsistent (including a hash-only demo claim), `2` usage /
unreadable input. Inputs are size-capped regular files opened
non-blocking and no-follow where the platform supports it
(POSIX `O_NOFOLLOW`); on Windows there is no `O_NOFOLLOW`, so a
pre-open symlink check applies and a narrow swap race remains --
keep evidence in a private directory (this scope is also named
in the verdict `platform_scope`). Duplicate JSON keys (never
echoed), NaN/Infinity, deep nesting, huge integers, and FIFOs
are refused named, never a crash or hang. `--runbook` combined
with any verify flag is refused exit 2. `--out` refuses to
overwrite any input file or any existing non-verdict file, and
writes via a unique O_EXCL temp file, so a planted predictable
`.tmp` symlink is never followed.

## Honesty bound

Manifest/receipt hashes are unkeyed checksums and `source` is
self-declared: a hand-forged, rehashed bundle from someone
holding the identity key (or verified with no key, HMAC named
unverified owed) can be *consistent* and exit 0 `complete`
without touching a terminal; a forger without the key fails
`receipt_binding_mismatch:receipt_binding_hmac`.
That is why `complete` is downgraded to consistency only in
this doc and in every verdict. The verifier checks consistency,
freshness, read-only call shape/order, demo-first chronology
and binding, and — with snapshot + identity key —
recomputation. It cannot prove capture authenticity. Live
proof remains the host run itself: demo first, on the Windows
terminal, bundle kept. Until that run happens, live capture is
unproven, and a fixture is never live.
