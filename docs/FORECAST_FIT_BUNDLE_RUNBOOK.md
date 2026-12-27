# Forecast fit-bundle runbook (MT5 export → remeasure)

How to produce the first **fit** fresh export bundle and hand it
to remeasure. Fit means fit to measure — never live, never a
promotion. The forecast gate stays **BLOCKED /
`live_allowed=false`** until `p5-gates-v1` passes on at least
one complete fresh block with verified provenance and a causal
pass. Identity binding is an operator-attested claim bound to
the bundle under the identity key; it is not proof the export
was captured from that terminal (capture authenticity owed).

## 0. Prerequisites

- MT5 terminal logged in by hand (demo first). No login or
  password is ever passed to these scripts.
- Identity key in the environment, at least 32 bytes, same key
  the terminal snapshot/evidence path uses so export and
  terminal identities are matchable:

  ```sh
  export GS_TERMINAL_IDENTITY_KEY='<operator-held secret>'
  ```

- A private identity file (never committed, never inside the
  export directory, permissions operator-only). Exact keys:

  ```json
  {
    "terminal_build": 4755,
    "server": "<broker server name>",
    "login": 12345678,
    "environment": "demo",
    "currency": "USD",
    "symbol": "XAUUSDm",
    "digits": 3,
    "point": 0.001
  }
  ```

  `environment` is `demo` / `real` / `contest`, never blurred.
  `point` must equal `10**-digits`; symbol/digits pairing is
  exact (`XAUUSDm`/3 or `XAUUSD`/2, gold only). Bar `spread`
  is in points (integer >= 1), priced at points x point. Login and server reach
  manifests/reports only as HMACs under the identity key.
  Login is numeric: an integer or ASCII digit string (leading
  zeros and stray outer whitespace canonicalise to the same
  account; signs, embedded spaces, unicode digits and
  non-numeric logins refuse by name). Server whitespace
  canonicalises the same way, but case is exact — copy the
  server name from the terminal character for character.
  Canonicalisation is what lets the export identity HMAC
  match the terminal snapshot identity for the same account.
  The pipeline `--out` artifact carries the provenance label
  (`verified` only from a minted fit/live token, otherwise
  `fixture_or_unverified`) and evidence level; an unverified
  artifact states `live_allowed: false` at every level,
  variant verdicts included.

## 1. Export

Export the full MTF stack for the one symbol into a fresh
directory, one file per timeframe, named
`mt5-<TF>-<symbol>.csv` (`M5`, `M15`, `H1`, `H4`, `D1`;
`M30`/`H2` are ignored extras — never required,
never parsed; their presence is recorded as ignored).
The filename symbol must be the identity symbol: a
currency-pair segment that is not the bound gold pair
blocks by name. The export directory holds only the CSVs:
the identity file, manifest, verify report and every
`--out` live outside it, and the CLIs refuse them inside.
Flags are exact and single-use: abbreviated or duplicated
flags refuse (exit 2) instead of silently replacing the
first stated path. Columns: `time` (with timezone
offset — naive broker-local timestamps block), `open`, `high`,
`low`, `close`, `volume`, `spread` (integral points,
full coverage). History must
cover 63 warmup bars before `FRESH_START` on every timeframe
plus fresh bars; audit within 7 days of the last H1 close.
Readiness needs more than warmup: at least 300 purged train
rows before the first complete 168-bar block plus its
24-bar horizon, no trailing forming bar (export after the
bar closes or exclude it), cross-timeframe closes agreeing
at common instants, and no unknown `mt5-*.csv` files in the
directory. Steps 3-4 re-audit at their own clock: verify
and remeasure within the same 7-day window or the bundle
goes stale (`stale_at_verification`). Exact columns are
`time,open,high,low,close,volume,spread` (`tick_volume`/
`real_volume` may ride along; rename tick volume to
`volume` if that is all the terminal exports). Naive
timestamps refuse at ingest, not just at verify. The
identity file must be mode 0600; the loader refuses
group/world-readable identity files by name.

## 2. Ingest manifest

```sh
python scripts/forecast_fresh_ingest.py \
  --export <export-dir> --identity <identity.json> \
  --out <manifest.json> --require-ready
```

