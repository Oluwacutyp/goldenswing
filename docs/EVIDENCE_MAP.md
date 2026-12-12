# Evidence map — what actually decides, what is only recorded

Rewritten 2026-12-12 (stale-numbers audit). The previous version
(2026-10-26) carried a hand-maintained per-playbook table that
had rotted to a fraction of the registry, claimed the range
family was shadow, claimed no census family could vote, and
claimed the chart terminal did not exist. All four were stale.
This file now states only what does not rot, and points at the
computed surfaces for everything countable.

## Where the live map is (computed, never hand-counted)

- Machine-readable twin: `goldenswing/execution/evidence_map.py`
  (`PLAYBOOK_EVIDENCE`, one row per registered playbook;
  coverage of the full registry is test-pinned, so a new
  playbook without a map row fails the suite).
- Human surface: the signal web's evidence section and the
  terminal's `/evidence` (`goldenswing/charts/evidence_surface.py`)
  — verdict line, counts, census states and per-playbook rows
  are all derived from the map itself at render time.
- Registry (who exists, which route, which clock):
  `goldenswing/execution/playbook_registry.py`. Every playbook
  there is live on demo; there is no shadow tier (owner order
  2026-12-10). The only off-switch is the per-playbook kill
  switch.

## The rules

1. **Census votes only where measurement earned it — today,
   nowhere.** The census families (see
   `execution/census_reads.py` for the list and each family's
   measured reason) are recorded on every evaluation.
   Premium/discount and the named-candle taxonomy earned reads,
   then failed confirmation on the full inversion population in
   the 2026-12-12 re-measure and were demoted to recorded-only.
   `CENSUS_READ_NAMES` is the single source of truth; a family
   re-earns a vote only by re-measurement on fresh data.
2. **A detector's own inputs are its decision inputs**, plus the
   shared trigger-path inputs below. No detector reads another
   playbook's output.

## Shared trigger-path inputs (not any one playbook's detector)

- Asymmetry score (`live/asymmetry.py`) — the decision number.
- Hard lines only: declaration gates + manipulation filter,
  geometry floor, friction gate.
- Per-style score floor (style/family, not a flat `min_score`).
- Journey/zone context (zone behind the setup, magnet, journey
  geometry).
- Structural D1 bias — weighed as evidence, **never a veto**
  (the sweep_reversal detector's own daily-bias veto is its
  declared gate, `daily_veto=True`, not the shared path's).
- Order-path invariants outside any model: friction gate,
  margin, RiskPool, max drawdown / positions / losses.
- Funding events earn a held position's breakeven (management),
  never an entry.

## What this map does not claim

- NO-SETUP is a valid outcome, not a broken detector. This map
  says what each playbook *would* consume, not that any of them
  is profitable or calibrated.
- Forecast status is not part of this map. The forecast is
  offline and its governance gate currently fails
  (`live_allowed: False`); `/status` answers for a given box.
