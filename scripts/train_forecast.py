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
    if type(horizon) is not int:
        raise ValueError("horizon is not an exact bar count")
    _xv = np.asarray(Xv)
    _atr = np.asarray(atr)
    if _xv.ndim != 2 or _xv.shape[0] != len(df) \
            or _atr.shape != (len(df),) \
            or _xv.dtype.kind not in "fiu" \
            or _atr.dtype.kind not in "fiu":
        # Bool/string matrices coerced into a training
        # sample that was never measured (round9).
        raise ValueError(
            "feature/atr rows do not align with the "
            "training frame")
    _validate_features(_xv, _atr)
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
            # y validated binary above; int labels keep
            # classes_ [0, 1] for the class guards.
            model.fit(_xv[known].astype(float), y.astype(int))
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
        # Column accounting + producer identifiers
        # (round9): a secret column name, or a column list
        # that does not describe the matrix, desyncs the
        # bundle from the fitted models.
        import re as _re
        _shape = np.asarray(Xv, dtype=object).shape
        if len(_shape) != 2 or len(cols) != _shape[1] \
                or len(cols) != len(set(cols)) \
                or any(type(c) is not str
                       or not _re.fullmatch(
                           r"[a-z][a-z0-9_]*", c)
                       or any(root in c.replace("_", "")
                              for root in (
                                  "live", "pass", "shadow",
                                  "verdict", "approv",
                                  "promot"))
                       for c in cols):
            raise ValueError("feature columns are duplicated/junk")
    # Lying-float elements claim feature values they do not
    # store (intel6c): object matrices are read element-exact.
    def _exact_array(values):
        if isinstance(values, np.ndarray) \
                and values.dtype.kind in "fiu":
            return values.astype(float)
        raw = np.asarray(values, dtype=object)
        if raw.ndim == 0:
            return _numeric_array(values)
        out = np.full(raw.shape, np.nan)
        for i, v in enumerate(raw.ravel()):
            if type(v) in (int, float) or (
                    isinstance(v, (np.integer, np.floating))
                    and type(v).__module__ == "numpy"):
                out.ravel()[i] = float(v)
        return out
    Xv = _exact_array(Xv)
    atr = _exact_array(atr)
    if Xv.ndim != 2 or Xv.shape[0] == 0 or Xv.shape[1] == 0:
        raise ValueError(f"feature frame shape {Xv.shape} "
                         "is not a training sample")
    if atr.shape != (Xv.shape[0],):
        raise ValueError(f"atr shape {atr.shape} does not align "
                         f"with {Xv.shape[0]} feature rows")
    if np.isinf(Xv).any() or (
            np.abs(Xv[np.isfinite(Xv)]) > 1e12).any():
        raise ValueError("feature frame carries infinite values")
    if np.isnan(Xv).all(axis=0).any():
        raise ValueError("feature frame has an all-NaN column")
    if np.isinf(atr).any() or (atr < 0).any():
        raise ValueError("atr carries infinite/negative values")
    # All-NaN / zero / partly-NaN ATR labels every bar from a
    # volatility that was never measured (scripts9a).
    if np.isnan(atr).any() or (atr <= 0).any() \
            or (atr < 1e-4).any() or (atr > 1e6).any():
        raise ValueError("atr carries NaN/zero values")