Exit 0 with `ready=True` only when sources re-derive from the
export files **and** the export identity binds
(`identity_bound=true` in the manifest). Without `--identity`
or the env key it blocks by name (`export_identity_absent` /
`identity_key_missing_or_short`) — an anonymous bundle is
never ready.

## 3. Independent verification

```sh
python scripts/forecast_export_verify.py \
  --export <export-dir> --manifest <manifest.json> \
  --identity <identity.json> --out <verify-report.json>
```

Exit 0 = `fit_for_remeasure`. The verifier recomputes hashes,
frames, readiness and the bound identity from the raw identity
file + key; the manifest alone never verifies itself. Without
`--identity` it blocks `export_identity_unverified`.

## 4. Remeasure / pipeline

```sh
python scripts/forecast_fresh_remeasure.py \
  --export <export-dir> --manifest <manifest.json> \
  --identity <identity.json> --out <remeasure.json>
```

Only a fit bundle mints verified provenance; anything else
measures as `fixture_or_unverified` with live blocked.
Remeasure exit 0 means an artifact was produced (blocked,
inconclusive and unverified included) — gate automation on
the artifact's `status`/`live_allowed`/provenance, never on
the exit code alone. Pipeline exits 0 when blocks evaluate,
3 on zero blocks.
`--identity` without `--manifest` refuses (exit 2) rather
than measuring as fixture under a bound-provenance belief.
The same `--manifest` + `--identity` pair applies to
`scripts/forecast_fresh_pipeline.py`, whose `--export` is
required (no default export directory) and whose `--out`
must be a new `.json` path outside the export directory;
zero fresh blocks exits 3 (inconclusive) with the report
still written.

Validate a persisted artifact standalone, without an
export or re-evaluation:

```sh
python scripts/forecast_fresh_pipeline.py \
  --check-provenance <artifact.json>
```

