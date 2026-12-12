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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from .samples import TradeSample


def assert_no_future_decisions(samples: list[TradeSample],
                               as_of: datetime,
                               label: str = "samples") -> None:
    """Raise if any sample was DECIDED at/after ``as_of`` — discovery
    and validation may only use decisions strictly before it."""
    for s in samples:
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
    for s in train:
        if s.decision_ts <= boundary < s.outcome_ts:
            raise ValueError(
                f"Leakage violation in {label}: sample {s.sample_id} "
                f"decided {s.decision_ts.isoformat()} has outcome "
                f"{s.outcome_ts.isoformat()} crossing boundary "
                f"{boundary.isoformat()}")


@dataclass(frozen=True)
class ForwardStats:
    """Normalization parameters fit ONLY on train, applied forward."""

    mean: float
    std: float

    def apply(self, value: float) -> float:
        if self.std <= 0:
            return 0.0
        return (value - self.mean) / self.std


def fit_forward_stats(values: Sequence[float]) -> ForwardStats:
    """Mean/std of a TRAIN partition only.  The caller passes train
    values; this function cannot see validation/OOS by construction."""
    vals = [v for v in values if math.isfinite(v)]
    if not vals:
        return ForwardStats(0.0, 1.0)
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    std = math.sqrt(var)
    return ForwardStats(mean, std if std > 0 else 1.0)


def validate_no_oos_contamination(oos_result_used_in_train: bool = False,
                                  ) -> None:
    """Sentinel: a candidate modified after seeing OOS results is a
    NEW version and must be revalidated from scratch (Nexus spec 27).
    GS phrasing of the same law: no holdout tuning."""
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
    full = feature_fn(bars)
    if len(full) != len(bars):
        raise ValueError("feature_fn must return one row per bar")
    checked: list[int] = []
    for t in indices:
        if t < 0 or t >= len(bars):
            raise ValueError(f"index {t} outside bars (n={len(bars)})")
        trunc = feature_fn(bars.iloc[:t + 1])
        for col in full.columns:
            a, b = full[col].iloc[t], trunc[col].iloc[t]
            if isinstance(a, float) and isinstance(b, float) \
                    and math.isnan(a) and math.isnan(b):
                continue
            if isinstance(a, float) and isinstance(b, float) \
                    and (math.isnan(a) != math.isnan(b)):
                raise AssertionError(
                    f"causality leak: column {col!r} at bar {t} is "
                    f"{a!r} on full bars but {b!r} on bars truncated "
                    f"at {t} — it reads the future")
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if abs(float(a) - float(b)) > tol:
                    raise AssertionError(
                        f"causality leak: column {col!r} at bar {t} "
                        f"is {a!r} on full bars but {b!r} on bars "
                        f"truncated at {t} — it reads the future")
            elif a != b:
                raise AssertionError(
                    f"causality leak: column {col!r} at bar {t} is "
                    f"{a!r} on full bars but {b!r} truncated at {t}")
        checked.append(t)
    return checked