def _save_bundle(bundle: dict, out: Path) -> None:
    if type(bundle) is not dict or not (
            type(out) is str or (isinstance(out, Path)
            and type(out).__module__ == "pathlib")):
        raise ValueError("bundle/out is not a plain bundle path")
    if set(bundle) - {"models", "features", "base_rates",
                      "trained_through", "definition",
                      "horizons"}:
        # Secret-bearing extras journal with the bundle
        # provenance (round9).
        raise ValueError("bundle has unknown fields")
    # Metadata dress (round11): a secret in trained_through /
    # definition / a feature name journals with provenance.
    import re as _re
    features = bundle.get("features")
    if features is not None and (
            type(features) is not list
            or len(features) != len(set(features))
            or any(type(c) is not str
                   or not _re.fullmatch(r"[a-z][a-z0-9_]*", c)
                   or any(root in c.replace("_", "")
                          for root in ("live", "pass", "shadow",
                                       "verdict", "approv",
                                       "promot"))
                   for c in features)):
        raise ValueError("bundle features are junk")
    trained = bundle.get("trained_through")
    if trained is not None and (
            type(trained) is not str
            or not _re.fullmatch(
                r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}"
                r"(\.\d+)?([+-]\d{2}:?\d{2}|Z)?", trained)):
        raise ValueError("bundle trained_through is junk")
    definition = bundle.get("definition")
    if definition is not None and (
            type(definition) is not str
            or not _re.fullmatch(
                r"big move = favourable excursion >= [\d.]+x "
                r"ATR before adverse >= [\d.]+x ATR within "
                r"\d+ H1 bars", definition)):
        raise ValueError("bundle definition is junk")
    base_rates = bundle.get("base_rates")
    if base_rates is not None and (
            type(base_rates) is not dict
            or set(base_rates) - {"up", "dn"}
            or any(type(v) not in (int, float)
                   or not 0.0 <= float(v) <= 1.0
                   for v in base_rates.values())):
        raise ValueError("bundle base_rates are junk")
    horizons = bundle.get("horizons")
    if horizons is not None:
        if type(horizons) is not dict or any(
                type(h) is not int or h not in HORIZONS
                for h in horizons):
            raise ValueError("bundle horizons are junk")
        for entry in horizons.values():
            if type(entry) is not dict or set(entry) - {
                    "models", "base_rates", "spec",
                    "labelled_bars", "definition"}:
                raise ValueError("bundle horizon entry is junk")
            entry_def = entry.get("definition")
            if entry_def is not None and (
                    type(entry_def) is not str
                    or not _re.fullmatch(
                        r"big move = favourable excursion >= "
                        r"[\d.]+x ATR before adverse >= [\d.]+x "
                        r"ATR within \d+ H1 bars", entry_def)):
                raise ValueError("bundle definition is junk")
    """Atomic bundle write: dump to a temp file in the same
    directory, then rename over the target.  A crash mid-dump
    used to leave a truncated model where the live bundle was."""
    if any(a.is_symlink() for a in Path(out).absolute().parents):
        raise ValueError("bundle out under a symlinked directory")
    check_output_path(out, refuse_parent_symlink=True)
    atomic_write(out, lambda tmp: joblib.dump(bundle, tmp),
                 refuse_parent_symlink=True)


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate value flags: argparse last-wins silently
    overwrote the first stated destination (intel6c)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def _parse_args(parser, argv):
    """(args, exit_code): refusals raise the pinned
    SystemExit(2) without echoing the offending token
    (round9 — argparse printed an encoded/secret flag to
    stderr verbatim)."""
    # CLI path too (round10): argv=None let argparse echo
    # a secret-shaped flag to stderr verbatim.
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        # --help swallowed junk exit 0 (hostile4, mirrors
        # fresh ingest/remeasure): help is a sole door.
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(
                None if argv is None else list(argv)), None
    except SystemExit as exc:
        raise SystemExit(int(exc.code or 0)) from None


def main(argv: list[str] | None = None) -> int:
    # Exact argv snapshot (round11): a lying list subclass
    # answered the duplicate check with one argv and the
    # parser with another; bytes/str argv crashed/char-split.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    # argv used to be ignored: --help started training and
    # overwrote the live bundle.  argparse owns it now.
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    if _duplicate_flag(argv, ('--out',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap.add_argument("--out", type=Path, default=None,
                    help="bundle path (default: "
                         "data/forecast_models.joblib)")
    args, _code = _parse_args(ap, argv)
    if args is None:
        return _code if _code else 2
    if args.out is not None and (
            str(args.out).strip() in ("", "-", ".")
            or "-" in args.out.parts):
        print("--out must not be blank or '-'", file=sys.stderr)
        return 2
    if args.out is not None and (
            args.out.suffix.lower() in (
                ".py", ".csv", ".jsonl")
            or ".git" in args.out.parts):
        print("--out must not overwrite code/evidence",
              file=sys.stderr)
        return 2
    out = args.out if args.out is not None else (
        Path(__file__).resolve().parents[1] / "data"
        / "forecast_models.joblib")
    if any(a.is_symlink() for a in out.absolute().parents):
        print("--out under a symlinked directory — refusing",
              file=sys.stderr)
        return 2
    try:
        check_output_path(out, refuse_parent_symlink=True)
    except ValueError:
        print("--out refused", file=sys.stderr)
        return 2
    try:
        df = load_gold_h1()
    except (OSError, ValueError, KeyError,
            RecursionError, MemoryError):
        print("cannot load training frame", file=sys.stderr)
        return 2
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
    print("saved bundle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
