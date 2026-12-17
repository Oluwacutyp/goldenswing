"""Leakage / lookahead defenses.

Ported shape: Nexus ``research/leakage.py`` (MIT) —
``assert_no_future_decisions``, train-only ``ForwardStats``, and the
iterative-OOS-contamination sentinel.  GS adds the truncation
causality check Nexus's mslie INV-008 invariant implies but their
research package does not mechanize: a feature function is causal
iff recomputing it on bars truncated at t reproduces the value at t
exactly.  That check is how ``smc_features`` is proven, and it works
for any GS feature frame.
"""
from __future__ import annotations

import math
import numbers
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from .samples import (
    TradeSample,
    exact_int,
    finite_number,
    secret_shaped,
    valid_datetime,
    validate_samples,
)


def _check_label(label) -> str:
    # The label is printed in leakage errors: control/bidi
    # text forges the message, secret-shaped text leaks.
    if not isinstance(label, str) or not label.strip() \
            or len(label) > 100 \
            or any(not ch.isprintable()
                   or ch in "\u2028\u2029" for ch in label) \
            or secret_shaped(label):
        raise ValueError("label must be a clean string")
    return label


def assert_no_future_decisions(samples: list[TradeSample],
                               as_of: datetime,
                               label: str = "samples") -> None:
    """Raise if any sample was DECIDED at/after ``as_of`` — discovery
    and validation may only use decisions strictly before it."""
    label = _check_label(label)
    samples = validate_samples(samples)
    if not valid_datetime(as_of):
        raise ValueError(f"as_of must be a real datetime, got {as_of!r}")
    for s in samples:
        if (s.decision_ts.tzinfo is None) != (as_of.tzinfo is None):
            raise ValueError("as_of tz mismatch with sample decision_ts")
        if s.decision_ts >= as_of:
            raise ValueError(
                f"Leakage violation in {label}: decision "
                f"{s.decision_ts.isoformat()} is not strictly before "
                f"as_of {as_of.isoformat()} (sample {s.sample_id})")


def assert_no_outcome_leakage(train: list[TradeSample],
                              boundary: datetime,
                              label: str = "train") -> None:
    """Raise if any train sample's outcome was still unknown at the
    boundary (its horizon crosses it) — the purge invariant, as an
    assertion a caller can run on any split it built itself."""
    label = _check_label(label)
    train = validate_samples(train)
    if not valid_datetime(boundary):
        raise ValueError(
            f"boundary must be a real datetime, got {boundary!r}")
    for s in train:
        if (s.decision_ts.tzinfo is None) != (boundary.tzinfo is None):
            raise ValueError("boundary tz mismatch with samples")
        if s.decision_ts >= boundary:
            # Decided on/after the boundary bar: that bar is
            # the later segment's first bar, so its information
            # is future information in the train set outright
            # (bt6b: equality passed before — the splitter drops
            # shared-boundary decisions, this assertion must too).
            raise ValueError(
                f"Leakage violation in {label}: sample "
                f"{s.sample_id} decided "
                f"{s.decision_ts.isoformat()} on/after boundary "
                f"{boundary.isoformat()}")
        if s.outcome_ts >= boundary:
            raise ValueError(
                f"Leakage violation in {label}: sample {s.sample_id} "
                f"decided {s.decision_ts.isoformat()} has outcome "
                f"{s.outcome_ts.isoformat()} on/after boundary "
                f"{boundary.isoformat()}")


@dataclass(frozen=True)
class ForwardStats:
    """Normalization parameters fit ONLY on train, applied forward."""

    mean: float
    std: float

    def __post_init__(self) -> None:
        # Exact type at construction: a subclass overriding
        # apply() never runs the base apply's check (bt6b).
        if type(self) is not ForwardStats:
            raise ValueError("ForwardStats subclass refused")
        if finite_number(self.mean) is None:
            raise ValueError(f"mean must be finite, got {self.mean!r}")
        std = finite_number(self.std)
        if std is None or std <= 0:
            raise ValueError(f"std must be finite and > 0, got {self.std!r}")

    def apply(self, value: float) -> float:
        # Exact type: a subclass overriding apply/__post_init__
        # can report any normalized value it likes (bt6b).
        if type(self) is not ForwardStats:
            raise ValueError("ForwardStats subclass refused")
        self.__post_init__()
        v = finite_number(value)
        if v is None:
            raise ValueError(f"value must be finite exact, got {value!r}")
        out = (v - float(self.mean)) / float(self.std)
        if not math.isfinite(out):
            raise ValueError("normalized value is not finite")
        return out


def fit_forward_stats(values: Sequence[float]) -> ForwardStats:
    """Mean/std of a TRAIN partition only.  The caller passes train
    values; this function cannot see validation/OOS by construction."""
    if isinstance(values, (str, bytes, dict)) or values is None:
        raise ValueError("values must be a sequence of finite numbers")
    try:
        raw = list(values)
    except TypeError:
        raise ValueError(
            "values must be a sequence of finite numbers") from None
    vals = []
    for v in raw:
        fv = finite_number(v)
        if fv is None:
            # inf/bool/str in train stats is corrupt data,
            # never silently dropped (that fabricated stats
            # over a different population than claimed).
            raise ValueError(f"train value not finite exact: {v!r}")
        vals.append(fv)
    if len(vals) < 2:
        raise ValueError(
            "cannot fit forward stats on fewer than two values "
            "— a single value has no measured scale")
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    if not (math.isfinite(mean) and math.isfinite(var)):
        raise ValueError("forward stats overflowed to non-finite")
    std = math.sqrt(var)
    if std <= 0:
        # Constant train values have no measured scale; the
        # old fabricated std=1.0 invented one (bt6b).
        raise ValueError(
            "cannot fit forward stats on constant values — "
            "zero measured variance, no honest scale")
    return ForwardStats(mean, std)


