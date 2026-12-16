"""Forecast governance (audit P5): predeclared gates, then live.

The gates are written in code BEFORE any evaluation runs, so a
pass is a fact about the forecast and not a fit to the data.
There is no shadow state in this system: a forecast that passes
all four gates is used LIVE on demo by judgment; a forecast that
fails a gate is BLOCKED from live use until it is fixed — it is
never parked in shadow, and the verdict says exactly which gate
failed and why.

Gate set ``p5-gates-v1`` (the thresholds are the audit's own):
- out_of_sample: chronological holdout, horizon 24, AUC >= 0.55
  in BOTH directions (up and down) with n_holdout >= 50. A
  shuffled split is not chronological and fails validation.
- calibration: ECE <= 0.10 with n >= 60 (the same ceiling the
  live book's graduation gate already enforces).
- friction: the live friction limit (spread / stop > 0.10
  refuses the signal) applied to fired signals; the surviving
  set must still hit at a rate > 0.50, with n >= 10.
- stability: 3 chronological holdout chunks, each clearing
  AUC >= 0.55 with n >= 20 — a forecast that only works in one
  window is not stable.

A gate with no measurement is UNMEASURED, and unmeasured is
fail-closed: live use needs all four gates PASS.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass

import numpy as np

from ._guard import count as _count_exact
from ._guard import fin as _fin
from ._guard import pos_int as _pos_int

GATE_SET_VERSION = "p5-gates-v1"


@dataclass(frozen=True)
class GateSet:
    """The predeclared contract. Frozen: the thresholds are
    written once and cannot be moved after the fact — a gate
    that moves to fit the data is not a gate."""
    oos_min_auc: float = 0.55
    oos_min_holdout_n: int = 50
    oos_horizon: int = 24
    cal_max_ece: float = 0.10
    cal_min_n: int = 60
    friction_max_ratio: float = 0.10
    friction_min_n: int = 10
    stability_chunks: int = 3
    stability_min_auc: float = 0.55
    stability_min_chunk_n: int = 20


GATES = GateSet()

PASS = "PASS"
FAIL = "FAIL"
UNMEASURED = "UNMEASURED"


# ------------------------------------------------- chronological split

def chronological_split(n: int, holdout_frac: float = 0.20,
                        horizon: int = 24
                        ) -> tuple[np.ndarray, np.ndarray]:
    """Time-ordered train/holdout split with a horizon purge.

    The holdout is the LAST ``holdout_frac`` of rows. Train rows
    whose label window (``horizon`` bars forward) reaches into
    the holdout are dropped — a label that overlaps the holdout
    is a leak, not training data. Returns (train_idx,
    holdout_idx) as sorted int arrays.
    """
    h = _pos_int(horizon)
    frac = _fin(holdout_frac)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n <= 0:
        raise ValueError("cannot split: no rows")
    if h is None:
        raise ValueError(
            f"cannot split: horizon {horizon!r} is not a "
            "positive bar count (a negative horizon inverts "
            "the purge into a leak)")
    horizon = h
    if frac is None or not 0.0 < frac < 1.0:
        raise ValueError(
            f"cannot split: holdout_frac {holdout_frac!r} is "
            "not inside (0, 1)")
    cut = int(n * (1.0 - frac))
    if cut <= horizon:
        raise ValueError(
            f"cannot split {n} rows: too few for a "
            f"chronological holdout with horizon {horizon}")
    train = np.arange(0, cut - horizon, dtype=int)
    holdout = np.arange(cut, n, dtype=int)
    return train, holdout


def anchored_split(n: int, holdout_start: int, horizon: int = 24
                   ) -> tuple[np.ndarray, np.ndarray]:
    """Time-ordered train/holdout split with a FIXED holdout window.

    The holdout starts at row ``holdout_start`` — a fixed position,
    not a fraction of the row count. When earlier data is prepended
    to train (the forecast bottoming-data lane: Dec 2025 – Mar 2026
    M1 added ahead of the Apr–Oct 2026 frame), the holdout rows do
    not move: the same rows, the same decision instant, the same
    test. The 80/20 procedure detail changes only in this one way
    — the holdout is a fixed window rather than 20% of a larger
    set — because the holdout is the test, and moving the test to
    make it pass is not an option. Train rows whose label window
    (``horizon`` bars forward) reaches into the holdout are purged,
    exactly as in ``chronological_split``. Returns (train_idx,
    holdout_idx) as sorted int arrays.

    On the base frame (2316 rows, holdout starting at 1852) this
    returns exactly what ``chronological_split(2316, 0.20, 24)``
    returns — the anchored split reproduces the fractional split
    where the frame has not grown; it only stops the holdout from
    drifting once it has.
    """
    h = _pos_int(horizon)
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) \
            or n <= 0:
        raise ValueError("cannot split: no rows")
    if h is None:
        raise ValueError(
            f"cannot split: horizon {horizon!r} is not a "
            "positive bar count")
    horizon = h
    if isinstance(holdout_start, bool) or not isinstance(
            holdout_start, (int, np.integer)) \
            or not 0 < holdout_start < n:
        raise ValueError(
            f"cannot split {n} rows: holdout start {holdout_start} "
            "is not inside the frame")
    if holdout_start <= horizon:
        raise ValueError(
            f"cannot split {n} rows: holdout start {holdout_start} "
            f"leaves no purged train with horizon {horizon}")
    train = np.arange(0, holdout_start - horizon, dtype=int)
    holdout = np.arange(holdout_start, n, dtype=int)
    return train, holdout


def validate_split(train_idx, holdout_idx, horizon: int = 24
                   ) -> None:
    """Raise ValueError unless the split is chronological and
    horizon-purged. A shuffled split fails here — it is not a
    chronological holdout, however good its score looks."""
    if _pos_int(horizon) is None:
        raise ValueError(
            f"split horizon {horizon!r} is not a positive bar "
            "count — a negative horizon inverts the purge")
    def _exact_idx(values, name):
        # Bool/str/float indices coerced under dtype=float
        # ([False, True] and ["0", "1"] validated as a split).
        try:
            raw = np.asarray(values, dtype=object)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"split {name} indices are not numeric") from exc
        if raw.ndim != 1:
            raise ValueError(
                f"split {name} indices must be non-negative ints")
        out = []
        for v in raw:
            # Exact ints only: an integral float index is
            # still a coerced measurement of position.
            c = _count_exact(v) if isinstance(
                v, (int, np.integer)) \
                and not isinstance(v, bool) else None
            if c is None:
                raise ValueError(
                    f"split {name} indices must be "
                    "non-negative ints")
            out.append(c)
        return np.asarray(out, dtype=float)

    train = _exact_idx(train_idx, "train")
    hold = _exact_idx(holdout_idx, "holdout")
    if len(train) == 0 or len(hold) == 0:
        raise ValueError("split is empty: no train or no holdout rows")
    if len(np.intersect1d(train, hold)):
        raise ValueError("split overlaps: a row is in both halves")
    if not (np.diff(train) > 0).all() or not (np.diff(hold) > 0).all():
        raise ValueError(
            "split is not chronological: indices are not in time order")
    if train.max() >= hold.min():
        raise ValueError(
            "split is not chronological: train rows run past the "
            "holdout start")
    if not (train + horizon < hold.min()).all():
        raise ValueError(
            f"split is not horizon-purged: a train row's {horizon}-bar "
            "label window reaches the holdout")


# ------------------------------------------------------------ gate logic

def _unit(value) -> bool:
    """A measured rate/AUC/ECE: finite and inside [0, 1].
    NaN comparisons are all False, so an unguarded gate PASSes
    on NaN — measured 2026-12-12, all four gates live on NaN."""
    v = _fin(value)
    return v is not None and 0.0 <= v <= 1.0


def _exact_count(value) -> int | None:
    # Exact int counts only: 50.5 rows is not a measurement,
    # and neither is 50.0 — a count that arrived as a float
    # was not counted, it was typed.
    if isinstance(value, bool) or not isinstance(
            value, (int, np.integer)):
        return None
    v = int(value)
    return v if 0 <= v <= 10 ** 9 else None


def _count(value) -> bool:
    return _exact_count(value) is not None


def _gate(name: str, verdict: str, detail: str,
          measured: dict | None = None) -> dict:
    return {"verdict": verdict, "detail": detail,
            "measured": measured or {}}


def _oos_gate(oos) -> dict:
    if oos is None or not isinstance(oos, dict):
        return _gate("out_of_sample", UNMEASURED,
                     "no out-of-sample measurement")
    n = oos.get("n_holdout")
    auc_up = oos.get("auc_up")
    auc_dn = oos.get("auc_dn")
    horizon = oos.get("horizon")
    measured = {"n_holdout": n, "auc_up": auc_up, "auc_dn": auc_dn,
                "horizon": horizon}
    if _pos_int(horizon) != GATES.oos_horizon:
        return _gate("out_of_sample", FAIL,
                     f"measured at horizon {horizon}, "
                     f"gate is {GATES.oos_horizon}", measured)
    if not _count(n) or n < GATES.oos_min_holdout_n:
        return _gate("out_of_sample", FAIL,
                     f"n_holdout {n} < {GATES.oos_min_holdout_n}",
                     measured)
    if not _unit(auc_up) or not _unit(auc_dn):
        return _gate("out_of_sample", FAIL,
                     "one direction has no valid AUC", measured)
    if auc_up < GATES.oos_min_auc or auc_dn < GATES.oos_min_auc:
        return _gate(
            "out_of_sample", FAIL,
            f"AUC up {auc_up:.3f} / down {auc_dn:.3f} "
            f"below {GATES.oos_min_auc}", measured)
    return _gate("out_of_sample", PASS,
                 f"AUC up {auc_up:.3f} / down {auc_dn:.3f} "
                 f"on n={n}", measured)


def _calibration_gate(calibration) -> dict:
    if calibration is None or not isinstance(calibration, dict):
        return _gate("calibration", UNMEASURED,
                     "no calibration measurement")
    n = calibration.get("n")
    ece = calibration.get("ece")
    measured = {"n": n, "ece": ece}
    if "ece_dn" in calibration:
        measured["ece_dn"] = calibration.get("ece_dn")
    if not _count(n) or n < GATES.cal_min_n:
        return _gate("calibration", FAIL,
                     f"n {n} < {GATES.cal_min_n}", measured)
    if not _unit(ece):
        return _gate("calibration", FAIL,
                     "no valid ECE measured", measured)
    if ece > GATES.cal_max_ece:
        return _gate("calibration", FAIL,
                     f"ECE {ece:.3f} > {GATES.cal_max_ece}", measured)
    if "ece_dn" in calibration and (
            not _unit(calibration.get("ece_dn"))
            or calibration["ece_dn"] > GATES.cal_max_ece):
        return _gate("calibration", FAIL,
                     "down-direction ECE is not within the "
                     "calibration ceiling", measured)
    return _gate("calibration", PASS,
                 f"ECE {ece:.3f} on n={n}", measured)


def _friction_gate(friction) -> dict:
    if friction is None or not isinstance(friction, dict):
        return _gate("friction", UNMEASURED,
                     "no friction measurement")
    n = friction.get("n_signals")
    refused = friction.get("n_refused")
    hit_rate = friction.get("hit_rate")
    n_c, refused_c = _exact_count(n), _exact_count(refused)
    ratio = (refused_c / n_c) if n_c and refused_c is not None \
        and refused_c <= n_c else None
    measured = {"n_signals": n, "n_refused": refused,
                "refused_ratio": ratio, "hit_rate": hit_rate}
    if not _count(n) or n < GATES.friction_min_n:
        return _gate("friction", FAIL,
                     f"n_signals {n} < {GATES.friction_min_n}",
                     measured)
    if ratio is None or ratio > 1.0:
        return _gate("friction", FAIL,
                     "refused count is not a valid subset of "
                     "signals", measured)
    if ratio > GATES.friction_max_ratio:
        return _gate("friction", FAIL,
                     f"refused ratio {ratio:.3f} > "
                     f"{GATES.friction_max_ratio}", measured)
    if not _unit(hit_rate):
        return _gate("friction", FAIL,
                     "no valid hit rate on the surviving set",
                     measured)
    if hit_rate <= 0.50:
        return _gate("friction", FAIL,
                     f"surviving-set hit rate {hit_rate:.3f} <= 0.50",
                     measured)
    # The hit rate is a count over the surviving set, stated
    # at some precision: 0.51 over 19 survivors is 9.69 hits —
    # no count rounds to it at 2dp (nearest 10/19 = 0.526).
    # Tolerance follows the stated precision (0.8 is a 1dp
    # statement); finer statements are held tighter.
    surviving = n_c - refused_c
    decimals = next(
        (d for d in range(5)
         if abs(hit_rate * 10 ** d
                - round(hit_rate * 10 ** d)) < 1e-9), 4)
    tol = 0.5 * 10 ** -decimals + 0.001
    if surviving < 1 or abs(
            hit_rate - round(hit_rate * surviving) / surviving) \
            > tol:
        return _gate("friction", FAIL,
                     "hit rate is not a possible count over the "
                     "surviving set", measured)
    return _gate("friction", PASS,
                 f"refused ratio {ratio:.3f}, surviving hit rate "
                 f"{hit_rate:.3f} on n={n}", measured)


def _stability_gate(stability) -> dict:
    if stability is None or not isinstance(stability, dict):
        return _gate("stability", UNMEASURED,
                     "no stability measurement")
    chunks = stability.get("chunks")
    if not isinstance(chunks, (list, tuple)):
        chunks = []
    # Deep copy: the verdict is a snapshot — aliasing the
    # caller's chunk dicts let a later mutation rewrite the
    # measured evidence inside an issued verdict.
    measured = {"chunks": copy.deepcopy(chunks),
                "pooled_auc": stability.get("pooled_auc")}
    if len(chunks) != GATES.stability_chunks:
        return _gate("stability", FAIL,
                     f"{len(chunks)} chunks != "
                     f"{GATES.stability_chunks} predeclared",
                     measured)
    pooled = stability.get("pooled_auc")
    if not _unit(pooled):
        return _gate("stability", FAIL,
                     "pooled AUC missing or not a valid AUC",
                     measured)
    if pooled < GATES.stability_min_auc:
        return _gate("stability", FAIL,
                     f"pooled AUC {pooled:.3f} < "
                     f"{GATES.stability_min_auc}", measured)
    for i, chunk in enumerate(chunks):
        if not isinstance(chunk, dict):
            return _gate("stability", FAIL,
                         f"chunk {i}: not a measurement",
                         measured)
        n = chunk.get("n")
        auc = chunk.get("auc")
        if not _count(n) or n < GATES.stability_min_chunk_n:
            return _gate("stability", FAIL,
                         f"chunk {i}: n {n} < "
                         f"{GATES.stability_min_chunk_n}", measured)
        if not _unit(auc) or auc < GATES.stability_min_auc:
            shown = f"{auc:.3f}" if _unit(auc) else "invalid"
            return _gate("stability", FAIL,
                         f"chunk {i}: AUC {shown} < "
                         f"{GATES.stability_min_auc}", measured)
    return _gate("stability", PASS,
                 f"{len(chunks)} chunks all >= "
                 f"{GATES.stability_min_auc}", measured)


def evaluate_gates(*, system: str, oos=None, calibration=None,
                   friction=None, stability=None) -> dict:
    """Evaluate the four predeclared gates and return the verdict.

    ``oos``: {"n_holdout", "auc_up", "auc_dn", "horizon"}.
    ``calibration``: {"n", "ece"}.
    ``friction``: {"n_signals", "n_refused", "hit_rate"}.
    ``stability``: {"chunks": [{"n", "auc"}], "pooled_auc"}.
    Any measurement may be None (unmeasured — fail-closed).

    The verdict has exactly two live states: "live" (all four
    gates PASS) or "blocked" (anything else). There is no third
    state — a blocked forecast is fixed until it passes, never
    parked in shadow.
    """
    gates = {
        "out_of_sample": _oos_gate(oos),
        "calibration": _calibration_gate(calibration),
        "friction": _friction_gate(friction),
        "stability": _stability_gate(stability),
    }
    blockers = [name for name, g in gates.items()
                if g["verdict"] != PASS]
    # Cross-field: the four measurements describe ONE holdout.
    # Every producer measures calibration over the WHOLE holdout
    # and stability as a 3-chunk partition OF the holdout, so
    # cal n and the chunk sum must COVER it exactly: cal n=60
    # over an n=1000 holdout (or chunks summing to 60) is a
    # cherry-picked subset passing gates the holdout never sat,
    # and counts past the holdout are counts no single
    # evaluation produces, however each gate reads alone
    # (bt5b).  Friction signals are a genuine subset (fired
    # rows only) and stay bounded, not covering.  Pooled AUC
    # pools the direction AUCs: 0.55 pooled over 0.99 chunks /
    # 0.90 directions is not their pool.
    def _m(name, key):
        return gates[name]["measured"].get(key)
    oos_n = _exact_count(_m("out_of_sample", "n_holdout"))
    cal_n = _exact_count(_m("calibration", "n"))
    fric_n = _exact_count(_m("friction", "n_signals"))
    chunks_m = _m("stability", "chunks")
    chunk_ns = [_exact_count(c.get("n")) for c in chunks_m] \
        if isinstance(chunks_m, list) and all(
            isinstance(c, dict) for c in chunks_m) else [None]
    pooled = _m("stability", "pooled_auc")
    auc_min = min(_m("out_of_sample", "auc_up"),
                  _m("out_of_sample", "auc_dn")) \
        if _unit(_m("out_of_sample", "auc_up")) \
        and _unit(_m("out_of_sample", "auc_dn")) else None
    if oos_n is not None and (
            (cal_n is not None and cal_n != oos_n)
            or (fric_n is not None and fric_n > oos_n)
            or (all(c is not None for c in chunk_ns)
                and len(chunk_ns) == GATES.stability_chunks
                and sum(chunk_ns) != oos_n)
            or (auc_min is not None and _unit(pooled)
                and abs(pooled - auc_min) > 0.05)):
        blockers.append("cross_field")
    # A verdict for no named system is not a live verdict:
    # live_use_decision already refused it, but consumers
    # reading live_allowed directly saw True on system=""/None.
    if not isinstance(system, str) or not system.strip():
        blockers.append("system")
    live = not blockers
    return {
        "system": system,
        "gate_set_version": GATE_SET_VERSION,
        "gates": gates,
        "live_allowed": live,
        "status": "live" if live else "blocked",
        "blockers": blockers,
    }


def live_use_decision(verdict: dict) -> str:
    """The one decision the verdict carries: "live" or "blocked".

    A passing verdict puts the forecast live on demo, used by
    judgment. A failing verdict blocks live use until the
    forecast is fixed. There is no shadow outcome.

    Deep, not shallow: {"live_allowed": true, "status":
    "live"} alone is a claim, not a verdict. The gate set
    must be the predeclared one, blockers empty, all four
    gates PASS — and the measured values inside those gates
    must re-earn the PASS when the gates are re-evaluated
    over them, so PASS stamps over failing measurements
    (or refused > signals, or a fourth stability chunk)
    read blocked."""
    if not isinstance(verdict, dict) \
            or verdict.get("live_allowed") is not True \
            or verdict.get("status") != "live" \
            or verdict.get("blockers") != [] \
            or verdict.get("gate_set_version") \
            != GATE_SET_VERSION:
        return "blocked"
    system = verdict.get("system")
    gates = verdict.get("gates")
    if not isinstance(system, str) or not system.strip() \
            or not isinstance(gates, dict) or set(gates) != {
                "out_of_sample", "calibration", "friction",
                "stability"}:
        return "blocked"
    measured = {}
    for name, gate in gates.items():
        if not isinstance(gate, dict) \
                or gate.get("verdict") != PASS \
                or not isinstance(gate.get("measured"), dict):
            return "blocked"
        measured[name] = gate["measured"]
    rechecked = evaluate_gates(
        system=system,
        oos=measured["out_of_sample"],
        calibration=measured["calibration"],
        friction=measured["friction"],
        stability=measured["stability"])
    return "live" if rechecked["live_allowed"] else "blocked"
