"""Forecast E2 — the large-move objective + LIVE calibration.

E1 journaled the ensemble's forecasts (per-horizon up/dn
PERCENTILE RANKS — a rank of 90 means the model's big-move score
for that direction sits at the 90th percentile of its reference
distribution; it is not a probability and nothing in here ever
treats it as one).  E2 adds the two things E1's records were
missing:

1. **The magnitude read.**  Direction is only half the forecast
   question; the other half is "is a LARGE move coming at all,
   whichever way it breaks?"  Derived per horizon from the same
   ranks: ``move_pressure`` (the stronger direction's rank),
   ``lean`` (up − dn), ``conviction`` (|lean|).  A horizon with
   both ranks low is a forecast of QUIET; one with either rank
   extreme is a forecast of motion.  Journaled as its own block
   so downstream consumers (the judgment evidence feed, E3)
   read magnitude and direction as separate facts.

2. **Live calibration.**  Offline walk-forward calibration
   (evaluate.calibration) describes the TRAINING distribution.
   This book describes the LIVE one: every journaled forecast is
   resolved against the bars that actually followed, under the
   label geometry it was trained on (labels.build_labels — the
   barrier race: fav × ATR reached before adv × ATR), and folded
   into rank bands.  A calibrated ranker shows empirical
   resolution rates that CLIMB with the band and a top band whose
   rate is a multiple of the base rate (lift).  The magnitude
   read calibrates the same way: how often did a clean big move
   (either direction) actually resolve, per move-pressure band?

Pure core: the runner owns cadence, journaling and persistence
calls; everything here is a function of its inputs.

F1 (2026-11-03) extends resolution: :func:`realized_outcomes`
captures the realized endpoint return and excursions per horizon
alongside the barrier-race outcome, and the state gains a bounded
``samples`` ring (one entry per resolved forecast-horizon) — the
conditioning pool the outlook (forecast/outlook.py) estimates
from, and the raw material F3 scores the outlook against.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..state_io import atomic_write_json, quarantine
from ._guard import (
    fin,
    frame_arrays,
    label01,
    label_array,
    pos_int,
    prob_array,
    rank100,
)
from .labels import build_labels_for_horizon, spec_for

#: Percentile-rank bands for calibration.  Edges follow the
#: alerting threshold (80) so the band the desk actually acts on
#: is measured on its own.
RANK_BANDS: tuple[tuple[float, float, str], ...] = (
    (0.0, 50.0, "0-50"),
    (50.0, 65.0, "50-65"),
    (65.0, 80.0, "65-80"),
    (80.0, 90.0, "80-90"),
    (90.0, 101.0, "90+"),
)


def band_for_rank(rank: float) -> str | None:
    """The calibration band a percentile rank falls in
    (None for non-finite ranks — an unscored direction is not
    evidence and is never bucketed)."""
    r = rank100(rank)
    if r is None:
        return None
    for lo, hi, name in RANK_BANDS:
        if lo <= r < hi:
            return name
    return None


def magnitude_block(horizons: dict) -> dict[str, dict[str, Any]]:
    """The large-move read, per horizon, from up/dn ranks.

    ``horizons`` is the journaled shape ``{str(h): {"up": r,
    "dn": r}}``.  Non-finite ranks stay visible as None — a
    horizon the ensemble could not score is reported unscored,
    never as quiet."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(horizons, dict):
        return out
    for key, pair in horizons.items():
        if not isinstance(pair, dict):
            pair = {}
        up_v, dn_v = rank100(pair.get("up")), rank100(pair.get("dn"))
        up_f = up_v if up_v is not None else float("nan")
        dn_f = dn_v if dn_v is not None else float("nan")
        if math.isfinite(up_f) and math.isfinite(dn_f):
            lean = up_f - dn_f
            out[str(key)] = {
                "move_pressure": max(up_f, dn_f),
                "lean": round(lean, 2),
                "conviction": round(abs(lean), 2),
                "side": "up" if lean > 0 else (
                    "dn" if lean < 0 else "flat"),
            }
        elif math.isfinite(up_f) or math.isfinite(dn_f):
            only = up_f if math.isfinite(up_f) else dn_f
            out[str(key)] = {
                "move_pressure": only,
                "lean": None, "conviction": None,
                "side": "up" if math.isfinite(up_f) else "dn",
            }
        else:
            out[str(key)] = {
                "move_pressure": None, "lean": None,
                "conviction": None, "side": None,
            }
    return out


