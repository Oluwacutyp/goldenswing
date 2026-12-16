"""Trading tests for the forecaster.

Two questions, answered with the Phase-2 exit machinery
(``simulate_signal_v2``) and the harness's sequential one-position
book — the same machinery that produced the +25.62% Combo-A book:

1. GATE test — does the forecaster ADD anything on top of the
   detector?  Take the Combo-A detector's signals; keep only those
   whose bar carries an out-of-fold ensemble probability (for the
   signal's own direction) at/above a threshold.  Compare the gated
   book against the plain book RESTRICTED TO THE SAME out-of-fold
   signal set (the fair comparison), and report the full-window
   plain book as the reproduction anchor.

2. STANDALONE test — if you traded every high-probability alert
   directly (no detector), what happens?  Alerts are fabricated
   signals built on the label's own geometry (stop 1x ATR beyond the
   signal close, target 2x ATR) and run through the same v2 exits;
   the buffered stop / partial / trail machinery means this is the
   label trade as the house would actually manage it, not the raw
   label.  A 24-bar cooldown between alerts limits overlap spam.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtest.harness import (
    ExitConfig,
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)
from ..golden.detector import GoldenSignal
from ._guard import _numeric_array, frame_arrays
from ._guard import count as _count
from ._guard import fin as _fin
from ._guard import unit as _unit
from .labels import ADV_MULT, FAV_MULT

GATE_THRESHOLDS = (0.5, 0.6)
ALERT_COOLDOWN = 24      # bars between standalone alerts


def _prob(value) -> float | None:
    """Probability or absent — np.bool_ is not a bool to
    isinstance, so the scalar guard alone waved True through
    as probability 1."""
    if isinstance(value, np.bool_):
        return None
    return _unit(value)


def _years(value) -> float:
    if isinstance(value, np.bool_):
        return 0.0
    v = _fin(value)
    return v if v is not None and v > 0 else 0.0


def _prob_map(probs) -> dict[int, tuple]:
    """{bar index: (ens_up, ens_dn)} from clean rows only:
    exact int index, numeric-dtype columns, no duplicates
    (a duplicated index made .loc return a frame and crash,
    or silently pick one of two claims)."""
    out: dict[int, tuple] = {}
    if probs is None or not hasattr(probs, "columns") \
            or probs.columns.duplicated().any() \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return out
    if any(probs[c].dtype.kind not in "fiu"
           for c in ("ens_up", "ens_dn")):
        return out
    dup = set(probs.index[probs.index.duplicated()])
    for t, pu, pdn in zip(probs.index, probs["ens_up"],
                          probs["ens_dn"]):
        if isinstance(t, (bool, np.bool_)) or not isinstance(
                t, (int, np.integer)) or t in dup:
            continue
        out[int(t)] = (_prob(pu), _prob(pdn))
    return out


def gate_test(df: pd.DataFrame, signals: list[GoldenSignal],
              probs: pd.DataFrame, full_years: float,
              oof_years: float) -> dict:
    """``signals`` are the Combo-A detector's scanned signals over the
    full window; ``probs`` the out-of-fold ensemble frame.  Sharpe for
    the full-window book uses ``full_years``; the OOF-restricted books
    use ``oof_years`` (their own span) — returns/DD are unaffected."""
    outcomes = []
    for sig in signals:
        o = simulate_signal_v2(df, sig)
        if o is not None:
            outcomes.append(o)

    full_years, oof_years = _years(full_years), _years(oof_years)
    prob_map = _prob_map(probs)
    full_book = book_metrics(build_book(outcomes, 60.0), full_years)

    oof = [o for o in outcomes
           if isinstance(o.signal.index, (int, np.integer))
           and not isinstance(o.signal.index, (bool, np.bool_))
           and int(o.signal.index) in prob_map]
    plain_oof_book = book_metrics(build_book(oof, 60.0), oof_years)
    plain_oof_shadow = slice_stats(oof)

    gated = {}
    for th in GATE_THRESHOLDS:
        kept, dropped = [], []
        for o in oof:
            d = o.signal.direction
            if isinstance(d, (bool, np.bool_)) \
                    or not isinstance(d, (int, np.integer)) \
                    or int(d) not in (1, -1):
                dropped.append(o)
                continue
            pv = prob_map[int(o.signal.index)][0 if d == 1 else 1]
            (kept if pv is not None and pv >= th
             else dropped).append(o)
        gated[th] = {
            "kept": len(kept),
            "dropped": len(dropped),
            "book": book_metrics(build_book(kept, 60.0), oof_years),
            "shadow": slice_stats(kept),
            "dropped_shadow": slice_stats(dropped),
        }
    return {"full_book": full_book, "oof_signals": len(oof),
            "plain_oof_book": plain_oof_book,
            "plain_oof_shadow": plain_oof_shadow,
            "gated": gated}


def standalone_alerts(df: pd.DataFrame, probs: pd.DataFrame,
                      atr: np.ndarray, threshold: float,
                      cooldown: int = ALERT_COOLDOWN,
                      fav_mult: float = FAV_MULT,
                      adv_mult: float = ADV_MULT) -> list[GoldenSignal]:
    """Fabricated signals from ensemble probabilities alone.  The
    barrier geometry defaults to the Phase-6 label geometry (stop
    ``adv_mult`` x ATR, target ``fav_mult`` x ATR); other horizons
    pass their own registered spec (see labels.HORIZON_SPECS)."""
    th = _prob(threshold)
    cd = _count(cooldown)
    fav, adv = _fin(fav_mult), _fin(adv_mult)
    # Threshold 0 admits a 0/0 tie as an UP alert — a direction
    # fabricated from no lean at all. A threshold must bite.
    if th is None or th <= 0 or cd is None or fav is None \
            or adv is None or fav <= 0 or adv <= 0 or df is None \
            or not hasattr(df, "columns") \
            or df.columns.duplicated().any() \
            or "close" not in df.columns \
            or df["close"].dtype.kind not in "fiu" \
            or probs is None:
        return []
    cooldown, fav_mult, adv_mult = cd, fav, adv
    # Duplicate/unsorted stamps: the alert's timestamp would
    # claim a bar the geometry never read.
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans or df.index.duplicated().any()
            or not df.index.is_monotonic_increasing):
        return []
    close = df["close"].to_numpy(dtype=float)
    # When full OHLC is carried, the signal bar must be sound:
    # an inverted high/low bar minted alerts off its close.
    if {"open", "high", "low"} <= set(df.columns):
        _arrays, sound = frame_arrays(df)
        if _arrays is None:
            return []
    else:
        sound = np.ones(len(df), dtype=bool)
    atr_arr = _numeric_array(atr) if atr is not None \
        else np.array([])
    if atr_arr.shape != (len(df),):
        return []
    prob_map = _prob_map(probs)
    out: list[GoldenSignal] = []
    last = -10**9
    for t in sorted(prob_map):
        if not 0 <= t < len(df):
            continue
        if t - last < cooldown:
            continue
        pu, pdn = prob_map[t]
        # A tie has no dominant side; picking UP by >= invented
        # the direction the probabilities never stated.
        if pu is None or pdn is None or pu == pdn \
                or max(pu, pdn) < th:
            continue
        d = 1 if pu > pdn else -1
        a = atr_arr[t]
        if not sound[t] or not np.isfinite(a) or a <= 0 \
                or not np.isfinite(close[t]) or close[t] <= 0:
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            invalidation = close[t] - d * adv_mult * a
            target = close[t] + d * fav_mult * a
        if not (np.isfinite(invalidation) and np.isfinite(target)
                and invalidation > 0 and target > 0):
            continue  # overflow / barrier through zero: no trade
        out.append(GoldenSignal(
            index=int(t), timestamp=df.index[t], direction=d,
            score=float(100.0 * max(pu, pdn)), kind="forecast",
            factors=[f"ensemble P(big move {'up' if d == 1 else 'down'}) "
                     f"= {max(pu, pdn):.2f}"],
            entry_ref=float(close[t]),
            invalidation=float(invalidation),
            targets=[float(target)],
            atr=float(a)))
        last = t
    return out


def standalone_test(df: pd.DataFrame, probs: pd.DataFrame,
                    atr: np.ndarray, years: float,
                    thresholds: tuple[float, ...] = GATE_THRESHOLDS,
                    cooldown: int = ALERT_COOLDOWN,
                    fav_mult: float = FAV_MULT,
                    adv_mult: float = ADV_MULT,
                    exits: ExitConfig | None = None
                    ) -> dict:
    """Trade the standalone alerts through the v2 exit machinery.
    ``exits`` defaults to the harness default (72-bar time stop —
    the Phase-6 behaviour); a horizon test passes
    ``ExitConfig(horizon=<that horizon>)`` so the trade's clock
    matches the forecast's clock."""
    years = _years(years)
    res = {}
    for th in thresholds or ():
        if _prob(th) is None or _prob(th) <= 0:
            continue
        sigs = standalone_alerts(df, probs, atr, th, cooldown=cooldown,
                                 fav_mult=fav_mult, adv_mult=adv_mult)
        outcomes = []
        for sig in sigs:
            o = simulate_signal_v2(df, sig, exits)
            if o is not None:
                outcomes.append(o)
        res[th] = {
            "alerts": len(sigs),
            "simulated": len(outcomes),
            "shadow": slice_stats(outcomes),
            "book": book_metrics(build_book(outcomes, 0.0), years),
        }
    return res


