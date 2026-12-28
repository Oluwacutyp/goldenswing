#!/usr/bin/env python3
"""Prove the research harness on real GS data (measurement only).

Population: qm_m15 candidates scanned by the playbook's own batch
path over the MT5 export M15 bars, plus the levels_qm subset (H4
frame threaded in).  Runs, all net of measured per-bar spread (charged once:
the QM flat $0.24 precharge is restored to gross first):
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
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_qm import LevelsQMPlaybook
from goldenswing.playbooks.qm_m15 import QMM15Playbook
from goldenswing.research.harness import (
    CANDIDATE_SKIP_REASONS,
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
    samples_from_candidates_detailed,
    smc_features,
    split_temporal,
)

EXPORT = str(Path.home() / "workspace/gs-mt5-export-20261211")


def main(argv: list[str] | None = None) -> int:
    # --help used to be taken as the export directory name.
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("export_dir", nargs="?", default=EXPORT,
                    help="MT5 export directory")
    args = ap.parse_args(argv)
    if not str(args.export_dir).strip():
        print("export_dir must not be blank", file=sys.stderr)
        return 2
    _exp = Path(args.export_dir)
    _abs = _exp if _exp.is_absolute() else Path.cwd() / _exp
    if _exp.is_symlink() or any(p.is_symlink()
                                for p in _abs.parents) \
            or not _exp.is_dir():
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
    for label, frame in (("M15", m15), ("H4", h4)):
        cols = ("open", "high", "low", "close")
        if not all(c in frame.columns for c in cols) \
                or not frame.index.is_monotonic_increasing \
                or frame.index.has_duplicates:
            print(f"INCONCLUSIVE: {label} frame is missing "
                  "columns or its index is not strictly "
                  "increasing — a shuffled export is lookahead.")
            return 3
        for col in cols:
            values = frame[col]
            if not values.map(
                    lambda v: type(v) in (int, float)
                    and math.isfinite(float(v))
                    and float(v) > 0).all():
                print(f"INCONCLUSIVE: {label} {col} carries "
                      "non-finite/non-positive bars.")
                return 3
        if (frame["high"] < frame["low"]).any() \
                or (frame["open"] > frame["high"]).any() \
                or (frame["open"] < frame["low"]).any() \
                or (frame["close"] > frame["high"]).any() \
                or (frame["close"] < frame["low"]).any():
            print(f"INCONCLUSIVE: {label} carries impossible OHLC.")
            return 3
        from datetime import datetime, timedelta, timezone
        last = frame.index[-1]
        last = last.to_pydatetime() if hasattr(
            last, "to_pydatetime") else last
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last > datetime.now(timezone.utc) + timedelta(days=1):
            print(f"INCONCLUSIVE: {label} is future-stamped.")
            return 3
    if "spread_usd" not in m15.columns:
        print("INCONCLUSIVE: M15 export carries no spread_usd — "
              "friction cannot be proven from this export.")
        return 3
    spread = m15["spread_usd"]
    if not spread.map(
            lambda v: isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(float(v)) and float(v) > 0).all():
        print("INCONCLUSIVE: spread_usd carries non-finite/"
              "non-positive values — friction is unproven.")
        return 3
    print(f"M15 bars={len(m15)} {m15.index[0]} -> {m15.index[-1]} "
          f"spread_usd median={m15['spread_usd'].median():.3f} "
          f"mean={m15['spread_usd'].mean():.3f}")
    print(f"H4 bars={len(h4)} {h4.index[0]} -> {h4.index[-1]}")
    assumptions = ExecutionAssumptions.gs_export()
    span_years = ((m15.index[-1] - m15.index[0]).total_seconds()
                  / 86400.0 / 365.25)
    if not math.isfinite(span_years) or span_years <= 0:
        print("INCONCLUSIVE: export span is not positive.")
        return 3
    ctx = EngineContext(df=m15, states=[], years=span_years,
                        instrument="XAUUSD")

    populations = {}
    qm = QMM15Playbook().candidates(ctx)
    # QM/levels outcomes stamp producer-emitted gross per
    # trade; no caller scalar — measured per-bar spread
    # replaces the producer charge exactly once.
    # Candidate counts retained: samples + reasons must
    # reconcile against the population, or a regression
    # dropping candidates with all-zero reasons passes.
    populations["qm_m15"] = (
        *samples_from_candidates_detailed(qm, m15), len(qm))
    levels = LevelsQMPlaybook()
    levels.set_h4_frame(h4)
    levels_candidates = levels.candidates(ctx)
    populations["levels_qm"] = (
        *samples_from_candidates_detailed(
            levels_candidates, m15),
        len(levels_candidates))

    for name, (samples, skip_reasons, n_candidates) \
            in populations.items():
        # Per-reason accounting must be closed-vocab,
        # plain non-negative ints, and reconcile:
        # len(samples) + sum(reasons) == n_candidates.
        # A wiped population names its cause instead of
        # hiding in one count — or in no count at all.
        _reasons_ok = isinstance(skip_reasons, dict) \
            and set(skip_reasons) == set(CANDIDATE_SKIP_REASONS) \
            and all(isinstance(v, int)
                    and not isinstance(v, bool) and v >= 0
                    for v in skip_reasons.values())
        skipped = sum(skip_reasons.values()) \
            if _reasons_ok else -1
        _nz = {k: v for k, v in skip_reasons.items() if v} \
            if _reasons_ok else skip_reasons
        print(f"\n== {name}: candidates={n_candidates} "
              f"samples={len(samples)} "
              f"skipped={skipped} reasons={_nz!r}")
        if not _reasons_ok \
                or len(samples) + skipped != n_candidates \
                or len(samples) < 15:
            # Leakage checks over an empty population pass
            # vacuously; the proof would exit 0 having proven
            # nothing about either playbook.
            print(f"INCONCLUSIVE: {name} population "
                  f"({len(samples)} samples, skipped={skipped!r}) "
                  "is below the 15-sample walk-forward floor.")
            return 3
        print("  all:", compute_backtest(samples, assumptions).summary())
        wf = WalkForwardEngine(assumptions).validate(
            samples, name, n_splits=3)
        print(wf.summary())
        gate = OOSGate(assumptions).evaluate(samples, name)
        print(gate.summary())
        # Leakage checks on the same split the gate used.
        split = split_temporal(samples)
        try:
            assert_no_future_decisions(split.train, split.val_start,
                                       label=f"{name} train")
            assert_no_outcome_leakage(split.train, split.val_start,
                                      label=f"{name} train")
            assert_no_outcome_leakage(split.validation,
                                      split.oos_start,
                                      label=f"{name} validation")
        except AssertionError as exc:
            print(f"LEAKAGE CHECK FAILED ({name}): {exc}")
            return 1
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
    if labeled is None or len(labeled) == 0:
        print("INCONCLUSIVE: triple-barrier labeling produced "
              "no labeled bars.")
        return 3
    print("\ntriple-barrier M15:", labeler.compute_metrics(labeled).summary())

    # Causal SMC features + truncation proof.
    feats = smc_features(m15)
    if feats is None or feats.shape[0] == 0 or feats.shape[1] == 0:
        print("INCONCLUSIVE: smc_features produced no features.")
        return 3
    idx = sorted({i for i in (100, 1000, 5000, 12000, len(m15) - 1)
                  if 0 <= i < len(m15)})
    try:
        checked = assert_causal(smc_features, m15, idx)
    except AssertionError as exc:
        print(f"CAUSALITY CHECK FAILED: {exc}")
        return 1
    if not checked:
        print("INCONCLUSIVE: causality checked at zero bars.")
        return 3
    print(f"smc_features: {feats.shape[0]}x{feats.shape[1]} "
          f"causality truncation-invariant at bars {checked}")
    means = feats.mean(numeric_only=True)
    means = means[[math.isfinite(float(v)) for v in means]]
    print("feature means (finite only):\n",
          means.round(4).to_string() if len(means)
          else "  (no finite feature means)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