def _bar_position(record: dict, h1: pd.DataFrame) -> int | None:
    """The forecast bar's position in the frame (None when the
    bar is not in the frame at all). Shared by the label
    resolution and the F1 realized-outcome capture so both read
    the same windows. Duplicate stamps resolve to the FIRST
    occurrence — the bar the forecast was made on; the last
    duplicate's window is a later bar's outcome. An unparseable
    or timezone-mismatched stamp is absent, never a crash."""
    if not isinstance(record, dict) or h1 is None:
        return None
    bar_time = record.get("bar_time")
    if bar_time is None:
        return None
    try:
        ts = pd.Timestamp(bar_time)
    except Exception:  # noqa: BLE001 — absent stamp
        return None
    index = h1.index
    if pd.isna(ts) or not isinstance(index, pd.DatetimeIndex):
        return None
    if (index.tz is None) != (ts.tzinfo is None):
        return None
    loc = index.get_loc(ts) if ts in index else None
    if loc is None:
        return None
    if isinstance(loc, (int, np.integer)):
        return int(loc)
    # Duplicated stamp: boolean mask / slice — first occurrence.
    if isinstance(loc, slice):
        return int(loc.start)
    return int(np.flatnonzero(np.asarray(loc))[0])


def resolve_record(record: dict, h1: pd.DataFrame,
                   atr_values: np.ndarray, *,
                   skip: tuple = ()) -> dict | None:
    """Resolve a journaled forecast against realized H1 bars.

    Returns None when the forecast's bar is not in the frame at
    all (the caller decides whether it fell out of the live
    window).  Otherwise returns ``{horizon: {"y_up": 0/1,
    "y_dn": 0/1}}`` for every horizon whose full label window
    has elapsed, plus ``{"void": [horizons]}`` for horizons whose
    label is unknowable (non-finite ATR at the forecast bar —
    the training pipeline calls those unknown too, never 0).
    Horizons still inside their window are simply absent.

    D7: ``skip`` names horizons already resolved (the caller's
    ``resolved`` list) — their labels are not rebuilt every
    cycle; the calibration cycle resolves 400 pending entries an
    hour and was rebuilding every elapsed horizon of every entry
    on every pass."""
    pos = _bar_position(record, h1)
    if pos is None:
        return None
    skip_keys = {str(s) for s in skip} \
        if isinstance(skip, (list, tuple, set, frozenset)) else set()
    try:
        atr_arr = np.asarray(atr_values, dtype=float)
    except (TypeError, ValueError):
        return {"void": sorted(
            {int(k) for k in (record.get("horizons") or {})
             if str(k).isdigit()})} if isinstance(
                 record.get("horizons"), dict) else {}
    if atr_arr.shape != (len(h1),):
        # Misaligned ATR labels the wrong bars: void, never guess.
        horizons = record.get("horizons")
        void_all = []
        if isinstance(horizons, dict):
            for k in horizons:
                try:
                    void_all.append(int(k))
                except (TypeError, ValueError):
                    continue
        return {"void": sorted(set(void_all))} if void_all else {}
    out: dict[str, Any] = {}
    void: list[int] = []
    horizons = record.get("horizons")
    for key in horizons if isinstance(horizons, dict) else {}:
        if str(key) in skip_keys:
            continue  # already resolved: labels not rebuilt
        try:
            horizon = int(key)
            spec_for(horizon)
        except (ValueError, KeyError):
            continue  # unregistered geometry: never labelled ad hoc
        if pos + horizon >= len(h1):
            continue  # window still open
        start = max(0, pos - 2)
        end = pos + horizon + 1
        frame = h1.iloc[start:end]
        atr_slice = atr_arr[start:end]
        labels = build_labels_for_horizon(frame, atr_slice, horizon)
        row = labels.iloc[pos - start]
        if not np.isfinite(row["y_up"]) \
                or not np.isfinite(row["y_dn"]):
            void.append(horizon)
            continue
        out[str(horizon)] = {"y_up": int(row["y_up"]),
                             "y_dn": int(row["y_dn"])}
    if void:
        out["void"] = void
    return out