def permutation_control(df: pd.DataFrame, probs: pd.DataFrame,
                        atr: np.ndarray, years: float,
                        threshold: float = 0.5,
                        seeds: tuple[int, ...] = (1, 2, 3),
                        cooldown: int = ALERT_COOLDOWN,
                        fav_mult: float = FAV_MULT,
                        adv_mult: float = ADV_MULT,
                        exits: ExitConfig | None = None) -> dict:
    """The null hypothesis for the standalone test, tested directly:
    permute the (P_up, P_dn) PAIRS across out-of-fold bars — the
    score distribution and the pair's joint structure survive, the
    TIMING information is destroyed — and re-run the standalone book.
    If shuffled alerts make what the real alerts make, the barrier
    geometry (2:1 at a ~35% base rate) plus the v2 exits are doing
    the work, not forecast skill."""
    if _prob(threshold) is None or _prob(threshold) <= 0 \
            or probs is None or not hasattr(probs, "columns") \
            or probs.columns.duplicated().any() \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return {"threshold": threshold, "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    books, shadows = [], []
    seen_seeds: set[int] = set()
    for seed in seeds or ():
        if isinstance(seed, (bool, np.bool_)) or not isinstance(
                seed, (int, np.integer)) or seed < 0 \
                or int(seed) in seen_seeds:
            continue
        # One permutation counted thrice is one control, not
        # three independent nulls.
        seen_seeds.add(int(seed))
        rng = np.random.default_rng(seed)
        shuffled = probs.copy()
        perm = rng.permutation(len(shuffled))
        for col in ("ens_up", "ens_dn"):
            shuffled[col] = shuffled[col].to_numpy()[perm]
        st = standalone_test(df, shuffled, atr, years,
                             thresholds=(threshold,), cooldown=cooldown,
                             fav_mult=fav_mult, adv_mult=adv_mult,
                             exits=exits)[threshold]
        books.append(st["book"])
        shadows.append(st["shadow"])
    if not books:
        return {"threshold": threshold, "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    return {
        "threshold": threshold,
        "seeds": len(books),
        "book_return_mean": float(np.mean([b["return_pct"] for b in books])),
        "book_return_min": float(np.min([b["return_pct"] for b in books])),
        "book_return_max": float(np.max([b["return_pct"] for b in books])),
        "book_pf_mean": float(np.mean([b["pf"] for b in books])),
        "shadow_avg_r_mean": float(np.mean([s["avg_r"] for s in shadows])),
    }
