#!/usr/bin/env python3
"""Prove the research harness on real GS data (measurement only).

Population: qm_m15 candidates scanned by the playbook's own batch
path over the MT5 export M15 bars, plus the levels_qm subset (H4
frame threaded in).  Runs, all net of measured per-bar spread:
  1. purged/embargoed walk-forward (3 folds) + hard OOS gate;
  2. leakage checks (no future decisions, no outcome crossing the
     split boundary, zero-friction refusal);
  3. triple-barrier labeling on the real M15 bars;
  4. causal SMC features + truncation-invariance proof at sampled
     bars.
No parameters are tuned on any window; the playbooks run exactly as
shipped.  Usage: python scripts/research_harness_proof.py [export_dir]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_qm import LevelsQMPlaybook
from goldenswing.playbooks.qm_m15 import QMM15Playbook
from goldenswing.research.harness import (
    ExecutionAssumptions,
    OOSGate,
    TripleBarrierLabeler,
    WalkForwardEngine,
    ZeroFrictionError,
    assert_causal,
    assert_no_future_decisions,
    assert_no_outcome_leakage,
    compute_backtest,
    load_mt5_export,
    samples_from_candidates,
    smc_features,
    split_temporal,
)

EXPORT = str(Path.home() / "workspace/gs-mt5-export-20261211")


def main(argv: list[str] | None = None) -> int:
    # --help used to be taken as the export directory name.
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("export_dir", nargs="?", default=EXPORT,
                    help="MT5 export directory")
    args = ap.parse_args(argv)
    if not Path(args.export_dir).is_dir():
        print(f"export dir {args.export_dir} not found",
              file=sys.stderr)
        return 2
    try:
        m15 = load_mt5_export(args.export_dir, "M15")
        h4 = load_mt5_export(args.export_dir, "H4")
    except (OSError, ValueError) as exc:
        print(f"cannot load export: {exc}", file=sys.stderr)
        return 2
    if len(m15) < 1000 or len(h4) < 100:
        print(f"INCONCLUSIVE: M15 {len(m15)} / H4 {len(h4)} bars "
              f"below the proof floors (1000/100).")
        return 3
    print(f"M15 bars={len(m15)} {m15.index[0]} -> {m15.index[-1]} "
          f"spread_usd median={m15['spread_usd'].median():.3f} "
          f"mean={m15['spread_usd'].mean():.3f}")
    print(f"H4 bars={len(h4)} {h4.index[0]} -> {h4.index[-1]}")
    assumptions = ExecutionAssumptions.gs_export()
    ctx = EngineContext(df=m15, states=[], years=1.0, instrument="XAUUSD")

    populations = {}
    qm = QMM15Playbook().candidates(ctx)
    populations["qm_m15"] = samples_from_candidates(qm, m15)
    levels = LevelsQMPlaybook()
    levels.set_h4_frame(h4)
    populations["levels_qm"] = samples_from_candidates(
        levels.candidates(ctx), m15)

    for name, (samples, skipped) in populations.items():
        print(f"\n== {name}: samples={len(samples)} skipped={skipped}")
        print("  all:", compute_backtest(samples, assumptions).summary())
        wf = WalkForwardEngine(assumptions).validate(
            samples, name, n_splits=3)
        print(wf.summary())
        gate = OOSGate(assumptions).evaluate(samples, name)
        print(gate.summary())
        # Leakage checks on the same split the gate used.
        split = split_temporal(samples)
        assert_no_future_decisions(split.train, split.val_start,
                                   label=f"{name} train")
        assert_no_outcome_leakage(split.train, split.val_start,
                                  label=f"{name} train")
        assert_no_outcome_leakage(split.validation, split.oos_start,
                                  label=f"{name} validation")
        print(f"  leakage checks OK (purged={split.purged} "
              f"embargoed={split.embargoed})")

    # Zero-friction refusal must fire.
    try:
        WalkForwardEngine(ExecutionAssumptions()).validate(
            populations["qm_m15"][0], "qm_m15")
        print("\nZERO-FRICTION REFUSAL FAILED TO FIRE")
        return 1
    except ZeroFrictionError as exc:
        print(f"\nzero-friction refusal OK: {exc}")

    # Triple-barrier labeling on real bars.
    labeler = TripleBarrierLabeler()
    labeled = labeler.label_bars(m15)
    print("\ntriple-barrier M15:", labeler.compute_metrics(labeled).summary())

    # Causal SMC features + truncation proof.
    feats = smc_features(m15)
    idx = sorted({i for i in (100, 1000, 5000, 12000, len(m15) - 1)
                  if 0 <= i < len(m15)})
    checked = assert_causal(smc_features, m15, idx)
    print(f"smc_features: {feats.shape[0]}x{feats.shape[1]} "
          f"causality truncation-invariant at bars {checked}")
    print("feature means:\n", feats.mean(numeric_only=True).round(4).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