#: Cap on the resolved-sample ring in the calibration state —
#: the F1 outlook's conditioning pool.  Bounded so the state
#: file stays small; the oldest samples age out first.
SAMPLE_RING_CAP = 1500


# ------------------------------------------------- probability calibration
# Audit P5 fix: the gate measures ECE on the ensemble's raw mean
# probabilities, and the raw ensemble is systematically
# overconfident (ECE 0.111 on the holdout — the middle bins read
# ~0.1 above their hit rate). The rank-band book above is NOT a
# probability calibrator. Platt scaling (logistic regression on
# the log-odds of the raw probability) is the calibrator, fitted
# on FORWARD out-of-fold probs from the TRAIN rows only — never
# the holdout, never the rows the models themselves trained on
# (see mtf._forward_oof_probs). Platt is monotonic, so the live
# percentile ranks it feeds are unchanged.

def fit_platt_calibrator(probs, labels):
    """Fit a Platt calibrator: logistic regression on the log-odds
    of the raw probability. Returns the fitted classifier.

    Raises ValueError when the labels carry a single class or
    fewer than 20 usable rows — a calibrator cannot be fitted
    from one outcome or from nothing."""
    from sklearn.linear_model import LogisticRegression

    p = prob_array(probs)
    y = label_array(labels)
    if len(p) != len(y):
        raise ValueError(
            "cannot fit Platt calibrator: probs/labels misaligned")
    mask = np.isfinite(p) & np.isfinite(y)
    p, y = p[mask], y[mask]
    if len(np.unique(y)) < 2:
        raise ValueError(
            "cannot fit Platt calibrator: labels carry a single "
            "class")
    if len(p) < 20:
        raise ValueError(
            f"cannot fit Platt calibrator: only {len(p)} usable "
            "rows")
    clipped = np.clip(p, 1e-6, 1 - 1e-6)
    logit = np.log(clipped / (1 - clipped)).reshape(-1, 1)
    clf = LogisticRegression(C=1.0, max_iter=1000)
    clf.fit(logit, y)
    return clf


def apply_platt_calibrator(calibrator, probs):
    """Map raw probabilities through a fitted Platt calibrator.

    Output is clipped to [0.01, 0.99]: a calibrated probability
    is never stated as certain."""
    p = prob_array(probs)
    out = np.full(len(p), np.nan)
    ok = np.isfinite(p)
    if not ok.any():
        return out
    # Corrupt probabilities are absent: predict_proba on a
    # NaN logit raised in sklearn, crashing the live caller
    # instead of stating nothing for that row.
    clipped = np.clip(p[ok], 1e-6, 1 - 1e-6)
    logit = np.log(clipped / (1 - clipped)).reshape(-1, 1)
    proba = np.asarray(calibrator.predict_proba(logit), dtype=float)
    classes = list(getattr(calibrator, "classes_", [0, 1]))
    if proba.ndim != 2 or 1 not in classes \
            or len(proba) != int(ok.sum()):
        return out
    out[ok] = np.clip(
        prob_array(proba[:, classes.index(1)]), 0.01, 0.99)
    return out