Exit 0 = current 33-key provenance verified (state +
payload-clean + attestation under the signing key
generation; `gate_live` in the printed verdict is the
deep gate's own answer, never the stated live claim);
exit 3 = not verified — legacy 17/25/26/29/30/31/32-key/partial label
(re-run to re-mint, never relabel; a recomputing legacy
attestation does not upgrade the shape), honest fixture
(measurement only), key absent/short/rotated, attestation
mismatch, or a live claim the gate refuses; exit 2 =
usage/unreadable/unparseable (duplicate JSON keys,
non-finite constants, symlinks and >1MB files refuse).
The verdict binds to the exact bytes (`artifact_sha256`)
and echoes no artifact strings beyond closed
vocabularies; the verdict names `account_environment`
(demo/real/contest export, real live, null fixture) and
`symbol_name`/`symbol_digits`/`symbol_point` (exact
pairing `XAUUSD`/2/0.01 or `XAUUSDm`/3/0.001, null
fixture) — the friction pricing basis, inside the
attestation — and `terminal_build`, the exact MT5
terminal version that produced the tape (bounded
positive int, null fixture; never `build_sha`, which
names our producer code). Legacy 30-key labels refuse
(`legacy_30key_no_terminal_build`) even when re-signed.
The label also names `identity_binding_version`: exactly
3 on a live label (the spec-bound v3 identity binding;
a pre-v3 token minted when v2 read complete must not
grandfather), null on export (no `identity_binding_hmac`
on that lane; exact identity-block rebind is its guard)
and fixture. Legacy 31-key labels refuse
(`legacy_31key_no_identity_binding_version`) even when
re-signed — re-mint, never relabel. The label also names
`demo_identity_binding_version`: exactly 3 live (the demo
binding generation stated, not implied-by-complete),
null export/fixture. Legacy 32-key labels refuse
(`legacy_32key_no_demo_identity_binding_version`) even
when re-signed.
The payload root also names `friction_spread_source`:
bound symbol point on verified export/live paths,
fixture-default point on fixture frames, absent-column
refusal, or caller-supplied unverified spread. A legacy
root without it refuses as
`legacy_no_friction_spread_source`; never relabel an old
artifact — re-run the producer.
The label also names the capture window:
`evaluated_first_bar_open` beside
`evaluated_last_bar_close` per timeframe, so the graded
span (gaps included) recomputes from the artifact —
rows alone state only the nominal span. Legacy 29-key
labels refuse (`legacy_29key_no_tape_window`) even when
re-signed. Export `captured_at` stays null: there is no
export capture instant to bind (audit/verify clocks are
not capture), so export tape age reads against the cap,
never a fabricated capture time.
Capture authenticity stays unproven in
every outcome; forecast BLOCKED until the gate passes
on fresh blocks.

## 5. Honesty bounds

- Zero fresh blocks = `inconclusive_zero_blocks`, gate metrics
  null, `live_allowed=false`. Recorded, not dressed up.
- A fit bundle + gate PASS on fresh blocks is still not a
  promotion; promotion/live authority is a separate decision.
- Keep the identity file and key off-repo. Every identity
  binding, verify report and persisted verdict is labelled
  with `key_id` (`gsik1-<16 hex>`, a non-secret fingerprint
  naming the key generation). Rotating the key changes the
  key_id and invalidates prior identity bindings, report
  attestations and verdict attestations — they refuse by
  label, never relabel. After rotation: re-ingest (rebind
  identity under the new key), re-verify, re-measure.
  Terminal-snapshot identity HMACs carry the same key_id
  label (manifest + receipt binding + runbook verdict +
  archive index entries + continuity identity blocks), so
  rotation reads as a named generation change there too,
  never an identity change; legacy unlabelled bundles are
  unknown generation. Re-capture terminal evidence in the
  same rotation, and never compare HMACs across
  generations. A live verdict from a rotated-out
  generation refuses to mint provenance, and minting
  requires the verdict's own HMAC (`verdict_hmac`, signed
  by `verify_bundle` under the matching generation) —
  a copied public key_id label mints nothing. The signed
  verdict also binds the exact evaluated frames
  (`frame_sources` per timeframe inside `verdict_hmac`;
  absent = owed `verdict_frames_unbound`, mint refuses),
  so a genuine verdict cannot bless swapped tape.
  Rotation-spanning archives verify with an operator-pinned
  key map (`identity_key_map(active, *previous)`;
  `GS_TERMINAL_PREV_IDENTITY_KEY` in the runner): retired
  keys verify old bundles only, signing/minting stays
  active-generation-only, unknown generations block by
  name. A generation transition is accepted only with a
  dual-signed rebind proof (`make_key_rebind_proof`,
  both keys, exact identity HMACs either side) —
  operator attestation, never capture authenticity and
  never a substitute for demo-first re-capture. The
  proof's bundle hashes are authority, not decoration:
  they must equal the exact transition bundles, the
  symbol must match, `rebound_at` must fall between the
  two captures, and one proof covers at most one
  transition per audit (replay, including a copy,
  refuses). An archive with labelled bundles but no
  active-generation bundle blocks
  `archive_no_active_generation_bundle` — retired-key
  history never completes as current evidence, proof
  supplied or withheld; an archive whose latest labelled
  record in any environment fell back to a retired
  generation (or is unlabelled) blocks
  `archive_latest_record_not_active_generation` /
  `archive_latest_record_generation_unknown` with a fresh
  active-generation capture owed — any-active is not
  enough, and post-rotation archives do not complete
  until the demo is re-captured under the new generation.
  Rotation finding classes survive the health/alert/
  delivery/watch chain by closed name (delivery warnings,
  watch baseline declaration), never as a silent baseline
  reset or recovery. Archive/retention/runbook CLIs
  pin active/prev env names and refuse prev-without-
  active, prev==active, and proof-without-map; the
  runbook CLI threads `--prev-identity-key-env`
  (verify-old) and refuses a PREV name as the active
  key. Demo-old + real-new demo-first is accepted in
  the core verifier only with a dual-signed demo rebind
  proof (`make_demo_key_rebind_proof`, distinct schema
  naming demo->real, exact bundle hashes/HMACs either
  side, strict demo < rebound_at < real, runbook gap
  cap, v3 spec-bound identity binding both sides) plus the
  demo/real identity-change declaration; scope is named
  rebind-attested and an active-generation demo capture
  stays owed. That acceptance is core consistency only:
  archive latest-record current-evidence still blocks
  until the demo is re-captured under the new
  generation, and `mint_live_provenance` scope-allowlists
  against the rebind scope, so no live token mints from
  it. Same-environment proofs never cover demo-first.
  Clearing the archive takes both proofs (demo proof plus
  same-environment demo-old -> demo-recap proof; see
  TERMINAL_SNAPSHOT_ARCHIVE.md), and minting then needs a
  fresh real capture after the recap demo, verified
  against the active demo -- recapture alone never mints.
