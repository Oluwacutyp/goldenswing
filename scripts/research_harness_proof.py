#!/usr/bin/env python3
"""Prove the research harness on real GS data (measurement only).

Populations are named, never implied: core qm_m15 + levels_qm
(M15, H4 threaded) gate the proof; extended stamped producers
run on their own frames (H1/M15/H4) and are reported per
population — thin/unavailable extended populations are named
INCONCLUSIVE, never silently dropped and never counted as
proven.  Producers this proof cannot run (needs_states, M1,
multi-frame/regime-threaded, experiments) are listed in
EXCLUDED_POPULATIONS and printed every run, so a cited number
carries its population scope.  Runs, all net of measured
per-bar spread (charged once: the producer precharge stamped
on each outcome is restored to gross first):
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
import importlib
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.playbooks.base import EngineContext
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

# (name, role, frame, module, class) — role core gates the
# proof; extended populations are the producers stamped with
# r_gross/r_risk_usd/precharged_spread_usd after the QM-only
# proof was written.  Each runs on its declared frame: an H1
# playbook scanned on M15 returns [] by spacing gate, which
# read as a wiped population, not a measurement.
POPULATIONS = (
    ("qm_m15", "core", "M15", "qm_m15", "QMM15Playbook"),
    ("levels_qm", "core", "M15", "levels_qm",
     "LevelsQMPlaybook"),
    ("inversion", "extended", "H1", "inversion",
     "InversionPlaybook"),
    ("judas_swing", "extended", "H1", "judas_swing",
     "JudasSwingPlaybook"),
    ("killzone_open", "extended", "H1", "killzone_open",
     "KillzoneOpenPlaybook"),
    ("order_block", "extended", "H1", "order_block",
     "OrderBlockPlaybook"),
    ("retracement_trap", "extended", "H1",
     "retracement_trap", "RetracementTrapPlaybook"),
    ("turtle_soup", "extended", "H1", "turtle_soup",
     "TurtleSoupPlaybook"),
    ("v_reversal", "extended", "H1", "v_reversal",
     "VReversalPlaybook"),
    ("fvg_limit", "extended", "H1", "fvg_limit",
     "FVGLimitPlaybook"),
    ("fvg_limit_h4", "extended", "H4", "fvg_limit",
     "FVGLimitH4Playbook"),
    ("fvg_edge_m15", "extended", "M15", "fvg_edge_m15",
     "FVGEdgeM15Playbook"),
)

# Stamped producers this proof does NOT run, named with the
# reason so rerun numbers are never cited as covering them.
EXCLUDED_POPULATIONS = {
    "fvg_midline": "needs_states (proof ctx states=[])",
    "macd_momentum": "M1 entries (no M1 frame in proof)",
    "narrative": "multi-frame narrative states not threaded",
    "range_regime": "D1/regime frames not threaded",
    "registered_earners": "threaded frames not supplied",
    "trend_following": "D1/H4 trend frames not threaded",
    "experiments": "no Candidate batch path in proof",
    "levels_h4": "open mark only, unstamped by design",
    "hierarchy": "variant family, no single population",
    "owner_shape": "owner-shape population not in proof",
    "owner_method": "owner-method population not in proof",
    "qm_m5": "M5 clock (QM rerun scripts own it)",
    "qm_m15_daily": "daily-QM population not in proof",
    "qm_d1": "D1 clock not in proof",
}

_FRAME_MINUTES = {"M15": 15, "H1": 60, "H4": 240}


def frame_problem(label, frame, reference=None):
    """Wrong-clock / disjoint-era frame, named or None.

    The loader only rejects steps not divisible by the
    timeframe, so H4 bars in the H1 file (240 % 60 == 0)
    load cleanly and ungated producers scan the wrong
    clock as a "proven" population.  Median spacing must
    equal the label exactly (weekend gaps move the mean,
    not the median), and the span must overlap the M15
    reference era by at least half the shorter span.
    """
    if frame is None or len(frame) < 3:
        return f"{label}: too few bars to prove spacing"
    steps = sorted(
        (b - a).total_seconds() / 60.0
        for a, b in zip(frame.index, frame.index[1:]))
    median = steps[len(steps) // 2] if len(steps) % 2 else (
        steps[len(steps) // 2 - 1]
        + steps[len(steps) // 2]) / 2
    if median != _FRAME_MINUTES[label]:
        return (f"{label}: median spacing {median:g}min is "
                f"not the {_FRAME_MINUTES[label]}min clock — "
                "wrong-frame bars in a finer-labelled file")
    if reference is not None and label != "M15":
        start = max(frame.index[0], reference.index[0])
        end = min(frame.index[-1], reference.index[-1])
        overlap = (end - start).total_seconds()
        shorter = min(
            (frame.index[-1] - frame.index[0]).total_seconds(),
            (reference.index[-1]
             - reference.index[0]).total_seconds())
        if overlap < 0.5 * shorter:
            return (f"{label}: span {frame.index[0]} -> "
                    f"{frame.index[-1]} does not overlap the "
                    "M15 era — disjoint history proves "
                    "nothing about this export")
    return None


def collect_populations(frames, years, factories=None):
    """Scan every named population on its own frame.

    Returns (populations, failures): populations maps name ->
    (samples, skip_reasons, n_candidates, role, frame_label);
    failures maps name -> named cause (frame unavailable or
    scan raised).  A failure is data, never a silent zero:
    the caller names it and decides the exit code by role.
    ``factories`` overrides name -> callable(ctx, frames)
    for tests.
    """
    factories = factories or {}
    populations, failures = {}, {}
    for name, role, frame_label, module, cls in POPULATIONS:
        frame = frames.get(frame_label)
        if frame is None:
            failures[name] = f"frame_unavailable:{frame_label}"
            continue
        if name == "levels_qm" and frames.get("H4") is None:
            failures[name] = "frame_unavailable:H4"
            continue
        ctx = EngineContext(df=frame, states=[], years=years,
                            instrument="XAUUSD")
        try:
            if name in factories:
                candidates = factories[name](ctx, frames)
            else:
                playbook = getattr(importlib.import_module(
                    f"goldenswing.playbooks.{module}"), cls)()
                if name == "levels_qm":
                    playbook.set_h4_frame(frames["H4"])
                candidates = playbook.candidates(ctx)
            if not isinstance(candidates, list):
                raise TypeError(
                    f"candidates is {type(candidates).__name__}, "
                    "not list")
            # Outcomes stamp producer-emitted gross per
            # trade; no caller scalar — measured per-bar
            # spread replaces the producer charge exactly
            # once.  Candidate counts retained: samples +
            # reasons must reconcile against the population,
            # or a regression dropping candidates with
            # all-zero reasons passes.  Conversion inside
            # the try: a bars-validation raise is a named
            # scan failure, never a raw traceback.
            samples, reasons = \
                samples_from_candidates_detailed(
                    candidates, frame)
        except Exception as exc:  # noqa: BLE001 - named below
            failures[name] = (
                f"scan_failed:{type(exc).__name__}:"
                f"{str(exc)[:160]}")
            continue
        populations[name] = (samples, reasons,
                             len(candidates), role, frame_label)
    return populations, failures


EXPORT = str(Path.home() / "workspace/gs-mt5-export-20261211")



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile22): non-list argv crashed, --help swallowed
    junk exit 0, argparse echoed unknown/secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv: list[str] | None = None) -> int:
    # --help used to be taken as the export directory name.
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("export_dir", nargs="?", default=EXPORT,
                    help="MT5 export directory")
    args, _code = _hostile_parse(ap, argv)
    if args is None:
        return _code
    if not str(args.export_dir).strip():
        print("export_dir must not be blank", file=sys.stderr)
        return 2
    _exp = Path(args.export_dir)
    _abs = _exp if _exp.is_absolute() else Path.cwd() / _exp
    if _exp.is_symlink() or any(p.is_symlink()
                                for p in _abs.parents) \
            or not _exp.is_dir():
        print("export dir not found", file=sys.stderr)
        return 2
    try:
        m15 = load_mt5_export(args.export_dir, "M15")
        h4 = load_mt5_export(args.export_dir, "H4")
    except (OSError, ValueError) as exc:
        print(f"cannot load export: {exc}", file=sys.stderr)
        return 2
    # H1 carries the extended populations; a missing/corrupt
    # H1 names those populations unavailable instead of
    # voiding the core proof or silently zeroing them.
    try:
        h1 = load_mt5_export(args.export_dir, "H1")
        if len(h1) < 250:
            print(f"H1 frame unavailable: {len(h1)} bars below "
                  "the 250-bar extended floor")
            h1 = None
    except FileNotFoundError as exc:
        print(f"H1 frame unavailable: {exc}")
        h1 = None
    except (OSError, ValueError) as exc:
        # A present-but-corrupt H1 is not "unavailable":
        # burying loader refusals (ambiguous member, foreign
        # symbol, corrupt bars) as thin hid exactly what
        # the loader refuses.  Same verdict as corruption
        # caught by the validation loop below.
        print(f"INCONCLUSIVE: H1 export corrupt: {exc}")
        return 3
    if len(m15) < 1000 or len(h4) < 100:
        print(f"INCONCLUSIVE: M15 {len(m15)} / H4 {len(h4)} bars "
              f"below the proof floors (1000/100).")
        return 3
    for label, frame in (("M15", m15), ("H4", h4),
                         ("H1", h1)):
        if frame is None:
            continue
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
    for label, frame in (("M15", m15), ("H4", h4),
                         ("H1", h1)):
        if frame is None:
            continue
        if "spread_usd" not in frame.columns:
            print(f"INCONCLUSIVE: {label} export carries no "
                  "spread_usd — friction cannot be proven "
                  "from this export.")
            return 3
        if not frame["spread_usd"].map(
                lambda v: isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(float(v))
                and float(v) > 0).all():
            print(f"INCONCLUSIVE: {label} spread_usd carries "
                  "non-finite/non-positive values — friction "
                  "is unproven.")
            return 3
    for label, frame in (("M15", m15), ("H4", h4),
                         ("H1", h1)):
        if frame is None:
            continue
        problem = frame_problem(label, frame, m15)
        if problem:
            print(f"INCONCLUSIVE: {problem}")
            return 3
    print(f"M15 bars={len(m15)} {m15.index[0]} -> {m15.index[-1]} "
          f"spread_usd median={m15['spread_usd'].median():.3f} "
          f"mean={m15['spread_usd'].mean():.3f}")
    print(f"H4 bars={len(h4)} {h4.index[0]} -> {h4.index[-1]}")
    if h1 is not None:
        print(f"H1 bars={len(h1)} {h1.index[0]} -> "
              f"{h1.index[-1]}")
    print("populations: " + ", ".join(
        f"{n}[{r}/{f}]" for n, r, f, _m, _c in POPULATIONS))
    print("excluded (not proven by this rerun): " + ", ".join(
        f"{n} ({why})"
        for n, why in EXCLUDED_POPULATIONS.items()))
    assumptions = ExecutionAssumptions.gs_export()
    span_years = ((m15.index[-1] - m15.index[0]).total_seconds()
                  / 86400.0 / 365.25)
    if not math.isfinite(span_years) or span_years <= 0:
        print("INCONCLUSIVE: export span is not positive.")
        return 3
    frames = {"M15": m15, "H4": h4, "H1": h1}
    populations, failures = collect_populations(
        frames, span_years)
    measured, gate_passed, gate_failed, thin = [], [], [], []
    for name, role, frame_label, _m, _c in POPULATIONS:
        if name in failures:
            print(f"\n== {name}[{role}/{frame_label}]: "
                  f"{failures[name]}")
            if role == "core":
                print(f"INCONCLUSIVE: core population {name} "
                      "did not scan.")
                return 3
            if failures[name].startswith("scan_failed"):
                # A stamped producer crashing on real bars is
                # a regression, not a thin population.
                print(f"FAILED: extended population {name} "
                      "scan raised on real bars.")
                return 1
            thin.append(name)
            continue
        samples, skip_reasons, n_candidates, _role, _fl = \
            populations[name]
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
        print(f"\n== {name}[{role}/{frame_label}]: "
              f"candidates={n_candidates} "
              f"samples={len(samples)} "
              f"skipped={skipped} reasons={_nz!r}")
        if not _reasons_ok \
                or len(samples) + skipped != n_candidates:
            print(f"FAILED: {name} skip accounting does not "
                  "reconcile against its candidate count.")
            return 1
        if len(samples) < 15:
            # Leakage checks over an empty population pass
            # vacuously; thin is named, never proven.  Core
            # thin voids the proof; extended thin is scoped
            # out of the citation, by name.
            print(f"INCONCLUSIVE: {name} population "
                  f"({len(samples)} samples) is below the "
                  "15-sample walk-forward floor — not proven "
                  "by this rerun.")
            if role == "core":
                return 3
            thin.append(name)
            continue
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
        # Measured is not gate-passed: a population failing
        # walk-forward/OOS is named failed, never folded
        # into a "proven" list an exit code gets cited as.
        measured.append(name)
        if wf.passed and gate.passed:
            gate_passed.append(name)
        else:
            gate_failed.append(name)
    print(f"\npopulation scope: measured={measured} "
          f"gate_passed={gate_passed} "
          f"gate_failed={gate_failed} "
          f"thin_or_unavailable={thin} "
          f"excluded={sorted(EXCLUDED_POPULATIONS)}")
    print("exit 0 proves harness mechanics on the measured "
          "populations only — not edge, not the thin/"
          "excluded populations, not forecast readiness "
          "(BLOCKED).")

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
