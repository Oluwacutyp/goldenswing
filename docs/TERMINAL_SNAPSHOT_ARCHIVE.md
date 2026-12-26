# Terminal snapshot bundle archive

PR #15 captures a bundle, PR #16 verifies one bundle and states
the runbook. This layer keeps the archive honest as bundles
accumulate: demo first, then real, rehearsals in between.

## Layout

One combined JSON file per kept bundle in one directory:

```text
terminal-archive/
  2026-12-26-demo.json     manifest + receipt (+ private snapshot)
  2026-12-26-real.json
  index.json               built by the archive CLI, hashes only
```

A raw snapshot inside a bundle carries login/server. Keep the
whole archive private if any bundle carries one; the audit names
`private_snapshot_storage_owed` whenever a snapshot is present.
The index never contains raw identity or snapshot content.

## Build the index

```bash
python scripts/terminal_snapshot_archive.py \
    --archive-dir terminal-archive --build-index \
    --out terminal-archive/index.json
```

Entries are capture-ordered and hash-chained: each entry binds
the previous entry hash, so deleting, inserting, reordering, or
editing an entry breaks the chain by name. The builder refuses
to backdate an index before the last capture it indexes.
Building an index blesses nothing — each entry records that
bundle's verdict at capture, blocked and inconsistent included.
Exit 0 only when every indexed bundle was complete at capture.

## Audit the archive

```bash
set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
python scripts/terminal_snapshot_archive.py \
    --archive-dir terminal-archive \
    --index terminal-archive/index.json \
    --require-index --require-live-demo
```

Each bundle is re-verified **at its own capture time**. Archived
bundles are expected to be expired by audit time; expiry is
counted (`expired_at_audit`), not treated as tampering. On top
of the per-bundle verdicts the audit checks what one bundle
cannot see:

- **Demo before real.** The first real live bundle needs a
  complete live demo bundle captured strictly earlier and
  re-verified at its capture. Same-instant, later, contest, or
  rehearsal demo bundles do not satisfy it.
- **Duplicates and collisions.** The same bundle twice blocks;
  the same manifest or receipt hash bound to a different bundle
  is inconsistent.
- **Continuity.** Login/server HMAC changes inside one
  environment block by name (demo → real legitimately changes
  account). Symbol changes block; broker suffixes
  (`XAUUSD.m`) are the same instrument.
- **Declared bounds.** `--max-gap-seconds` and
  `--max-retention-seconds` block by name when exceeded. The
  audit is read-only: it never deletes, rotates, or rewrites a
  bundle or the index. Retention is the owner's decision.
- **Index agreement.** Missing bundles, unindexed bundles,
  edited or re-hashed entries that disagree with the bundles,
  broken chains, and backdated or future-dated indexes are
  inconsistent by name.
- **Snapshot recomputation.** `--require-snapshot-recompute`
  demands every complete bundle carry its private snapshot and
  verify by full recomputation with the identity key.

Exit codes: 0 archive complete, 3 blocked or inconsistent,
2 usage/unreadable input. Inputs are size-capped, regular-file,
no-follow; duplicate JSON keys and NaN/Infinity are refused.

## Honesty bound

Hashes are unkeyed and `source` is self-declared, so a
hand-forged archive of live-shaped bundles can audit consistent
without ever touching a terminal. That is tested explicitly.
The audit proves consistency at capture, chronology, continuity,
and index agreement — never capture authenticity.
`live_allowed` and `promotion_authorized` are always False.
Live proof remains the host run itself: demo first, on the
Windows terminal, bundles kept and archived.
