"""Temporal splitting with purge & embargo.

Ported shape: Nexus ``research/splitting.py`` (MIT) — temporal
TRAIN | VALIDATION | OOS splits and expanding-window walk-forward
folds; purge drops train samples whose outcome horizon crosses the
boundary, embargo drops samples decided within the embargo window
after a boundary (and, as in Nexus, train samples decided within the
embargo before it).  Negative purge/embargo raise: they would
silently disable the guard (Nexus BUG-244).  Explicit 0.0 stays legal.

GS defaults differ from Nexus's M1-scalp defaults (300s/60s): GS
playbooks hold up to 16 M15 bars (4h), so the default purge horizon
is 4h and the embargo one M15 bar.  Callers measuring other
timeframes pass their own.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .samples import TradeSample, exact_int, finite_number, validate_samples

DEFAULT_VALIDATION_FRAC = 0.2
DEFAULT_OOS_FRAC = 0.2
#: 16 M15 bars — the longest GS playbook hold (levels_qm/qm_m15).
DEFAULT_PURGE_SECONDS = 4 * 3600.0
#: One M15 bar.
DEFAULT_EMBARGO_SECONDS = 900.0


@dataclass(frozen=True)
class TemporalSplit:
    train: list[TradeSample]
    validation: list[TradeSample]
    oos: list[TradeSample]
    train_start: datetime
    train_end: datetime
    val_start: datetime
    val_end: datetime
    oos_start: datetime
    oos_end: datetime
    purged: int = 0
    embargoed: int = 0


@dataclass(frozen=True)
class WalkForwardFoldSplit:
    fold: int
    train: list[TradeSample]
    validation: list[TradeSample]
    oos: list[TradeSample]
    train_start: datetime
    train_end: datetime
    val_start: datetime
    val_end: datetime
    oos_start: datetime
    oos_end: datetime
    purged: int = 0
    embargoed: int = 0


def _check_guards(purge_seconds: float, embargo_seconds: float,
                  where: str) -> tuple[float, float]:
    # NaN purge/embargo disabled the guard silently (every
    # comparison False); inf overflowed downstream.  Exact
    # finite >= 0 only; explicit 0.0 stays the opt-out.
    out = []
    for name, value in (("purge_seconds", purge_seconds),
                        ("embargo_seconds", embargo_seconds)):
        v = finite_number(value)
        if v is None or v < 0:
            raise ValueError(
                f"{where}: {name}={value!r} is not finite and "
                ">= 0 — it would silently disable the leakage "
                "guard; pass 0.0 explicitly to opt out")
        out.append(v)
    return out[0], out[1]


def _check_fracs(val_frac, oos_frac) -> tuple[float, float]:
    val, oos = finite_number(val_frac), finite_number(oos_frac)
    if val is None or oos is None or not (0.0 <= val < 1.0) \
            or not (0.0 <= oos < 1.0) or val + oos >= 1.0:
        raise ValueError(
            f"val_frac/oos_frac must be finite, each in [0, 1), "
            f"summing < 1; got val={val_frac!r} oos={oos_frac!r}")
    return val, oos


def _sorted(samples: list[TradeSample]) -> list[TradeSample]:
    return sorted(samples, key=lambda s: (s.decision_ts, s.sample_id))


def _purge_embargo_train(block: list[TradeSample], boundary: datetime,
                         purge_seconds: float,
                         embargo_seconds: float) -> tuple[list, int, int]:
    kept, purged, embargoed = [], 0, 0
    for s in block:
        # Outcome horizon crosses into the next window: the label was
        # not knowable at the boundary — purge.  (Nexus shape; the
        # purge_seconds>0 gate keeps explicit 0.0 a true opt-out.)
        if purge_seconds > 0 and s.decision_ts <= boundary <= s.outcome_ts \
                and s.outcome_ts > boundary:
            purged += 1
            continue
        if embargo_seconds > 0 and \
                (boundary - s.decision_ts).total_seconds() <= embargo_seconds:
            embargoed += 1
            continue
        kept.append(s)
    return kept, purged, embargoed


def _embargo_after(block: list[TradeSample], boundary: datetime,
                   embargo_seconds: float) -> tuple[list, int]:
    if embargo_seconds <= 0:
        return list(block), 0
    kept = [s for s in block
            if (s.decision_ts - boundary).total_seconds() > embargo_seconds]
    return kept, len(block) - len(kept)


def _drop_shared_boundary_ts(block, next_block):
    """Drop earlier-side samples decided on the same bar as the
    next block's first decision.  Same decision timestamp = same
    bar's information on both sides of the boundary, whatever the
    purge/embargo opt-outs say — a structural overlap, not a
    window choice."""
    if not block or not next_block:
        return list(block), 0
    first_next = min(s.decision_ts for s in next_block)
    kept = [s for s in block if s.decision_ts < first_next]
    return kept, len(block) - len(kept)


def split_temporal(samples: list[TradeSample],
                   val_frac: float = DEFAULT_VALIDATION_FRAC,
                   oos_frac: float = DEFAULT_OOS_FRAC,
                   purge_seconds: float = DEFAULT_PURGE_SECONDS,
                   embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                   ) -> TemporalSplit:
    """Deterministic temporal TRAIN | VALIDATION | OOS split.

    Boundaries are index-derived from the population itself, never
    hardcoded dates.  Validation is the ``val_frac`` of what remains
    after the OOS tail (Nexus ``_index_split_boundaries`` shape).
    """
    purge_seconds, embargo_seconds = _check_guards(
        purge_seconds, embargo_seconds, "split_temporal")
    val_frac, oos_frac = _check_fracs(val_frac, oos_frac)
    ordered = _sorted(validate_samples(samples))
    n = len(ordered)
    if n == 0:
        z = datetime.min
        return TemporalSplit([], [], [], z, z, z, z, z, z)
    # Floors of 1 must not consume the population: with n=2 the
    # old shape put one sample in validation, one in OOS and
    # trained on nothing.  Cap each tail so train keeps >= 1
    # whenever the population allows it.
    oos_n = max(1, round(n * oos_frac)) if oos_frac > 0 else 0
    if val_frac > 0:
        oos_n = min(oos_n, max(0, n - 2))
    else:
        oos_n = min(oos_n, max(0, n - 1))
    remaining = n - oos_n
    val_n = max(1, round(max(remaining, 0) * val_frac)) if val_frac > 0 else 0
    val_n = min(val_n, max(0, remaining - 1))
    train_end = max(0, remaining - val_n)
    val_end = train_end + val_n
    boundary_tv = (ordered[train_end - 1].decision_ts if train_end > 0
                   else ordered[0].decision_ts)
    boundary_vo = (ordered[val_end - 1].decision_ts if val_end > 0
                   else boundary_tv)
    train, purged, emb_tr = _purge_embargo_train(
        ordered[:train_end], boundary_tv, purge_seconds, embargo_seconds)
    validation, emb_val = _embargo_after(
        ordered[train_end:val_end], boundary_tv, embargo_seconds)
    # Validation outcomes crossing into OOS leak the same way train
    # outcomes crossing into validation do — purge them too (GS
    # tightening over the Nexus shape, which purged train only).
    if purge_seconds > 0:
        before = len(validation)
        validation = [s for s in validation
                      if not (s.decision_ts <= boundary_vo < s.outcome_ts)]
        purged += before - len(validation)
    oos, emb_oos = _embargo_after(ordered[val_end:], boundary_vo,
                                  embargo_seconds)
    train, shared_tr = _drop_shared_boundary_ts(
        train, ordered[train_end:])
    validation, shared_val = _drop_shared_boundary_ts(
        validation, ordered[val_end:])
    purged += shared_tr + shared_val
    return TemporalSplit(
        train=train, validation=validation, oos=oos,
        train_start=ordered[0].decision_ts, train_end=boundary_tv,
        val_start=boundary_tv, val_end=boundary_vo,
        oos_start=boundary_vo, oos_end=ordered[-1].decision_ts,
        purged=purged, embargoed=emb_tr + emb_val + emb_oos)


def walk_forward_folds(samples: list[TradeSample], n_splits: int = 3,
                       purge_seconds: float = DEFAULT_PURGE_SECONDS,
                       embargo_seconds: float = DEFAULT_EMBARGO_SECONDS,
                       ) -> list[WalkForwardFoldSplit]:
    """Expanding-window walk-forward with purging + embargo.

    The population is cut into ``n_splits + 2`` blocks; fold k trains
    on every block before its validation block, validates on the
    next, and is graded out-of-sample on the block after that.
    Returns [] when the population cannot support the fold count
    (block < 3) — callers must report insufficiency, never a pass.
    """
    purge_seconds, embargo_seconds = _check_guards(
        purge_seconds, embargo_seconds, "walk_forward_folds")
    n_splits_i = exact_int(n_splits)
    if n_splits_i is None or n_splits_i < 1:
        raise ValueError(f"n_splits must be an int >= 1, got {n_splits!r}")
    n_splits = n_splits_i
    ordered = _sorted(validate_samples(samples))
    n = len(ordered)
    block = max(1, n // (n_splits + 2))
    if block < 3 or n < (n_splits + 2) * 3:
        return []
    folds: list[WalkForwardFoldSplit] = []
    for k in range(n_splits):
        val_start_idx = block + k * block
        val_end_idx = val_start_idx + block
        if val_end_idx > n:
            break
        oos_end_idx = min(n, val_end_idx + block)
        train_block = ordered[:val_start_idx]
        val_block = ordered[val_start_idx:val_end_idx]
        oos_block = ordered[val_end_idx:oos_end_idx]
        if len(train_block) < block or not val_block:
            break
        boundary = val_block[0].decision_ts
        boundary_oos = oos_block[0].decision_ts if oos_block else boundary
        train, purged, emb_tr = _purge_embargo_train(
            train_block, boundary, purge_seconds, embargo_seconds)
        validation, emb_val = _embargo_after(val_block, boundary,
                                             embargo_seconds)
        if purge_seconds > 0 and oos_block:
            before = len(validation)
            validation = [s for s in validation
                          if not (s.decision_ts <= boundary_oos
                                  < s.outcome_ts)]
            purged += before - len(validation)
        oos, emb_oos = _embargo_after(oos_block, boundary_oos,
                                      embargo_seconds)
        train, shared_tr = _drop_shared_boundary_ts(train, val_block)
        validation, shared_val = _drop_shared_boundary_ts(
            validation, oos_block)
        purged += shared_tr + shared_val
        folds.append(WalkForwardFoldSplit(
            fold=k + 1, train=train, validation=validation, oos=oos,
            train_start=ordered[0].decision_ts, train_end=boundary,
            val_start=boundary, val_end=boundary_oos,
            oos_start=boundary_oos,
            oos_end=(oos_block[-1].decision_ts if oos_block
                     else boundary_oos),
            purged=purged, embargoed=emb_tr + emb_val + emb_oos))
    return folds


def horizon_seconds(samples: list[TradeSample]) -> float:
    """Longest decision->outcome horizon in the population — the
    purge window a caller should use if it wants full separation."""
    samples = validate_samples(samples)
    if not samples:
        return 0.0
    return max((s.outcome_ts - s.decision_ts).total_seconds()
               for s in samples)


def embargo_delta(embargo_seconds: float) -> timedelta:
    v = finite_number(embargo_seconds)
    if v is None or v < 0:
        raise ValueError(
            f"embargo_seconds must be finite and >= 0, got "
            f"{embargo_seconds!r}")
    try:
        return timedelta(seconds=v)
    except OverflowError:
        raise ValueError(
            f"embargo_seconds={embargo_seconds!r} overflows") from None