def realized_outcomes(record: dict, h1: pd.DataFrame) -> dict:
    """F1: realized endpoint return + excursions per horizon for
    a journaled forecast — the resolution side of the outlook.

    Same windows :func:`resolve_record` labels.  Returns
    ``{str(h): {"ret_pct": float, "run_up": float, "run_dn":
    float}}`` for every registered horizon whose full window has
    elapsed: ``ret_pct`` is the endpoint return % (close[t+h] vs
    close[t]); ``run_up`` = max high in the window − close[t]
    and ``run_dn`` = close[t] − min low in the window — the two
    direction-neutral excursion primitives from which F3 derives
    direction-relative favourable/adverse and scores point
    error, interval coverage and excursion quality against the
    journaled outlook.  Horizons still inside their window are
    absent; an unknown bar returns {}."""
    pos = _bar_position(record, h1)
    if pos is None:
        return {}
    arrays, sound = frame_arrays(h1)
    if arrays is None or not sound[pos]:
        return {}
    close, high, low = arrays["close"], arrays["high"], arrays["low"]
    ref = close[pos]
    out: dict[str, Any] = {}
    horizons = record.get("horizons")
    for key in horizons if isinstance(horizons, dict) else {}:
        # Exact horizon keys only: int(inf) raised OverflowError
        # out of the resolution cycle; int(True)/int(24.9)
        # fabricated a registered horizon.
        horizon = pos_int(key) or (int(key) if isinstance(
            key, str) and key.isdigit() else None)
        if horizon is None:
            continue
        try:
            spec_for(horizon)
        except KeyError:
            continue  # unregistered geometry: never measured ad hoc
        if pos + horizon >= len(h1):
            continue  # window still open
        if not sound[pos + 1: pos + horizon + 1].all():
            continue  # corrupt bar in window: outcome unknown
        window_hi = high[pos + 1: pos + horizon + 1]
        window_lo = low[pos + 1: pos + horizon + 1]
        end_close = close[pos + horizon]
        ret_pct = fin((end_close / ref - 1.0) * 100.0)
        run_up = fin(window_hi.max() - ref)
        run_dn = fin(ref - window_lo.min())
        if ret_pct is None or run_up is None or run_dn is None:
            continue  # overflow outcome is unknown, never inf
        out[str(horizon)] = {
            "ret_pct": round(ret_pct, 4),
            "run_up": round(run_up, 2),
            "run_dn": round(run_dn, 2),
        }
    return out