def validate_no_oos_contamination(oos_result_used_in_train: bool = False,
                                  ) -> None:
    """Sentinel: a candidate modified after seeing OOS results is a
    NEW version and must be revalidated from scratch (Nexus spec 27).
    GS phrasing of the same law: no holdout tuning."""
    if not isinstance(oos_result_used_in_train, bool):
        raise ValueError(  # noqa: TRY004 - domain validation
            f"oos_result_used_in_train must be a bool, got "
            f"{oos_result_used_in_train!r}")
    if oos_result_used_in_train:
        raise ValueError(
            "Iterative OOS contamination: an OOS result was fed back "
            "into a discovery/training loop. This creates a NEW "
            "version and requires revalidation from scratch.")


def assert_causal(feature_fn: Callable[[pd.DataFrame], pd.DataFrame],
                  bars: pd.DataFrame, indices: Sequence[int],
                  *, tol: float = 1e-9) -> list[int]:
    """Truncation-invariance causality proof.

    ``feature_fn(bars)`` must return a frame aligned positionally to
    ``bars``.  For each index t in ``indices``, recompute on
    ``bars.iloc[:t+1]`` and require row t to match the full-frame
    row t (numeric columns within ``tol``, others equal, NaN==NaN).
    Returns the indices checked; raises AssertionError naming the
    first leaking column/index.
    """
    tol_f = finite_number(tol)
    # Tol is a float-noise allowance, not a weakening knob:
    # tol=1e9 waved a shift(-1) leak through as "causal"
    # (back9c).  The stated proof tolerance may tighten,
    # never loosen past float noise.
    if tol_f is None or not 0 <= tol_f <= 1e-6:
        raise ValueError(
            f"tol must be finite in [0, 1e-6], got {tol!r}")
    tol = tol_f
    if not isinstance(bars, pd.DataFrame) or len(bars) == 0:
        raise ValueError("bars must be a non-empty DataFrame")
    if bars.columns.duplicated().any():
        raise ValueError("bars has duplicate columns")
    if bars.index.has_duplicates:
        raise ValueError(
            "bars has duplicate index labels — positional "
            "alignment to bars is ambiguous")
    if not callable(feature_fn):
        raise ValueError("feature_fn must be callable")  # noqa: TRY004 - domain validation
    if not isinstance(indices, (list, tuple)) or not indices:
        raise ValueError("indices must be a non-empty list of bar indices")
    checked_idx = []
    for t in indices:
        ti = exact_int(t)
        if ti is None or ti < 0 or ti >= len(bars):
            raise ValueError(f"index {t!r} outside bars (n={len(bars)})")
        if ti in checked_idx:
            raise ValueError(
                f"index {t!r} checked twice — duplicate "
                "checks inflate the proof")
        checked_idx.append(ti)
    # Copies, never the caller's frame: a feature function
    # that mutates its input must not poison the truncated
    # recomputation or the caller's bars (bt6b).
    full = feature_fn(bars.copy(deep=True))
    if not isinstance(full, pd.DataFrame) or len(full) != len(bars):
        raise ValueError("feature_fn must return one row per bar")
    if len(full.columns) == 0:
        raise ValueError(
            "feature_fn returned zero feature columns — "
            "causality of nothing is not a proof")
    if not full.index.equals(bars.index):
        raise ValueError(
            "feature_fn returned a misaligned index — values "
            "joined on index would attach to the wrong bars")
    if full.columns.duplicated().any():
        raise ValueError("feature_fn returned duplicate columns")
    checked: list[int] = []
    for t in checked_idx:
        trunc = feature_fn(bars.iloc[:t + 1].copy(deep=True))
        if not isinstance(trunc, pd.DataFrame) \
                or len(trunc) != t + 1 \
                or list(trunc.columns) != list(full.columns) \
                or not trunc.index.equals(bars.index[:t + 1]):
            raise ValueError(
                "feature_fn truncated frame shape/columns differ")
        for col in full.columns:
            a, b = full[col].iloc[t], trunc[col].iloc[t]
            a_num, b_num = finite_number(a), finite_number(b)
            a_nan = isinstance(a, float) and math.isnan(a)
            b_nan = isinstance(b, float) and math.isnan(b)
            if a_nan and b_nan:
                continue
            if a_nan != b_nan:
                raise AssertionError(
                    f"causality leak: column {col!r} at bar {t} is "
                    f"{a!r} on full bars but {b!r} on bars truncated "
                    f"at {t} — it reads the future")
            if a_num is not None and b_num is not None:
                if abs(a_num - b_num) > tol:
                    raise AssertionError(
                        f"causality leak: column {col!r} at bar {t} "
                        f"is {a!r} on full bars but {b!r} on bars "
                        f"truncated at {t} — it reads the future")
                continue
            # Non-finite numerics (inf == inf) are corrupt
            # feature values, never a causality proof.
            if isinstance(a, bool) or isinstance(b, bool) \
                    or _is_numberish(a) or _is_numberish(b):
                if not (isinstance(a, bool) and isinstance(b, bool)
                        and a == b):
                    raise AssertionError(
                        f"causality leak: column {col!r} at bar {t} "
                        f"is {a!r} on full bars but {b!r} truncated "
                        f"at {t} (non-finite/junk feature value)")
                continue
            try:
                equal = bool(a == b)
            except (TypeError, ValueError):
                equal = a is b
            if not equal:
                raise AssertionError(
                    f"causality leak: column {col!r} at bar {t} is "
                    f"{a!r} on full bars but {b!r} truncated at {t}")
        checked.append(t)
    return checked


def _is_numberish(value) -> bool:
    return isinstance(value, numbers.Real) \
        and not isinstance(value, bool)
