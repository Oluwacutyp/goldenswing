#!/usr/bin/env python3
"""Train the FINAL forecaster ensembles on all labelled data and
save them for live/paper use.

This is the deployment artefact companion to scripts/forecast.py
(Phase 6, the honest 72-bar *evaluation*) and
scripts/forecast_horizons.py (Phase 6.5, the per-horizon
evaluation): the walk-forward runs there are the honest grading;
this script fits the same three models per direction on the full
sample — once per registered horizon — and persists them (joblib)
together with the feature column order, so an alerting loop can
score the latest bar at every horizon without retraining.

Saved bundle (data/forecast_models.joblib — data/ is git-ignored):
    {"models": <72-bar entry, the Phase-6 legacy top level>,
     "features": [column names], "base_rates": {...},
     "trained_through": <last bar timestamp>,
     "horizons": {horizon: {"models": {"up": {...}, "dn": {...}},
                            "base_rates": {...},
                            "spec": {...}, "labelled_bars": int}}}

The top-level "models"/"base_rates" remain the 72-bar ensemble so
the Phase-6/8 consumers (execution ForecasterScorer) work
unchanged; "horizons" is what forecast.api.MultiHorizonScorer reads.

Usage: python3 scripts/train_forecast.py [--out PATH]
"""
import argparse
import sys
from dataclasses import asdict
from pathlib import Path

import joblib
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1, load_peers  # noqa: E402
from goldenswing.features import FeatureEngine  # noqa: E402
from goldenswing.forecast._guard import (
    _numeric_array, atomic_write, check_output_path)
from goldenswing.forecast.features import build_feature_frame  # noqa: E402
from goldenswing.forecast.labels import HORIZONS, build_labels_for_horizon, spec_for  # noqa: E402
from goldenswing.forecast.walkforward import make_models  # noqa: E402
from goldenswing.reader.reader import MarketReader  # noqa: E402

#: Floors below which a fitted ensemble is noise dressed as a
#: model: too few labelled bars, or a class so rare the fit is
#: degenerate.  Refusing keeps the previous bundle in place.
MIN_LABELLED_BARS = 500
MIN_CLASS_BARS = 30


def _fit_entry(df, Xv, atr, horizon: int) -> dict:
    spec = spec_for(horizon)
    labels = build_labels_for_horizon(df, atr, horizon)
    known = labels["y_up"].notna().to_numpy()
    if int(known.sum()) < MIN_LABELLED_BARS:
        raise ValueError(
            f"horizon {horizon}: {int(known.sum())} labelled bars "
            f"below the {MIN_LABELLED_BARS} floor — not training")
    models: dict[str, dict] = {}
    base_rates: dict[str, float] = {}
    for dname, col in (("up", "y_up"), ("dn", "y_dn")):
        y = labels[col].to_numpy(dtype=float)[known]
        if not np.isfinite(y).all() or not set(np.unique(y)) <= {0.0, 1.0}:
            raise ValueError(
                f"horizon {horizon} {dname}: labels are not "
                "binary 0/1 — not training")
        positives = int((y > 0.5).sum())
        negatives = int(len(y) - positives)
        if min(positives, negatives) < MIN_CLASS_BARS:
            raise ValueError(
                f"horizon {horizon} {dname}: class counts "
                f"{positives}/{negatives} below the "
                f"{MIN_CLASS_BARS} floor — not training")
        models[dname] = {}
        for name, model in make_models(0).items():
            model.fit(Xv[known], y)
            models[dname][name] = model
        base_rates[dname] = float(y.mean())
    return {
        "models": models,
        "base_rates": base_rates,
        "spec": asdict(spec),
        "labelled_bars": int(known.sum()),
        "definition": (f"big move = favourable excursion >= "
                       f"{spec.fav_mult:g}x ATR before adverse >= "
                       f"{spec.adv_mult:g}x ATR within "
                       f"{spec.horizon} H1 bars"),
    }


def _validate_frame_index(df) -> None:
    """Training on a shuffled/duplicate/future timeline fits a
    bundle to bars that never happened in that order."""
    import pandas as _pd
    idx = getattr(df, "index", None)
    if not isinstance(idx, _pd.DatetimeIndex) or len(idx) == 0 \
            or idx.isna().any() or idx.has_duplicates \
            or not idx.is_monotonic_increasing:
        raise ValueError("training frame index is not a clean "
                         "timeline")
    from datetime import datetime, timedelta, timezone
    last = idx[-1].to_pydatetime()
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last > datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError("training frame is future-stamped")


