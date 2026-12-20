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
from ._guard import fin as _fin
from ._guard import frame_arrays
from .labels import ADV_MULT, FAV_MULT

GATE_THRESHOLDS = (0.5, 0.6)
ALERT_COOLDOWN = 24      # bars between standalone alerts


def _exact_num(value) -> float | None:
    if type(value) not in (int, float) and not (
            isinstance(value, (np.integer, np.floating))
            and type(value).__module__ == "numpy"):
        return None
    return _fin(value)


def _prob(value) -> float | None:
    """Probability or absent — np.bool_ is not a bool to
    isinstance, so the scalar guard alone waved True through
    as probability 1; a lying float subclass claims a
    probability it does not store (intel6c)."""
    v = _exact_num(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def _years(value) -> float:
    v = _exact_num(value)
    return v if v is not None and v > 0 else 0.0


def _respelled_dupes(columns) -> bool:
    seen = set()
    for col in columns:
        if type(col) is not str:
            return True
        key = "".join(c for c in col if c.isalnum()).casefold()
        if key in seen:
            return True
        seen.add(key)
    return False


def _prob_map(probs) -> dict[int, tuple]:
    """{bar index: (ens_up, ens_dn)} from clean rows only:
    exact int index, numeric-dtype columns, no duplicates
    (a duplicated index made .loc return a frame and crash,
    or silently pick one of two claims)."""
    out: dict[int, tuple] = {}
    if type(probs) is not pd.DataFrame \
            or probs.columns.duplicated().any() \
            or _respelled_dupes(probs.columns) \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return out
    if any(probs[c].dtype.kind not in "fiu"
           for c in ("ens_up", "ens_dn")):
        return out
    dup = set(probs.index[probs.index.duplicated()])
    for t, pu, pdn in zip(probs.index, probs["ens_up"],
                          probs["ens_dn"]):
        if not (type(t) is int or (isinstance(t, np.integer)
                and type(t).__module__ == "numpy")) or t in dup:
            continue
        pu_v, pdn_v = _prob(pu), _prob(pdn)
        if pu_v is not None and pdn_v is not None \
                and pu_v + pdn_v > 1.0 + 1e-9:
            # Mutually exclusive races both near-certain is
            # impossible joint evidence (round9).
            pu_v = pdn_v = None
        out[int(t)] = (pu_v, pdn_v)
    return out


def gate_test(df: pd.DataFrame, signals: list[GoldenSignal],
              probs: pd.DataFrame, full_years: float,
              oof_years: float) -> dict:
    """``signals`` are the Combo-A detector's scanned signals over the
    full window; ``probs`` the out-of-fold ensemble frame.  Sharpe for
    the full-window book uses ``full_years``; the OOF-restricted books
    use ``oof_years`` (their own span) — returns/DD are unaffected."""
    outcomes = []
    # Snapshot the signal container once; a generator/set
    # must not truncate the book mid-test (round10).
    if isinstance(signals, (str, bytes, dict)) \
            or signals is None:
        signals = []
    else:
        try:
            signals = list(signals)
        except TypeError:
            signals = []
    for sig in signals:
        o = simulate_signal_v2(df, sig)
        if o is not None:
            outcomes.append(o)

    full_years, oof_years = _years(full_years), _years(oof_years)
    prob_map = _prob_map(probs)
    full_book = book_metrics(build_book(outcomes, 60.0), full_years)

    oof = [o for o in outcomes
           if type(o.signal.index) is int
           and o.signal.index in prob_map]
    plain_oof_book = book_metrics(build_book(oof, 60.0), oof_years)
    plain_oof_shadow = slice_stats(oof)

    gated = {}
    for th in GATE_THRESHOLDS:
        kept, dropped = [], []
        for o in oof:
            d = o.signal.direction
            if type(d) is not int or d not in (1, -1):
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
    cd = cooldown if type(cooldown) is int \
        and 0 <= cooldown <= 10 ** 9 else None
    fav, adv = _exact_num(fav_mult), _exact_num(adv_mult)
    # Threshold 0 admits a 0/0 tie as an UP alert — a direction
    # fabricated from no lean at all. A threshold must bite.
    if th is None or th <= 0 or cd is None or fav is None \
            or adv is None or fav <= 0 or adv <= 0 \
            or type(df) is not pd.DataFrame \
            or df.columns.duplicated().any() \
            or "close" not in df.columns \
            or df["close"].dtype.kind not in "fiu" \
            or probs is None:
        return []
    cooldown, fav_mult, adv_mult = cd, fav, adv
    if _respelled_dupes(df.columns):
        return []
    # Duplicate/unsorted stamps: the alert's timestamp would
    # claim a bar the geometry never read. Future bars have
    # not happened: no alert mints off them (intel7c).
    if isinstance(df.index, pd.DatetimeIndex) and (
            df.index.hasnans or df.index.duplicated().any()
            or not df.index.is_monotonic_increasing):
        return []
    if isinstance(df.index, pd.DatetimeIndex) and len(df):
        last = df.index[-1]
        if last.tzinfo is None:
            last = last.tz_localize("UTC")
        if last > pd.Timestamp.now(tz="UTC") \
                + pd.Timedelta(days=1):
            return []
    if isinstance(df.index, pd.DatetimeIndex) \
            and len(df) > 2:
        # Dense tape (round8): cooldown/geometry are H1-bar
        # counts, so a minute tape mints an alert every
        # 24 minutes on a 24-bar cooldown meant as a day.
        # Median spacing under half an hour is not the H1
        # tape standalone alerts are defined on.
        gaps = np.diff(df.index.asi8) / 1e9
        if not 1800.0 <= float(np.median(gaps)) <= 5400.0:
            # Daily tape: a 24-bar cooldown is 24 days and the
            # geometry clock is not H1 either (round9).
            return []
    close = df["close"].to_numpy(dtype=float)
    _med = float(np.nanmedian(close)) if len(close) \
        else float("nan")
    if not np.isfinite(_med) or _med < 100.0:
        return []  # foreign-scale tape as gold (round9)
    # When full OHLC is carried, the signal bar must be sound:
    # an inverted high/low bar minted alerts off its close.
    if {"open", "high", "low"} <= set(df.columns):
        _arrays, sound = frame_arrays(df)
        if _arrays is None:
            return []
    else:
        sound = np.ones(len(df), dtype=bool)
    # Lying-float elements claim an ATR they do not store:
    # object arrays are read element-exact (intel6c).
    if atr is None:
        atr_arr = np.array([])
    elif isinstance(atr, np.ndarray) and atr.dtype.kind in "fiu":
        atr_arr = atr.astype(float)
    else:
        try:
            raw_atr = np.asarray(atr, dtype=object)
        except (TypeError, ValueError):
            raw_atr = np.array([], dtype=object)
        atr_arr = np.array(
            [_exact_num(v) if _exact_num(v) is not None
             else np.nan for v in raw_atr.ravel()],
            dtype=float).reshape(raw_atr.shape) \
            if raw_atr.ndim else np.array([])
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
                or not np.isfinite(close[t]) or close[t] <= 0 \
                or close[t] < 100.0 \
                or not 0.5 <= close[t] / _med <= 2.0:
            # Spliced foreign-scale bar on a gold tape minted
            # an alert at EURUSD levels (round10).
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            invalidation = close[t] - d * adv_mult * a
            target = close[t] + d * fav_mult * a
        if not (np.isfinite(invalidation) and np.isfinite(target)
                and invalidation > 0 and target > 0
                and a <= 0.25 * close[t]
                and abs(target - close[t]) >= 0.05
                and abs(invalidation - close[t]) >= 0.05):
            # Epsilon ATR: barriers rounding onto the close;
            # huge ATR: a race wider than the instrument.
            continue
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
    seen_th: set[float] = set()
    for th in thresholds or ():
        if _prob(th) is not None:
            if float(th) in seen_th:
                continue
            seen_th.add(float(th))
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
            or type(probs) is not pd.DataFrame \
            or probs.columns.duplicated().any() \
            or _respelled_dupes(probs.columns) \
            or not {"ens_up", "ens_dn"} <= set(probs.columns):
        return {"threshold": _prob(threshold), "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    books, shadows = [], []
    seen_seeds: set[int] = set()
    for seed in seeds or ():
        if type(seed) is not int or seed < 0 \
                or seed in seen_seeds:
            continue
        # One permutation counted thrice is one control, not
        # three independent nulls.
        seen_seeds.add(seed)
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
        return {"threshold": _prob(threshold), "seeds": 0,
                "book_return_mean": float("nan"),
                "book_return_min": float("nan"),
                "book_return_max": float("nan"),
                "book_pf_mean": float("nan"),
                "shadow_avg_r_mean": float("nan")}
    return {
        "threshold": _prob(threshold),
        "seeds": len(books),
        "book_return_mean": float(np.mean([b["return_pct"] for b in books])),
        "book_return_min": float(np.min([b["return_pct"] for b in books])),
        "book_return_max": float(np.max([b["return_pct"] for b in books])),
        "book_pf_mean": float(np.mean([b["pf"] for b in books])),
        "shadow_avg_r_mean": float(np.mean([s["avg_r"] for s in shadows])),
    }