- A minted live token's persisted provenance label (25
  keys, inside the attestation HMAC) also names the exact
  demo that authorised it: `demo_scope`,
  `demo_bundle_hash`, `demo_captured_at`, `demo_key_id`,
  `demo_gap_seconds`, `demo_max_gap_seconds` and
  `demo_identity_change_declared` beside the real
  `captured_at`, so consumers recompute the demo-first
  precondition (strictly-earlier demo, ceiled gap inside
  the 86400s window, same key generation, declared-change
  fields agreeing with scope) instead of trusting the
  mint. Export/fixture labels carry nulls/empty there; a
  demo dressed onto them, or a legacy 17-key label with
  no demo fields, refuses verified state — re-mint,
  never relabel.
- Every persisted verdict/artifact names the evaluated
  tape: `cap_timestamp` (decision clock), per-timeframe
  `evaluated_frame_sources_sha256`, `evaluated_rows` and
  `evaluated_last_bar_close` after the cap, inside the
  attestation HMAC. Bound (uncapped) frame hashes alone
  never describe a capped grading; recomputation replays
  the recorded cap. A live claim expires with its cap
  and its tape: producer, remeasure artifact (variant
  level too), causal verifier and `fresh_gate_live` all
  refuse a cap older than one block plus horizon (192h),
  a last bar (any timeframe) lagging the cap by more
  than 96h, or a last bar older than 192h at check time
  (cap+lag cannot compose to a ~12-day-old tape), so
  neither a cherry-picked decision clock nor a fresh
  clock over a stale/Franken tape can keep a PASS live.
  Historical numbers at a stated cap stay reproducible;
  only the live statement ages out. The receipt carries
  `receipt_binding_version` (2 iff labelled, 1 iff
  unlabelled; a labelled receipt without a stated
  version blocks by name) and its `key_id` is inside
  the full binding-HMAC domain
  (`goldenswing-terminal-receipt-binding-v2:<key_id>:...`);
  legacy unlabelled receipts keep the v1 domain as
  unknown generation. Snapshot recompute normalizes
  only a valid in-window `built_at`/`age_seconds`
  difference (named owed), never findings.
- The export token is bound to canonical hashes of the
  exact frames parsed from the verified bundle bytes, per
  timeframe; evaluating swapped or TF-permuted frames
  downgrades provenance to `fixture_or_unverified`.
- Demo-first: bind a demo account identity and prove the whole
  chain before any real-account bundle is measured.
- Operator demo-field check: this export lane mints
  export provenance only, so `demo_scope=None` here is
  correct and final — a live demo label appears only in
  the runner journal (TERMINAL_SNAPSHOT_RUNBOOK.md
  step 8), never in a pipeline/remeasure artifact. The
  pipeline and remeasure
  summary lines print `provenance`, `verified`,
  `demo_scope`, `demo_identity_change_declared` and
  `account_environment` (pipeline also
  `demo_gap_seconds`); ingest/verify summaries print
  `account_environment` too. All four summaries print
  `symbol=`/`symbol_digits=`/`symbol_point=`/
  `terminal_build=`; pipeline/remeasure summaries also
  print `identity_binding_version=`/`demo_identity_binding_version=` and also
  print `friction_spread_source=` — check the
  point matches the symbol (0.01 XAUUSD, 0.001 XAUUSDm)
  and the build is the terminal version you captured on
  before trusting any friction number. Export runs must read
  `demo_scope=None`, an empty declared list, and the
  bound account environment (`demo`/`real`/`contest`) —
  a demo-account fit export must never read as a
  real-account one; fixture runs read
  `account_environment=None`; a live label must name its
  demo scope and any declared identity-change fields on
  that line with `account_environment=real`, matching
  the artifact's 33-key provenance block and the
  terminal verdict's `demo_first`. If the summary and
  artifact disagree, or the block is a legacy 17/25/26/29/30/31/32-key
  label, treat the run as unverified and re-mint.
