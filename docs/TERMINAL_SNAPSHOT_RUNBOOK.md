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
   owed). The identity binding HMAC (v3) also binds
   source, captured_at, producer_receipt_hash, and the
   canonical symbol quoting spec (digits/point), so a
   non-key-holder identity splice across captures -- or
   into a same-name manifest at a different digits/point
   -- fails by name; v1/v2 bindings dual-accept as owed
   (`identity_binding_v1_source_capture_receipt_unbound`,
   `identity_binding_v2_symbol_spec_unbound`), verify
   blocked not-actionable, and are never complete,
   retention-actionable, or rebind-mintable. A demo/real pair whose logins legitimately differ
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
   `demo_key_id`, `demo_identity_binding_version`); live-provenance minting requires that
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
       --expected-environment real --require-live `
       --out verdict-real.json
   ```

   Declared-change variant (demo/real login or server
   legitimately differ): add
   `--allow-demo-identity-change` to that command **and**
   set `GS_FORECAST_ALLOW_DEMO_IDENTITY_CHANGE=1` in the
   runner environment at step 8 — both declarations are
   required, either alone fails at the other stage.
   Rotation variant: add `--rebind-proof <proof.json>`
   (minted by `scripts/terminal_rebind_proof.py`, see its
   `--help`) plus `--allow-demo-identity-change`; scope
   `demo_bundle_reverified_rebind_attested` is archive
   evidence only and **never mints** — recapture the demo
   under the active generation, then a fresh real bundle,
   before step 8. Passing scopes:
   `demo_bundle_reverified_bound` (mint-eligible),
   `demo_bundle_reverified_identity_change_declared`
   (mint-eligible, declared fields named in `owed` and
   the summary), `demo_bundle_reverified_rebind_attested`
   (never mints). The summary line is on stderr.

7. **Expiry.** A bundle is fresh for 900 seconds. Re-capture
   instead of reusing a stale bundle; the verifier blocks
   expired bundles named (`manifest_expired`).
8. **Hand the pair to the runner, then check the demo
   fields.** Set the step-8 environment in the **runner
   service** environment and restart the runner *before*
   capturing: the gate re-evaluates on fresh-block
   triggers, minting requires the real capture to be
   <=900s old at evaluation, and env set in an operator
   shell after runner start is never seen. Time capture
   inside the evaluation window; a bundle that expires
   unattempted mints nothing. Assemble each combined
   bundle from the kept pair (PowerShell):
   `@{manifest=Get-Content -Raw terminal-manifest-real.json|ConvertFrom-Json;receipt=Get-Content -Raw terminal-receipt-real.json|ConvertFrom-Json}|ConvertTo-Json -Depth 32|Set-Content terminal-bundle-real.json`
   (same for demo; no `snapshot` member — raw login/
   server stays in the private snapshot file only). The forecast fresh gate mints `mt5_live`
   provenance only from combined bundle files named by
   environment: `GS_FORECAST_TERMINAL_BUNDLE` (real) and
   `GS_FORECAST_TERMINAL_DEMO_BUNDLE` (demo), each a JSON
   object `{"manifest": ..., "receipt": ...}` (add
   `"snapshot"` only in the private copy), plus
   `GS_TERMINAL_IDENTITY_KEY`. A declared demo/real
   login/server change additionally requires
   `GS_FORECAST_ALLOW_DEMO_IDENTITY_CHANGE=1` exactly
   (`0`/unset = bound identity required; any other value
   refuses minting by name) — the waiver is never
   inferred. The runner pins `expected_environment=real`
   and logs a named `forecast live provenance refused:`
   warning with `reason=` (closed `MINT_REFUSAL_REASONS`
   enum, e.g. `bundle_age_outside_900s`),
   verdict status, `demo_scope`, findings
   and owed when minting fails; silence plus a fixture
   label is not a pass. After a gate evaluation, check
   the journaled `forecast_fresh_gate` payload's
   33-key `provenance`: `demo_scope`,
   `demo_bundle_hash`, `demo_captured_at`, `demo_key_id`,
   `demo_gap_seconds`, `demo_max_gap_seconds` and
   `demo_identity_change_declared` must match the step-6
   verdict by crosswalk — `demo_scope`=`demo_first.scope`,
   `demo_gap_seconds`=`demo_first.gap_seconds`,
   `demo_max_gap_seconds`=`demo_first.max_gap_seconds`,
   hash/captured/key same names under `demo_first`,
   declared list = the `demo_identity_change_declared:`
   owed entries, real `captured_at` = verdict root
   `captured_at`, and `symbol_name`/`symbol_digits`/
   `symbol_point` = verdict `symbol`/`symbol_digits`/
   `symbol_point` (exact pairing `XAUUSD`/2/0.01 or
   `XAUUSDm`/3/0.001; a verdict naming only the symbol
   refuses minting as `symbol_point_unbound` — friction
   cannot price from a name alone), and `terminal_build`
   = verdict `terminal_build`, the exact MT5 terminal
   version from the manifest terminal object (a verdict
   naming no build refuses minting as
   `terminal_build_unbound`; never `build_sha`, our
   producer code), and `identity_binding_version` =
   verdict `identity_binding_version`, exactly 3 (the
   spec-bound v3 binding that recomputed; the verdict
   surfaces 3/2/1/0, null unverified/mismatch, and a
   verdict naming no version or a legacy generation
   refuses minting as
   `identity_binding_version_unbound` — a stored pre-v3
   token never grandfathers), and
   `demo_identity_binding_version` =
   `demo_first.demo_identity_binding_version`, exactly 3
   (the demo binding generation stated in the signed
   verdict, not implied-by-complete; a verdict naming no
   demo version or a legacy demo generation refuses
   minting as `demo_identity_binding_version_unbound`);
   `evaluated_first_bar_open`/`evaluated_last_bar_close`
   name the graded capture window per timeframe (first
   opens cap-invariant; captured-minus-close lag
   recomputes in the checker, span/lag never stored);
   compare capture *instants*, not
   strings (canonical UTC respelling is expected). The
   CLI summary line (stderr) prints them; a declared-change scope with an empty declared
   list, an `account_environment` other than `real`
   on the live label, or any legacy 17/25/26/29/30/31/32-key label, is refused
   state —
   re-verify and re-mint, never relabel. Forecast stays
   BLOCKED / `live_allowed=false` until the gate passes.
   Force re-evaluation: the gate otherwise re-runs only on
   a new complete block, which can outlive the 900s bundle
   window. Set `GS_FORECAST_FORCE_FRESH_GATE=<fresh-nonce>`
   (1-64 printable non-space chars, not a secret) in the
   runner environment before start; the next cycle
   re-evaluates once and persists the consumed nonce, so
   bump the nonce for each retry. Invalid values refuse by
   name and force nothing.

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