class CalibrationBook:
    """Rank-band calibration over resolved live forecasts.

    Plain-dict backed (JSON-serializable) so the runner can
    persist it inside its state file verbatim."""

    def __init__(self, data: dict | None = None) -> None:
        # Persisted book data is untrusted after a crash/older
        # build: a list/string store used to crash view()/add()
        # far from the load.  Keep only well-shaped slots:
        # store -> {key: {numeric fields}}.
        clean: dict[str, Any] = {
            "dir": {}, "mag": {}, "base_dir": {}, "base_mag": {}}
        if isinstance(data, dict):
            for store in ("dir", "mag", "base_dir", "base_mag"):
                slots = data.get(store)
                if not isinstance(slots, dict):
                    continue
                for key, slot in slots.items():
                    if not isinstance(slot, dict):
                        continue
                    nums = {}
                    for f, v in slot.items():
                        if isinstance(v, bool) or not isinstance(
                                v, (int, float)) \
                                or not math.isfinite(v):
                            nums = None
                            break
                        nums[str(f)] = v
                    if nums is not None:
                        # Consistent slots only: a forged/corrupt
                        # slot (hits > n, negative n) would print
                        # rates above 1 into the trust feed.
                        n_v = nums.get("n")
                        if n_v is None or n_v < 0 \
                                or n_v != int(n_v):
                            continue
                        bad = False
                        for f in ("hits", "moves"):
                            if f in nums and not 0 <= nums[f] <= n_v:
                                bad = True
                        if "sum_rank" in nums and not (
                                0 <= nums["sum_rank"] <= 100 * n_v):
                            bad = True
                        if not bad:
                            clean[store][str(key)] = nums
        self.data = clean

    def add(self, record: dict, resolution: dict) -> int:
        """Fold one forecast's newly resolved horizons in.
        Returns how many horizons were folded. A resolution
        whose labels are not exactly 0/1 folds NOTHING for that
        horizon — y=2 used to print a base rate of 2.0 into
        the trust feed."""
        folded = 0
        if not isinstance(record, dict) \
                or not isinstance(resolution, dict):
            return 0
        horizons = record.get("horizons")
        magnitude = record.get("magnitude")
        horizons = horizons if isinstance(horizons, dict) else {}
        magnitude = magnitude if isinstance(magnitude, dict) else {}
        for key, outcome in resolution.items():
            if key == "void" or not isinstance(outcome, dict):
                continue
            y_up, y_dn = label01(outcome.get("y_up")), \
                label01(outcome.get("y_dn"))
            if y_up is None or y_dn is None:
                continue
            pair = horizons.get(key)
            if not isinstance(pair, dict):
                try:
                    pair = horizons.get(int(key))
                except (TypeError, ValueError):
                    pair = None
            pair = pair if isinstance(pair, dict) else {}
            for direction, y in (("up", y_up), ("dn", y_dn)):
                rank = rank100(pair.get(direction))
                band = band_for_rank(rank)
                base = self.data["base_dir"].setdefault(
                    f"{key}|{direction}", {"n": 0, "hits": 0})
                base["n"] = int(base.get("n") or 0) + 1
                base["hits"] = int(base.get("hits") or 0) + y
                if band is not None:
                    slot = self.data["dir"].setdefault(
                        f"{key}|{direction}|{band}",
                        {"n": 0, "sum_rank": 0.0, "hits": 0})
                    slot["n"] = int(slot.get("n") or 0) + 1
                    slot["sum_rank"] = round(
                        float(slot.get("sum_rank") or 0.0) + rank, 2)
                    slot["hits"] = int(slot.get("hits") or 0) + y
            moved = 1 if (y_up or y_dn) else 0
            mag = magnitude.get(key)
            if not isinstance(mag, dict):
                try:
                    mag = magnitude.get(int(key))
                except (TypeError, ValueError):
                    mag = None
            mag = mag if isinstance(mag, dict) else {}
            pressure = rank100(mag.get("move_pressure"))
            if pressure is None:
                ranks = [r for r in (rank100(pair.get("up")),
                                     rank100(pair.get("dn")))
                         if r is not None]
                pressure = max(ranks) if ranks else None
            base_m = self.data["base_mag"].setdefault(
                str(key), {"n": 0, "moves": 0})
            base_m["n"] = int(base_m.get("n") or 0) + 1
            base_m["moves"] = int(base_m.get("moves") or 0) + moved
            band = band_for_rank(pressure)
            if band is not None:
                slot = self.data["mag"].setdefault(
                    f"{key}|{band}",
                    {"n": 0, "sum_rank": 0.0, "moves": 0})
                slot["n"] = int(slot.get("n") or 0) + 1
                slot["sum_rank"] = round(
                    float(slot.get("sum_rank") or 0.0) + pressure, 2)
                slot["moves"] = int(slot.get("moves") or 0) + moved
            folded += 1
        return folded

    def view(self) -> dict[str, Any]:
        """The readable calibration: per horizon, per direction,
        band rates against the base rate (lift), and the same for
        the magnitude read."""
        def _bands(store: dict, prefix: str, hit_key: str,
                   base: dict | None) -> list[dict[str, Any]]:
            rows = []
            base_rate = None
            if base and base.get("n"):
                base_rate = float(base.get(
                    "hits" if hit_key == "hits" else "moves")
                    or 0) / base["n"]
            for _lo, _hi, name in RANK_BANDS:
                slot = store.get(f"{prefix}|{name}")
                if not slot or not slot.get("n"):
                    continue
                rate = float(slot.get(hit_key) or 0) / slot["n"]
                rows.append({
                    "band": name, "n": slot["n"],
                    "mean_rank": round(
                        float(slot.get("sum_rank") or 0.0)
                        / slot["n"], 1),
                    "rate": round(rate, 4),
                    "lift": (round(rate / base_rate, 2)
                             if base_rate else None),
                })
            return rows

        horizons: dict[str, Any] = {}
        keys = set()
        for store in (self.data["dir"], self.data["mag"]):
            for k in store:
                keys.add(k.split("|")[0])
        for h in sorted((k for k in keys if str(k).isdigit()),
                        key=lambda x: int(x)):
            entry: dict[str, Any] = {}
            for direction in ("up", "dn"):
                base = self.data["base_dir"].get(f"{h}|{direction}")
                entry[direction] = {
                    "base_rate": (round(float(base.get("hits") or 0)
                                        / base["n"], 4)
                                  if base and base.get("n") else None),
                    "n": (base or {}).get("n", 0),
                    "bands": _bands(self.data["dir"],
                                    f"{h}|{direction}", "hits", base),
                }
            base_m = self.data["base_mag"].get(h)
            entry["magnitude"] = {
                "base_rate": (round(float(base_m.get("moves") or 0)
                                    / base_m["n"], 4)
                              if base_m and base_m.get("n") else None),
                "n": (base_m or {}).get("n", 0),
                "bands": _bands(self.data["mag"], h, "moves", base_m),
            }
            horizons[h] = entry
        return {"horizons": horizons}


