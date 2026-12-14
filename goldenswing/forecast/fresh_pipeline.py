"""Post-Dec-11 fresh-data forecast pipeline — automatic retrain
+ gate evaluation as new bars accumulate.

Why this exists: the 2026-12-12 fresh-gate lane measured the
Oct 20–Dec 11 window once and it failed honestly (anti-
predictive confident tail, every variant). That window is now
measured-once: any future PASS claim needs data no lane has
graded. This module is the standing machine for that data.

PREDECLARED DESIGN — written before any post-Dec-11 number
exists, and frozen in code:

- Fresh window: decision instants >= 2026-12-12 00:00 UTC.
  Nothing before that can ever count toward a PASS here.
- Prequential blocks: fresh labelled rows are graded in
  complete blocks of ``BLOCK_BARS`` H1 rows. Block k is
  predicted by a model trained ONLY on rows whose 24-bar
  label window ends before block k opens (horizon purge);
  block k then joins the training pool for block k+1. Every
  fresh row is therefore out-of-sample exactly once, the
  retrain is automatic as bars accumulate, and there is no
  holdout left to tune to — the cumulative verdict is over
  rows no fitted model had seen.
- Variants, predeclared in order (regime = causal labels at
  the decision bar: trend = close vs EMA200 sign, vol = ATR%
  above its trailing-500 median):
    1. expanding_all      — every purged row trains
    2. trend_matched      — same-trend rows only
    3. vol_matched        — same-vol-regime rows only
    4. trend_vol_matched  — both matched
  A matched variant with too few train rows for a block
  abstains on that block (recorded, never backfilled with
  the all-rows model — that would be a different variant).
- Gates: p5-gates-v1 unchanged, threshold 0.60, raw probs
  drive AUC/stability/firing, calibrated probs drive ECE
  (the fresh-gate lane's convention).
- Selection: the FIRST variant in predeclared order whose
  cumulative verdict passes all four gates goes live.
  Picking the best-scoring variant after seeing the numbers
  would be selection on the test set; order is the rule.
- No shadow: live_allowed is True only on that honest PASS.
  Until then the evidence vote stays blocked (see
  execution/forecast_evidence.forecast_block's fresh_gate).
  Flipping an anti-predictive signal is tuning to the fresh
  window and is not done, here or anywhere.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ._guard import count as _count
from ._guard import label_array, pos_int, prob_array
from ._guard import unit as _unit
from .governance import GATES, evaluate_gates

FRESH_START = pd.Timestamp("2026-12-12", tz="UTC")
BLOCK_BARS = 168          # one trading week of H1 rows
HORIZON = 24
THRESHOLD = 0.60
MIN_TRAIN_ROWS = 300
VARIANTS = (
    {"name": "expanding_all", "match": ()},
    {"name": "trend_matched", "match": ("trend",)},
    {"name": "vol_matched", "match": ("vol",)},
    {"name": "trend_vol_matched", "match": ("trend", "vol")},
)


# ------------------------------------------------------------ regimes

def regime_labels(close: pd.Series, atr: pd.Series) -> pd.DataFrame:
    """Causal regime labels at each decision bar. Trend: close
    vs its EMA200 (span 200, past bars only). Vol: ATR/close
    above its trailing-500-bar median (expanding until 500).
    A future bar cannot move a past label — pinned by test."""
    close = pd.Series(close, dtype=float)
    atr = pd.Series(atr, dtype=float).reindex(close.index)
    # Corrupt bars are absent, never a fabricated downtrend /
    # calm-vol read: non-finite or non-positive close/ATR rows
    # carry the unknown label 0 in both regimes, and do not
    # poison the EMA/median for later bars.
    sound = np.isfinite(close) & (close > 0)
    clean_close = close.where(sound)
    ema = clean_close.ewm(span=200, adjust=False,
                          ignore_na=True).mean()
    trend = np.where(sound & np.isfinite(ema),
                     np.where(close >= ema, 1, -1), 0)
    atr_pct = (atr.where(np.isfinite(atr) & (atr > 0))
               / clean_close)
    median = atr_pct.rolling(500, min_periods=50).median()
    vol = np.where(np.isfinite(atr_pct) & np.isfinite(median),
                   np.where(atr_pct > median, 1, 0), 0)
    return pd.DataFrame(
        {"trend": pd.Series(trend, index=close.index),
         "vol": pd.Series(vol, index=close.index)})


# ------------------------------------------------------------ blocks

def plan_blocks(times, known, fresh_start=FRESH_START,
                block_bars=BLOCK_BARS) -> list[np.ndarray]:
    """Complete blocks of fresh labelled row positions, in
    time order. The partial tail is never graded — it waits
    for bars, it does not get a verdict early."""
    bb = pos_int(block_bars)
    if bb is None:
        raise ValueError(
            f"plan_blocks: block_bars {block_bars!r} is not a "
            "positive bar count")
    block_bars = bb
    times = pd.DatetimeIndex(times)
    # dtype=bool coerces "False" and NaN to True — a known
    # mask is exact booleans or it is corrupt.
    known_raw = np.asarray(known, dtype=object)
    if known_raw.dtype != object or any(
            not isinstance(v, (bool, np.bool_))
            for v in known_raw.ravel()):
        # Fast path: a real bool array.
        direct = np.asarray(known)
        if direct.dtype.kind != "b":
            raise ValueError(
                "plan_blocks: known mask is not exact booleans")
        known = direct
    else:
        known = known_raw.astype(bool)
    if known.shape != (len(times),):
        raise ValueError(
            "plan_blocks: known does not align with times")
    if len(times) > 1 and not times.is_monotonic_increasing:
        raise ValueError(
            "plan_blocks: times are not chronological — blocks "
            "planned on shuffled time leak future rows into "
            "training")
    if times.has_duplicates:
        raise ValueError(
            "plan_blocks: duplicate decision instants")
    start = pd.Timestamp(fresh_start)
    if pd.isna(start) or (times.tz is None) != (start.tzinfo is None):
        raise ValueError(
            "plan_blocks: fresh_start timezone disagrees with "
            "times — refused, never guessed")
    fresh = np.flatnonzero(known & (times >= start))
    n_blocks = len(fresh) // block_bars
    return [fresh[i * block_bars:(i + 1) * block_bars]
            for i in range(n_blocks)]


def due_blocks(state: dict | None, n_blocks: int) -> bool:
    """True when a new complete block has accumulated since
    the last evaluation — the automatic trigger."""
    if not isinstance(state, dict):
        state = {}
    # The trigger count the last evaluation was started for:
    # the MTF frame can grade fewer blocks than the H1 trigger
    # counted (dropped rows), and comparing against graded
    # blocks alone would re-run the evaluation every cycle.
    done = _count(state.get("trigger_blocks"))
    if done is None:
        done = _count(state.get("blocks_evaluated")) or 0
    nb = _count(n_blocks)
    if nb is None:
        return False
    # done > nb: history shrank (stack reset / shorter H1) or
    # the persisted trigger is forged huge. Either way the
    # recorded verdict no longer describes the data on hand —
    # re-evaluate once (the new payload records the current
    # trigger, so this cannot loop), never stall forever
    # behind a count the frames cannot reach.
    return nb != done


def fresh_gate_live(state) -> bool:
    """Deep consistency check for a persisted fresh-gate
    payload before the evidence vote trusts it. A shallow
    {"live_allowed": true, "status": "live", "live_variant":
    ...} forgery passed the old check; a real PASS payload
    carries the full evaluate_fresh shape — every predeclared
    variant, the live variant's four gates all PASS with
    measured values inside their ranges, and block/row counts
    an honest evaluation could have produced. Anything less
    is corrupt or forged: blocked, fail-closed."""
    if not isinstance(state, dict) \
            or state.get("live_allowed") is not True \
            or state.get("status") != "live":
        return False
    variant = state.get("live_variant")
    names = [spec["name"] for spec in VARIANTS]
    if variant not in names:
        return False
    blocks = _count(state.get("blocks_evaluated"))
    graded = _count(state.get("fresh_rows_graded"))
    if not blocks or graded != blocks * BLOCK_BARS:
        return False
    variants = state.get("variants")
    if not isinstance(variants, dict) \
            or set(variants) != set(names):
        return False
    # First-in-order rule: no earlier variant may also pass —
    # select_live would have picked it, so a payload claiming
    # a later variant while an earlier passes is not ours.
    for name in names:
        entry = variants.get(name)
        if not isinstance(entry, dict):
            return False
        verdict = entry.get("verdict")
        if not isinstance(verdict, dict):
            return False
        passed = verdict.get("live_allowed") is True \
            and verdict.get("status") == "live" \
            and verdict.get("blockers") == []
        if name == variant:
            if not passed:
                return False
            gates = verdict.get("gates")
            if not isinstance(gates, dict) or set(gates) != {
                    "out_of_sample", "calibration", "friction",
                    "stability"}:
                return False
            if any(not isinstance(g, dict)
                   or g.get("verdict") != "PASS"
                   for g in gates.values()):
                return False
            n_scored = _count(entry.get("n_scored"))
            # Gate minima: calibration n>=60, stability 3x20.
            if n_scored is None or n_scored < 60 \
                    or n_scored > graded:
                return False
            # Thresholds, not just ranges: a shape-consistent
            # payload with auc 0.10 / ece 0.99 / hit 0.0 read
            # live — the check was blind to the gate values
            # it exists to verify.
            auc_up = _unit(entry.get("auc_up"))
            auc_dn = _unit(entry.get("auc_dn"))
            ece_up = _unit(entry.get("ece_up"))
            hit = _unit(entry.get("hit_rate"))
            if auc_up is None or auc_dn is None \
                    or ece_up is None or hit is None \
                    or auc_up < GATES.oos_min_auc \
                    or auc_dn < GATES.oos_min_auc \
                    or ece_up > GATES.cal_max_ece \
                    or hit <= 0.50:
                return False
            # Gate measured values cross-checked the same
            # way: PASS verdicts over measured n=0 / auc=0
            # are forged, however consistent the shape.
            measured = {k: g.get("measured")
                        for k, g in gates.items()}
            if any(not isinstance(m, dict)
                   for m in measured.values()):
                return False
            oos_m = measured["out_of_sample"]
            cal_m = measured["calibration"]
            fric_m = measured["friction"]
            stab_m = measured["stability"]
            chunks = stab_m.get("chunks")
            if (_count(oos_m.get("n_holdout")) or 0) \
                    < GATES.oos_min_holdout_n \
                    or (_unit(oos_m.get("auc_up")) or 0) \
                    < GATES.oos_min_auc \
                    or (_unit(oos_m.get("auc_dn")) or 0) \
                    < GATES.oos_min_auc \
                    or oos_m.get("horizon") != GATES.oos_horizon \
                    or (_count(cal_m.get("n")) or 0) \
                    < GATES.cal_min_n \
                    or _unit(cal_m.get("ece")) is None \
                    or _unit(cal_m.get("ece")) > GATES.cal_max_ece \
                    or (_count(fric_m.get("n_signals")) or 0) \
                    < GATES.friction_min_n \
                    or _unit(fric_m.get("refused_ratio")) is None \
                    or _unit(fric_m.get("refused_ratio")) \
                    > GATES.friction_max_ratio \
                    or (_unit(fric_m.get("hit_rate")) or 0) <= 0.50 \
                    or not isinstance(chunks, (list, tuple)) \
                    or len(chunks) < GATES.stability_chunks:
                return False
            for chunk in chunks:
                if not isinstance(chunk, dict) \
                        or (_count(chunk.get("n")) or 0) \
                        < GATES.stability_min_chunk_n \
                        or (_unit(chunk.get("auc")) or 0) \
                        < GATES.stability_min_auc:
                    return False
            return True
        if passed:
            return False
    return False


def select_live(variants: dict) -> str | None:
    """First variant in PREDECLARED order passing all gates.
    Never the best score — that is selection on the test."""
    if not isinstance(variants, dict):
        return None
    for spec in VARIANTS:
        entry = variants.get(spec["name"])
        if not isinstance(entry, dict):
            continue
        verdict = entry.get("verdict") or {}
        if isinstance(verdict, dict) \
                and verdict.get("live_allowed") is True \
                and verdict.get("status") == "live":
            return spec["name"]
    return None


# ------------------------------------------------------------ scoring

def _auc(y, p):
    y = label_array(y)
    p = prob_array(p)
    if len(y) != len(p):
        return None
    ok = np.isfinite(y) & np.isfinite(p)
    y, p = y[ok], p[ok]
    if len(np.unique(y)) < 2:
        return None
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, p))


def _ece(probs, labels, n_bins=10):
    # Non-probabilities are absent, not silently outside every
    # bin: probs of 2.0 / NaN used to read ECE 0.0 — perfect
    # calibration fabricated from corrupt scores. No usable
    # pairs = unmeasured (None), fail-closed at the gate.
    probs = prob_array(probs)
    labels = label_array(labels)
    if len(probs) != len(labels) or pos_int(n_bins) is None:
        return None
    ok = np.isfinite(probs) & np.isfinite(labels)
    probs, labels = probs[ok], labels[ok]
    if not len(probs):
        return None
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


def _default_fit_predict(X, y_up, y_dn):
    """The house ensemble (_fit_on_rows) as fit_predict."""
    from .mtf import _fit_on_rows, calibrated_probs
    Xv = X.to_numpy(dtype=float)
    cols = list(X.columns)

    def fit_predict(_Xv, _yu, _yd, train_mask, rows):
        fitted = _fit_on_rows(Xv, y_up, y_dn, HORIZON,
                              train_mask, cols)

        def raw(dname):
            # Class-safe like calibrated_probs: a member whose
            # classes_ lacks 1 states nothing (NaN), never a
            # [:, 1] IndexError that kills the evaluation.
            parts = []
            for m in fitted["models"][dname].values():
                proba = np.asarray(m.predict_proba(Xv[rows]),
                                   dtype=float)
                classes = list(getattr(m, "classes_", [0, 1]))
                if proba.ndim == 2 and 1 in classes \
                        and len(proba) == len(rows):
                    parts.append(prob_array(
                        proba[:, classes.index(1)]))
                else:
                    parts.append(np.full(len(rows), np.nan))
            return np.nanmean(parts, axis=0) if parts \
                else np.full(len(rows), np.nan)
        return (raw("up"), raw("dn"),
                calibrated_probs(fitted, "up", Xv[rows]))

    return fit_predict


def evaluate_fresh(X, y_up, y_dn, atr_row, spread_row, *,
                   regimes=None, fit_predict=None,
                   fresh_start=FRESH_START,
                   block_bars=BLOCK_BARS) -> dict:
    """Prequential cumulative verdict over complete fresh
    blocks. ``fit_predict(Xv, y_up, y_dn, train_mask, rows)``
    returns (p_up, p_dn, p_up_calibrated) for ``rows``."""
    times = pd.DatetimeIndex(X.index)
    yu = label_array(y_up)
    yd = label_array(y_dn)
    if len(yu) != len(X) or len(yd) != len(X):
        raise ValueError(
            "evaluate_fresh: labels do not align with X")
    known = np.isfinite(yu) & np.isfinite(yd)
    blocks = plan_blocks(times, known, fresh_start, block_bars)
    if regimes is None:
        regimes = pd.DataFrame(
            {"trend": np.ones(len(X), dtype=int),
             "vol": np.zeros(len(X), dtype=int)}, index=X.index)
    if fit_predict is None:
        fit_predict = _default_fit_predict(X, y_up, y_dn)
    Xv = X.to_numpy(dtype=float)
    pos = np.arange(len(X))
    variants: dict[str, dict] = {}
    for spec in VARIANTS:
        p_up = np.full(len(X), np.nan)
        p_dn = np.full(len(X), np.nan)
        p_cal = np.full(len(X), np.nan)
        abstained = 0
        fit_failures = 0
        for block in blocks:
            base = known & (pos + HORIZON < block.min())
            groups = [block]
            if spec["match"]:
                keys = regimes.iloc[block][list(spec["match"])]
                groups = [block[(keys == key).all(axis=1)
                                 .to_numpy()]
                          for _key, key in
                          keys.drop_duplicates().iterrows()]
            for rows in groups:
                if not len(rows):
                    continue
                train = base.copy()
                for col in spec["match"]:
                    want = regimes[col].iloc[rows[0]]
                    train &= (regimes[col].to_numpy() == want)
                if train.sum() < MIN_TRAIN_ROWS:
                    abstained += len(rows)
                    continue
                try:
                    up, dn, cal = fit_predict(
                        Xv, y_up, y_dn, train, rows)
                except Exception:  # noqa: BLE001
                    # A fit that cannot train (e.g. single-class
                    # labels in a regime-matched subset — sklearn
                    # refuses) abstains on this group, recorded.
                    # It must not kill the whole evaluation: the
                    # old shape raised out of evaluate_fresh, no
                    # verdict was journaled, and the runner
                    # retried the same doomed fit every H1 bar.
                    abstained += len(rows)
                    fit_failures += 1
                    continue
                # A scorer emitting inf / >1 / wrong-length
                # probs states nothing on those rows.
                up, dn, cal = (prob_array(up), prob_array(dn),
                               prob_array(cal))
                if not (len(up) == len(dn) == len(cal)
                        == len(rows)):
                    abstained += len(rows)
                    continue
                p_up[rows], p_dn[rows], p_cal[rows] = up, dn, cal
        graded = np.concatenate(blocks) if blocks else \
            np.array([], dtype=int)
        # Scored only where ALL THREE stated probs are real
        # probabilities: a NaN dn/cal row used to enter AUC/ECE
        # and read as measured.
        scored = graded[np.isfinite(p_up[graded])
                        & np.isfinite(p_dn[graded])
                        & np.isfinite(p_cal[graded])] \
            if len(graded) else graded
        variants[spec["name"]] = _verdict(
            spec["name"], scored, yu, yd, p_up, p_dn, p_cal,
            np.asarray(atr_row, dtype=float),
            np.asarray(spread_row, dtype=float), abstained,
            fit_failures)
    live_variant = select_live(variants)
    return {
        "fresh_start": str(fresh_start),
        "block_bars": block_bars,
        "blocks_evaluated": len(blocks),
        "fresh_rows_graded": int(sum(len(b) for b in blocks)),
        "variants": variants,
        "live_variant": live_variant,
        "live_allowed": live_variant is not None,
        "status": "live" if live_variant else "blocked",
    }


def _verdict(name, scored, yu, yd, p_up, p_dn, p_cal,
             atr_row, spread_row, abstained,
             fit_failures=0) -> dict:
    if not len(scored):
        verdict = evaluate_gates(system=f"forecast-fresh-{name}")
        return {"n_scored": 0, "abstained": abstained,
                "fit_failures": fit_failures,
                "auc_up": None, "auc_dn": None, "ece_up": None,
                "fired": 0, "hit_rate": None, "verdict": verdict}
    up, dn, cal = p_up[scored], p_dn[scored], p_cal[scored]
    y_u, y_d = yu[scored], yd[scored]
    fired = np.maximum(up, dn) >= THRESHOLD
    hit = np.where(up >= dn, y_u, y_d)
    atr_s, spread_s = atr_row[scored], spread_row[scored]
    measurable = (np.isfinite(atr_s) & (atr_s > 0)
                  & np.isfinite(spread_s) & (spread_s >= 0))
    # Unmeasurable friction refuses: NaN spread/ATR used to
    # survive the gate as if friction were zero.
    refused = fired & (~measurable | (
        spread_s / np.where(measurable, atr_s, 1.0) > 0.10))
    surviving = fired & ~refused
    chunks = []
    for part in np.array_split(np.arange(len(scored)), 3):
        aucs = [a for a in (_auc(y_u[part], up[part]),
                            _auc(y_d[part], dn[part]))
                if a is not None]
        chunks.append({"n": len(part),
                       "auc": min(aucs) if aucs else None})
    auc_up, auc_dn = _auc(y_u, up), _auc(y_d, dn)
    verdict = evaluate_gates(
        system=f"forecast-fresh-{name}",
        oos={"n_holdout": len(scored), "auc_up": auc_up,
             "auc_dn": auc_dn, "horizon": HORIZON},
        calibration={"n": len(scored),
                     "ece": _ece(cal, y_u)},
        # n_signals is the fired total (friction.py's
        # convention); surviving here overstated the refused
        # ratio and checked the minimum on the wrong set.
        friction={"n_signals": int(fired.sum()),
                  "n_refused": int(refused.sum()),
                  "hit_rate": float(hit[surviving].mean())
                  if surviving.sum() else None},
        stability={"chunks": chunks,
                   "pooled_auc": min(
                       a for a in (auc_up, auc_dn)
                       if a is not None) if auc_up is not None
                   and auc_dn is not None else None})
    return {
        "n_scored": len(scored),
        "abstained": abstained,
        "fit_failures": fit_failures,
        "auc_up": auc_up, "auc_dn": auc_dn,
        "ece_up": _ece(cal, y_u),
        "fired": int(fired.sum()),
        "hit_rate": float(hit[surviving].mean())
        if surviving.sum() else None,
        "base_up": float(y_u.mean()), "base_dn": float(y_d.mean()),
        "verdict": verdict,
    }


# ------------------------------------------------------------ frames

def evaluate_frames(frames: dict, now=None) -> dict:
    """Live adapter: stack frames -> MTF frame + labels +
    regimes -> cumulative fresh verdict. Same frame/label
    convention as scripts/forecast_fresh_gate.py.

    ``now`` caps the data at bars CLOSED by then: a frame
    carrying future-dated bars (broker server-time skew, a
    misconverted stamp) would otherwise mint labels from
    outcomes that have not happened and grade the fresh
    window on the future. The runner always passes it."""
    from . import mtf as mtf_mod
    from .labels import build_labels_for_horizon
    from .mtf import TF_MINUTES, build_mtf_frame
    if now is not None:
        cap = pd.Timestamp(now)
        if pd.isna(cap):
            raise ValueError(
                "evaluate_frames: now is not a timestamp")
        if cap.tzinfo is None:
            cap = cap.tz_localize("UTC")
        capped = {}
        for tf, frame in frames.items():
            minutes = TF_MINUTES.get(tf)
            if frame is None or len(frame) == 0 \
                    or minutes is None \
                    or not isinstance(frame.index,
                                      pd.DatetimeIndex):
                capped[tf] = frame
                continue
            idx = frame.index
            if idx.tz is None:
                idx = idx.tz_localize("UTC")
            keep = idx + pd.Timedelta(minutes=minutes) <= cap
            capped[tf] = frame[np.asarray(keep)]
        frames = capped
    X = build_mtf_frame(frames)
    h1_close = mtf_mod.close_stamped_frames(frames)["H1"]
    atr = mtf_mod._atr(h1_close)
    labels = build_labels_for_horizon(
        h1_close, atr.to_numpy(dtype=float), HORIZON)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    atr_row = atr.reindex(X.index).to_numpy(dtype=float)
    # Unknown spread stays NaN (refused at the friction gate),
    # never 0 = fabricated zero friction.
    spread_row = (pd.to_numeric(
        h1_close["spread"].reindex(X.index), errors="coerce")
        .to_numpy(dtype=float) * 0.001) \
        if "spread" in h1_close else np.full(len(X), np.nan)
    regimes = regime_labels(
        h1_close["close"].reindex(X.index),
        atr.reindex(X.index))
    return evaluate_fresh(X, y_up, y_dn, atr_row, spread_row,
                          regimes=regimes)


def fresh_block_count(h1_index, now=None) -> int:
    """Cheap trigger count from the H1 index alone: complete
    blocks of fresh rows whose labels can exist (decision +
    horizon bars present). The full evaluation re-plans from
    the MTF frame; this only decides whether to wake it."""
    times = pd.DatetimeIndex(h1_index)
    if times.tz is None:
        times = times.tz_localize("UTC")
    times = times[~times.isna()].unique()
    if now is not None:
        cap = pd.Timestamp(now)
        if pd.isna(cap):
            return 0
        if cap.tzinfo is None:
            cap = cap.tz_localize("UTC")
        times = times[times <= cap]
    fresh = int((times >= FRESH_START).sum())
    labelled = max(0, fresh - HORIZON)
    return labelled // BLOCK_BARS