def _validate_features(Xv, atr, columns=None) -> None:
    """Feature/ATR matrix must be an aligned, sane sample.

    NaN is the feature frame's designed absent marker (the
    pipelines impute it), but inf is never absent — it is
    corruption the imputer/scaler turn into a trained bundle
    that looks exactly like a real one.  An all-NaN column is
    silently dropped by the imputer, desyncing the fitted
    models from the bundle's feature list.  Refuse both."""
    # Bool/string matrices coerced under dtype=float into a
    # training sample that was never measured.
    if columns is not None:
        cols = list(columns)
        if len(cols) != len(set(cols)) \
                or any(not isinstance(c, str) or not c
                       for c in cols):
            raise ValueError("feature columns are duplicated/junk")
    Xv = _numeric_array(Xv)
    atr = _numeric_array(atr)
    if Xv.ndim != 2 or Xv.shape[0] == 0 or Xv.shape[1] == 0:
        raise ValueError(f"feature frame shape {Xv.shape} "
                         "is not a training sample")
    if atr.shape != (Xv.shape[0],):
        raise ValueError(f"atr shape {atr.shape} does not align "
                         f"with {Xv.shape[0]} feature rows")
    if np.isinf(Xv).any():
        raise ValueError("feature frame carries infinite values")
    if np.isnan(Xv).all(axis=0).any():
        raise ValueError("feature frame has an all-NaN column")
    if np.isinf(atr).any() or (atr < 0).any():
        raise ValueError("atr carries infinite/negative values")


def _save_bundle(bundle: dict, out: Path) -> None:
    """Atomic bundle write: dump to a temp file in the same
    directory, then rename over the target.  A crash mid-dump
    used to leave a truncated model where the live bundle was."""
    check_output_path(out, refuse_parent_symlink=True)
    atomic_write(out, lambda tmp: joblib.dump(bundle, tmp),
                 refuse_parent_symlink=True)


def main(argv: list[str] | None = None) -> int:
    # argv used to be ignored: --help started training and
    # overwrote the live bundle.  argparse owns it now.
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=None,
                    help="bundle path (default: "
                         "data/forecast_models.joblib)")
    args = ap.parse_args(argv)
    out = args.out if args.out is not None else (
        Path(__file__).resolve().parents[1] / "data"
        / "forecast_models.joblib")
    try:
        check_output_path(out, refuse_parent_symlink=True)
    except ValueError as exc:
        print(f"--out {exc} — refusing", file=sys.stderr)
        return 2
    df = load_gold_h1()
    try:
        _validate_frame_index(df)
    except ValueError as exc:
        print(f"INCONCLUSIVE: {exc}", file=sys.stderr)
        return 3
    if len(df) < MIN_LABELLED_BARS:
        print(f"INCONCLUSIVE: {len(df)} bars below the "
              f"{MIN_LABELLED_BARS}-bar floor — not training",
              file=sys.stderr)
        return 3
    peers = load_peers()
    states = MarketReader().read(df)
    FeatureEngine().attach(df, states, peers)
    atr = _numeric_array([s.atr for s in states])

    X = build_feature_frame(states)
    Xv = X.to_numpy(dtype=float)
    try:
        _validate_features(Xv, atr, columns=list(X.columns))
    except ValueError as exc:
        print(f"INCONCLUSIVE: {exc}", file=sys.stderr)
        return 3

    try:
        horizons = {h: _fit_entry(df, Xv, atr, h) for h in HORIZONS}
    except ValueError as exc:
        print(f"INCONCLUSIVE: {exc}", file=sys.stderr)
        return 3
    legacy = horizons[72]
    last_known_bar = int(np.where(
        build_labels_for_horizon(df, atr, 72)["y_up"].notna()
        .to_numpy())[0][-1])

    bundle = {
        "models": legacy["models"],
        "features": list(X.columns),
        "base_rates": legacy["base_rates"],
        "trained_through": str(df.index[last_known_bar]),
        "definition": legacy["definition"],
        "horizons": horizons,
    }
    _save_bundle(bundle, out)
    for h in HORIZONS:
        e = horizons[h]
        print(f"h={h:>3}: trained on {e['labelled_bars']} labelled "
              f"bars; base rates up {e['base_rates']['up']:.3f} / "
              f"dn {e['base_rates']['dn']:.3f}")
    print(f"saved -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