def fresh_state() -> dict[str, Any]:
    return {"pending": [], "book": {}, "resolved_total": 0,
            "since_summary": 0, "last_summary_day": None,
            "last_cycle_bar": None, "dropped": 0, "void": 0,
            # F1: resolved-sample ring — one entry per resolved
            # (forecast, horizon) with its journaled ranks and
            # realized outcomes; the outlook's conditioning pool.
            "samples": [],
            # F2: the LIVE probability book (forecast/trained.py
            # ProbabilityBook data) — stated probabilities by
            # source, resolved against realized direction classes;
            # graduation reads the trained source from here.
            "prob_book": {}}


def load_state(path: Path) -> tuple[dict[str, Any], bool]:
    """(state, quarantined).  Missing file = fresh state.
    Unreadable/corrupt = the file is renamed aside (never
    overwriting an earlier quarantine) and a fresh state
    returned — calibration history is evidence, and a torn
    evidence file is quarantined, never silently overwritten.
    Well-formed JSON with poisoned field types is validated
    field by field: a string ``pending`` or ``resolved_total``
    used to crash the resolution cycle far from the load."""
    state = fresh_state()
    if not path.exists():
        return state, False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise TypeError("state is not an object")
    except Exception:
        quarantine(path)
        return state, True
    for key in ("pending", "samples"):
        if isinstance(loaded.get(key), list):
            state[key] = [e for e in loaded[key]
                          if isinstance(e, dict)]
    for key in ("book", "prob_book", "fresh_gate"):
        if isinstance(loaded.get(key), dict):
            state[key] = loaded[key]
    for key in ("resolved_total", "since_summary", "dropped",
                "void"):
        v = loaded.get(key)
        if isinstance(v, int) and not isinstance(v, bool) \
                and v >= 0:
            state[key] = v
    for key in ("last_summary_day", "last_cycle_bar"):
        if isinstance(loaded.get(key), str):
            state[key] = loaded[key]
    # Unknown keys ride along only when JSON-shaped scalars/
    # containers — forward compatibility without type poison
    # in the known fields above.
    for key, value in loaded.items():
        if key not in state:
            state[key] = value
    return state, False


def save_state(path: Path, state: dict[str, Any]) -> None:
    """Atomic strict-JSON write via the state_io seam (unique
    tmp, fsync, replace, directory fsync; non-finite -> null,
    never a bare NaN token the next load reads back as poison)."""
    atomic_write_json(path, state, separators=(",", ":"))
