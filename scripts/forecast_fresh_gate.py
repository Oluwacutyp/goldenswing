"""Fresh-window forecast gate measurement (forecast-gate lane).

PREDECLARED DESIGN — written before any number below was seen:

- Data: MT5 export 2025-12-01..2026-12-11 (real stack frames,
  open-stamped, tick volume + spread per bar), TFs
  M5/M15/M30/H1/H2/H4/D1.
- Features: mtf-v4 widening (M30/H2, volume/spread, session
  cyclical, composed cross-TF) vs mtf-v3-equivalent subset —
  same rows, same split, ablation reported, not selected on.
  OUTCOME (2026-12-12): v4 failed the ship rule on B and was
  reverted; this script now measures the shipped frame. Full
  numbers: ~/workspace/gs-forecast-verify/LANE_RECORD.md.
- Split: train rows with decision instant < 2026-09-21 11:00 UTC
  (the frozen gate holdout start), horizon-24 purged. Holdout A
  = 2026-09-21..2026-10-19 (the contaminated gate window,
  reported for continuity only). Holdout B = 2026-10-20..
  2026-12-11 (fresh, never measured by any lane; labels need
  24 H1 bars forward so the last labelled row is ~Dec 10).
- Models: forecast module's own _fit_on_rows, horizon 24,
  firing threshold 0.60, gates p5-gates-v1 unchanged.
- Ship rule (predeclared): mtf-v4 ships if on holdout B its
  AUCs are within 0.01 of v3-subset in both directions AND
  friction hit rate is not worse; live evidence wiring only
  if all four p5 gates PASS on B. Otherwise the wall is named
  with numbers and v4 does not ship on hope.

Usage: python scripts/forecast_fresh_gate.py [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast import mtf as mtf_mod
from goldenswing.forecast.governance import evaluate_gates
from goldenswing.forecast.labels import build_labels_for_horizon
from goldenswing.forecast.mtf import _fit_on_rows, build_mtf_frame, calibrated_probs

EXPORT = Path("/home/hatch/workspace/gs-mt5-export-20261211")
HORIZON = 24
THRESHOLD = 0.60
TRAIN_END = pd.Timestamp("2026-09-21 11:00", tz="UTC")
A_END = pd.Timestamp("2026-10-20", tz="UTC")


def load_frames() -> dict:
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        path = EXPORT / f"mt5-{tf}-20251201-20261211.csv"
        df = pd.read_csv(path, parse_dates=["time"])
        if df.empty or df["time"].isna().any():
            raise ValueError(f"{path.name}: empty/NaT bars")
        if df["time"].duplicated().any():
            raise ValueError(f"{path.name}: duplicate timestamps")
        df = df.set_index("time")
        df.index = pd.DatetimeIndex(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames[tf] = df.sort_index()
    return frames


def _prob_label_arrays(probs, labels):
    """(probs, labels) as finite float arrays, or None.

    Empty/NaN/out-of-range probs and non-binary labels are
    UNMEASURED — ece([]) used to return 0.0, perfect
    calibration on zero samples."""
    try:
        probs = np.asarray(probs, dtype=float).ravel()
        labels = np.asarray(labels, dtype=float).ravel()
    except (TypeError, ValueError):
        return None
    if len(probs) == 0 or len(probs) != len(labels):
        return None
    if not np.isfinite(probs).all() \
            or (probs < 0).any() or (probs > 1).any():
        return None
    if not set(np.unique(labels)) <= {0.0, 1.0}:
        return None
    return probs, labels


def ece(probs, labels, n_bins=10):
    if isinstance(n_bins, bool) \
            or not isinstance(n_bins, (int, np.integer)) \
            or n_bins < 1:
        return None
    pair = _prob_label_arrays(probs, labels)
    if pair is None:
        return None
    probs, labels = pair
    edges = np.linspace(0, 1, n_bins + 1)
    total = 0.0
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (probs >= lo) & (probs < hi if b < n_bins - 1
                                else probs <= hi)
        if mask.sum():
            total += abs(probs[mask].mean()
                         - labels[mask].mean()) * mask.mean()
    return float(total)


def auc(y, p):
    pair = _prob_label_arrays(p, y)
    if pair is None or len(np.unique(pair[1])) < 2:
        return None
    return float(roc_auc_score(pair[1], pair[0]))


def _friction_refused(fired, spread, atr):
    """Fired signals refused by the friction gate.

    Unknown spread (NaN/negative) or unknown/non-positive ATR
    refuses: NaN comparisons are False, so a fired signal with
    no spread measurement used to SURVIVE the friction gate
    and count toward the hit rate."""
    fired = np.asarray(fired, dtype=bool)
    spread = np.asarray(spread, dtype=float)
    atr = np.asarray(atr, dtype=float)
    known = np.isfinite(spread) & (spread >= 0) \
        & np.isfinite(atr) & (atr > 0)
    ratio = np.where(known, spread / np.where(known, atr, 1.0),
                     np.inf)
    return fired & (~known | (ratio > 0.10))


def measure(X, y_up, y_dn, atr_row, spread_row, train_mask,
            hold_mask, label):
    Xv = X.to_numpy(dtype=float)
    if not np.asarray(train_mask).sum() \
            or not np.asarray(hold_mask).sum():
        # Zero-sample side: UNMEASURED verdict, never a crash
        # and never a fabricated 0.0 ECE / AUC.
        verdict = evaluate_gates(
            system=f"forecast-{label}",
            oos={"n_holdout": int(np.asarray(hold_mask).sum()),
                 "auc_up": None, "auc_dn": None,
                 "horizon": HORIZON},
            calibration={"n": int(np.asarray(hold_mask).sum()),
                         "ece": None},
            friction={"n_signals": 0, "n_refused": 0,
                      "hit_rate": None},
            stability={"chunks": [{"n": 0, "auc": None}] * 3,
                       "pooled_auc": None})
        print(f"[{label}] n={int(np.asarray(hold_mask).sum())} "
              "UNMEASURED (zero train/holdout rows) "
              f"live={verdict['live_allowed']} "
              f"blockers={verdict['blockers']}")
        return {"label": label,
                "n_holdout": int(np.asarray(hold_mask).sum()),
                "auc_up": None, "auc_dn": None, "ece_up": None,
                "fired": 0, "fired_up": 0, "fired_dn": 0,
                "refused": 0, "hit_rate": None,
                "base_up": None, "base_dn": None,
                "verdict": verdict}
    fitted = _fit_on_rows(Xv, y_up, y_dn, HORIZON, train_mask,
                          list(X.columns))
    # Gate convention: raw probs drive AUC/stability/firing
    # (threshold defined on raw); calibrated drives ECE only.
    # A Platt calibrator with negative slope would invert the
    # ranking if read as the score — conflating the two was
    # this script's first-run bug, caught against the gate.
    def raw(dname):
        return np.mean(
            [np.asarray(m.predict_proba(Xv[hold_mask]),
                        dtype=float)[:, 1]
             for m in fitted["models"][dname].values()], axis=0)
    p_up, p_dn = raw("up"), raw("dn")
    p_up_cal = calibrated_probs(fitted, "up", Xv[hold_mask])
    yu = y_up.to_numpy(dtype=float)[hold_mask]
    yd = y_dn.to_numpy(dtype=float)[hold_mask]
    fired = np.maximum(p_up, p_dn) >= THRESHOLD
    direction_up = p_up >= p_dn
    hit = np.where(direction_up, yu, yd)
    hit_known = np.isfinite(hit) & np.isin(hit, (0.0, 1.0))
    atr_h = atr_row[hold_mask]
    spread_h = spread_row[hold_mask]
    refused = _friction_refused(fired, spread_h, atr_h)
    surviving = fired & ~refused
    chunks = []
    idx = np.flatnonzero(hold_mask)
    for part in np.array_split(np.arange(len(idx)), 3):
        a_up = auc(yu[part], p_up[part])
        a_dn = auc(yd[part], p_dn[part])
        # The weaker direction governs: a direction with no
        # measurable AUC makes the chunk unmeasured, never
        # silently governed by the other direction alone.
        chunks.append({"n": len(part),
                       "auc": min(a_up, a_dn)
                       if a_up is not None and a_dn is not None
                       else None})
    verdict = evaluate_gates(
        system=f"forecast-{label}",
        oos={"n_holdout": int(hold_mask.sum()),
             "auc_up": auc(yu, p_up), "auc_dn": auc(yd, p_dn),
             "horizon": HORIZON},
        calibration={"n": int(hold_mask.sum()),
                     "ece": ece(p_up_cal, yu)},
        friction={"n_signals": int(fired.sum()),
                  "n_refused": int(refused.sum()),
                  "hit_rate": float(hit[surviving].mean())
                  if surviving.sum()
                  and hit_known[surviving].all() else None},
        stability={"chunks": chunks,
                   "pooled_auc": (min(auc(yu, p_up), auc(yd, p_dn))
                                  if auc(yu, p_up) is not None
                                  and auc(yd, p_dn) is not None
                                  else None)})
    out = {
        "label": label, "n_holdout": int(hold_mask.sum()),
        "auc_up": auc(yu, p_up), "auc_dn": auc(yd, p_dn),
        "ece_up": ece(p_up_cal, yu), "fired": int(fired.sum()),
        "fired_up": int((fired & direction_up).sum()),
        "fired_dn": int((fired & ~direction_up).sum()),
        "refused": int(refused.sum()),
        "hit_rate": float(hit[surviving].mean())
        if surviving.sum() and hit_known[surviving].all()
        else None,
        "base_up": float(yu.mean()) if len(yu) else None,
        "base_dn": float(yd.mean()) if len(yd) else None,
        "verdict": verdict,
    }
    def _fmt(v):
        return f"{v:.3f}" if v is not None else "unmeasured"
    print(f"[{label}] n={out['n_holdout']} AUC up "
          f"{_fmt(out['auc_up'])} dn {_fmt(out['auc_dn'])} ECE "
          f"{_fmt(out['ece_up'])} fired {out['fired']} "
          f"({out['fired_up']}up/{out['fired_dn']}dn) hit "
          f"{out['hit_rate']} live={verdict['live_allowed']} "
          f"blockers={verdict['blockers']}")
    return out


def _out_overwrites_input(out: Path | None) -> bool:
    """True when --out resolves onto an input CSV (directly or via
    symlink): writing the JSON report there destroys the export
    the measurement reads."""
    if out is None:
        return False
    resolved = out.resolve()
    inputs = {(EXPORT / f"mt5-{tf}-20251201-20261211.csv").resolve()
              for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1")}
    inputs |= {p.resolve() for p in EXPORT.glob("mt5-*.csv")} \
        if EXPORT.is_dir() else set()
    return resolved in inputs or out.is_dir()


def _json_safe(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    if _out_overwrites_input(args.out):
        print("--out must not overwrite an input CSV",
              file=sys.stderr)
        return 2
    if args.out is not None and (args.out.is_symlink()
                                  or args.out.parent.is_symlink()):
        print("--out is a symlink (or under a symlinked "
              "directory) — refusing", file=sys.stderr)
        return 2
    try:
        frames = load_frames()
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot load export frames: {exc}", file=sys.stderr)
        return 2
    X = build_mtf_frame(frames)  # open-stamped stack convention
    print(f"MTF frame: {len(X)} rows {X.index.min()} .. "
          f"{X.index.max()}, {len(X.columns)} features")
    h1_close = mtf_mod.close_stamped_frames(frames)["H1"]
    atr = mtf_mod._atr(h1_close)
    labels = build_labels_for_horizon(
        h1_close, atr.to_numpy(dtype=float), HORIZON)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    known = (y_up.notna() & y_dn.notna()).to_numpy()
    atr_row = atr.reindex(X.index).to_numpy(dtype=float)
    spread_row = (h1_close["spread"].reindex(X.index)
                  .fillna(0).to_numpy(dtype=float) * 0.001)
    times = X.index
    pos = np.arange(len(X))
    train_end_pos = int(times.searchsorted(TRAIN_END))
    train_mask = known & (pos + HORIZON < train_end_pos)
    a_mask = known & (times >= TRAIN_END) & (times < A_END)
    b_mask = known & (times >= A_END)
    print(f"train {train_mask.sum()} A {a_mask.sum()} "
          f"B {b_mask.sum()}")
    if not train_mask.sum() or not b_mask.sum():
        print("INCONCLUSIVE: zero train or zero fresh-holdout "
              "(B) rows — the fresh gate measured nothing.")
        return 3
    results = {}
    for hold_name, mask in (("A_gate_window", a_mask),
                            ("B_fresh", b_mask)):
        results[hold_name] = measure(
            X, y_up, y_dn, atr_row, spread_row,
            train_mask, mask, hold_name)
    # Expanding retrain (live procedure): train incl. A, test B.
    b_pos = int(times.searchsorted(A_END))
    exp_train = known & (pos + HORIZON < b_pos)
    results["B_expanding"] = measure(
        X, y_up, y_dn, atr_row, spread_row,
        exp_train, b_mask, "B_expanding")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(_json_safe(results), indent=2,
                                       default=str, allow_nan=False))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
