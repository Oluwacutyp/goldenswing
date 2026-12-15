"""Phase-3 ablation: Phase-2 baseline vs +feature families.

Method: the reader and the FeatureEngine run ONCE.  Each config then
re-scans the same states with the Phase-2 detector settings
(``require_sweep_confirmation=True``, ``daily_veto=True``, v2 swing
exits, same costs/horizon) plus ONE feature family switched on as
score backing (and finally ALL families).  A family is judged on:

- the traded book @ >=60 (return / PF vs baseline), and
- the shadow book (every signal standalone): avg-R delta vs baseline
  — dilution shows up here first, because a family that inflates weak
  signals' scores poisons the shadow grade even when the sequential
  book happens to dodge them.

Verdicts are mechanical: ADDS / DILUTES / NEUTRAL by the thresholds in
``verdict_for`` — and FEATURES.md reports the numbers either way.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..features import FAMILIES, FeatureEngine
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.reader import MarketReader
from .data import DEFAULT_CACHE, REPO_ROOT, load_gold_h1, load_peers
from .harness import (
    _check_run_frame,
    _fin,
    _int_ok,
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)

P2_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)

#: A verdict/winner needs a measured book on BOTH sides — the same
#: floor walkforward fits on.  Below it the delta is noise dressed
#: as ADDS/DILUTES (an empty baseline vs one lucky trade read ADDS).
MIN_VERDICT_TRADES = 15


def window_key(df) -> tuple:
    """Identity of the data a config ran on: (start, end, bars).
    Verdicts compare only results carrying the same key."""
    return (str(df.index[0]), str(df.index[-1]), len(df))


def check_families(families, *, allow_none: bool = True):
    """Validate a feature-family set: None (features off) or a
    non-empty set/tuple of known family names.  A bare string used
    to iterate into one-letter 'families' and an unknown name
    silently scored as baseline — both are named refusals now.
    Returns the frozenset (or None)."""
    if families is None:
        if allow_none:
            return None
        raise ValueError("feature families must be named")
    if isinstance(families, str) or not isinstance(
            families, (set, frozenset, tuple, list)):
        raise ValueError(f"feature families must be a set of names, "  # noqa: TRY004 - named refusal
                         f"got {type(families).__name__}")
    fams = list(families)
    if not fams or len(set(fams)) != len(fams) or any(
            not isinstance(f, str) or f not in FAMILIES for f in fams):
        raise ValueError(f"unknown/duplicate feature families: {fams!r}")
    return frozenset(fams)


def check_peers(peers) -> None:
    if peers is not None and not isinstance(peers, dict):
        raise ValueError("peers must be a dict of frames or None")


def check_states(df, states) -> None:
    """States must align 1:1 with the frame they were read from —
    signals from another window simulated on this frame's bars is
    a comparison of different data."""
    try:
        n = len(states)
    except TypeError:
        raise ValueError("states must align 1:1 with df bars") from None
    if states is None or n != len(df):
        raise ValueError("states must align 1:1 with df bars")


def count_measured(book, key: str) -> bool:
    """True when a count field, WHEN PRESENT, is an exact int at
    or above the verdict floor.  Absent counts are legacy results
    (pre-window callers) and pass; present-but-tiny/forged counts
    (bool/string/float/negative) are unmeasured."""
    if not isinstance(book, dict):
        return False
    if key not in book:
        return True
    n = _int_ok(book.get(key))
    return n is not None and n >= MIN_VERDICT_TRADES


@dataclass
class ConfigResult:
    name: str
    n_signals: int
    book60: dict
    book50: dict
    shadow: dict          # slice_stats over ALL simulated outcomes
    shadow60: dict        # slice_stats over outcomes with score >= 60:
                          # the per-signal quality of what a family
                          # PROMOTES into the traded region (no lock)
    window: tuple | None = None   # window_key(df) the config ran on


def _run_config(df: pd.DataFrame, states, years: float,
                families: frozenset | None, name: str) -> ConfigResult:
    _check_run_frame(df, 60.0)
    check_states(df, states)
    families = check_families(families)
    yrs = _fin(years)
    if yrs is None or yrs <= 0:
        raise ValueError("ablation years must be a positive number")
    detector = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=60.0,
        feature_families=families, **P2_FLAGS))
    signals = detector.scan(states)
    outcomes = []
    for sig in signals:
        o = simulate_signal_v2(df, sig)
        if o is not None:
            outcomes.append(o)
    return ConfigResult(
        name=name, n_signals=len(outcomes),
        book60=book_metrics(build_book(outcomes, 60.0), years),
        book50=book_metrics(build_book(outcomes, 50.0), years),
        shadow=slice_stats(outcomes),
        shadow60=slice_stats([o for o in outcomes
                              if _fin(o.signal.score) is not None
                              and o.signal.score >= 60.0]),
        window=window_key(df),
    )


@dataclass
class AblationResult:
    bars: int
    start: str
    end: str
    years: float
    peers_available: dict = field(default_factory=dict)
    base: ConfigResult | None = None
    families: dict = field(default_factory=dict)   # name -> ConfigResult
    all_features: ConfigResult | None = None


def run_ablation(df: pd.DataFrame, peers: dict | None = None,
                 families: tuple = FAMILIES) -> AblationResult:
    years = _check_run_frame(df, 60.0)
    check_peers(peers)
    check_families(families, allow_none=False)
    families = tuple(families)

    plain_states = MarketReader().read(df)
    base = _run_config(df, plain_states, years, None, "Phase 2 baseline")

    featured_states = MarketReader().read(df)
    FeatureEngine().attach(df, featured_states, peers)
    fam_results = {}
    for fam in families:
        fam_results[fam] = _run_config(
            df, featured_states, years, frozenset([fam]), fam)
    all_res = _run_config(df, featured_states, years,
                          frozenset(families), "ALL families")

    peers_avail = {}
    for name, pdf in (peers or {}).items():
        peers_avail[name] = bool(pdf is not None and len(pdf) > 100)
    return AblationResult(
        bars=len(df), start=str(df.index[0]), end=str(df.index[-1]),
        years=years, peers_available=peers_avail, base=base,
        families=fam_results, all_features=all_res)


def verdict_for(base: ConfigResult, res: ConfigResult) -> str:
    """Mechanical verdict from the two deltas (book return in pp,
    shadow-@>=60 avg-R).  FEATURES.md prints the numbers beside it.

    UNMEASURED — never NEUTRAL/ADDS/DILUTES — when either side is
    non-finite, carries an impossible return (<-100%: equity is
    floored), carries present-but-tiny/forged trade counts, or ran
    on a different window than the other side."""
    books = [getattr(res, "book60", None), getattr(base, "book60", None),
             getattr(res, "shadow60", None),
             getattr(base, "shadow60", None)]
    if any(not isinstance(b, dict) for b in books):
        return "UNMEASURED"
    wa, wb = getattr(base, "window", None), getattr(res, "window", None)
    if wa is not None and wb is not None and wa != wb:
        return "UNMEASURED"  # different windows/data: no comparison
    if not (count_measured(books[0], "trades")
            and count_measured(books[1], "trades")
            and count_measured(books[2], "n")
            and count_measured(books[3], "n")):
        return "UNMEASURED"
    vals = [_fin(books[0].get("return_pct")),
            _fin(books[1].get("return_pct")),
            _fin(books[2].get("avg_r")),
            _fin(books[3].get("avg_r"))]
    if any(v is None for v in vals) or vals[0] < -100.0 \
            or vals[1] < -100.0:
        return "UNMEASURED"  # never NEUTRAL/ADDS on non-finite deltas
    d_ret = vals[0] - vals[1]
    d_shadow = vals[2] - vals[3]
    if d_ret > 1.0 and d_shadow >= -0.005:
        return "ADDS"
    if d_ret < -1.0 or d_shadow < -0.010:
        return "DILUTES"
    return "NEUTRAL"


def _fmt(v, spec: str) -> str:
    f = _fin(v)
    if f is not None:
        return format(f, spec)
    return "inf" if v == float("inf") else "—"


def _row(label: str, base: ConfigResult, res: ConfigResult) -> str:
    b, r = res.book60, res.book50
    delta = None
    if _fin(res.shadow60.get("avg_r")) is not None \
            and _fin(base.shadow60.get("avg_r")) is not None:
        delta = res.shadow60["avg_r"] - base.shadow60["avg_r"]
    return (
        f"| {label} | {res.n_signals} | {res.shadow60['n']} | "
        f"{b['trades']} | {_fmt(b['pf'], '.2f')} | "
        f"{_fmt(b['return_pct'], '+.2f')}% | "
        f"{_fmt(b['max_dd_pct'], '.2f')}% | "
        f"{_fmt(b['avg_r'], '+.3f')} | "
        f"{_fmt(res.shadow60['avg_r'], '+.3f')} | "
        f"{_fmt(delta, '+.3f')} | "
        f"{_fmt(r['return_pct'], '+.2f')}% | "
        f"{verdict_for(base, res)} |")


def build_features_report(r: AblationResult) -> str:
    base = getattr(r, "base", None)
    if base is None or getattr(r, "all_features", None) is None:
        raise ValueError("ablation report needs base + all-features "
                         "results")
    lines = [
        "# GoldenSwing — Feature Layer (Phase 3)",
        "",
        f"**Data:** GC=F hourly, {r.bars:,} bars, {r.start} → {r.end} "
        f"({_fmt(r.years, '.2f')} years). Same Phase-2 "
        "entries/exits/costs; the "
        "ONLY change per row is which feature families add score "
        "backing in the detector.",
        "",
        "**RS peers:** " + ", ".join(
            f"{k} {'available' if v else 'UNAVAILABLE (degraded)'}"
            for k, v in sorted(r.peers_available.items()))
        + ". RS rows below are meaningful only for available peers.",
        "",
        f"## Baseline (Phase 2, features off) — book @ ≥60",
        "",
        f"{base.book60['trades']} trades · PF "
        f"{_fmt(base.book60['pf'], '.2f')} · "
        f"return {_fmt(base.book60['return_pct'], '+.2f')}% · maxDD "
        f"{_fmt(base.book60['max_dd_pct'], '.2f')}% · "
        f"shadow-@≥60 avg R "
        f"{_fmt(base.shadow60['avg_r'], '+.3f')} over "
        f"{base.shadow60['n']} "
        "promoted signals.",
        "This MUST reproduce BACKTEST2.md (+18.17%, PF 1.16, 199 trades) "
        "— the feature layer is flag-gated off here.",
        "",
        "## Ablation — one family at a time, then all",
        "",
        "\"Promoted\" = signals the config scores at >= 60 (the traded "
        "region); \"Shadow @≥60\" grades those signals standalone, "
        "without the sequential book lock — it measures the QUALITY of "
        "what a family promotes, which is where dilution shows up.",
        "",
        "| Config | Signals | Promoted | Book trades | PF | Return | "
        "MaxDD | Book avg R | Shadow @≥60 avg R | Δ shadow R | "
        "Book@50 return | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        _row("Phase 2 baseline", base, base).replace(
            verdict_for(base, base), "—"),
    ]
    for fam in FAMILIES:
        if fam in r.families:
            lines.append(_row(fam, base, r.families[fam]))
    lines.append(_row("ALL families", base, r.all_features))
    lines += [
        "",
        "Verdict rule: ADDS = book return up > 1pp without poisoning "
        "the promoted-signal grade (Δ shadow @≥60 >= -0.005R); "
        "DILUTES = book down > 1pp OR shadow @≥60 avg R down > 0.010R; "
        "else NEUTRAL.  A DILUTES family is flagged here, not silently "
        "kept: it should stay OFF in the detector config until "
        "re-designed.",
        "",
        "## Caveats",
        "",
        "- One instrument, one timeframe, one window (same in-sample "
        "window the Phase-2 design decisions were made on).  Ablation "
        "deltas are diagnostics, not out-of-sample proof.",
        "- Score deltas per family are hand-set priors (see "
        "goldenswing/golden/detector.py `_feat_*`), not fitted — a "
        "family can fail because its WEIGHT is wrong, not because the "
        "feature carries no information.  The shadow grade helps tell "
        "those apart only partly.",
        "- Feature families are correlated with the core families "
        "(e.g. MTF re-uses trend information); solo deltas do not sum "
        "to the ALL delta.",
        "",
    ]
    return "\n".join(lines)


def main3(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="GoldenSwing Phase-3 ablation")
    ap.add_argument("--refresh-data", action="store_true")
    ap.add_argument("--cache", type=str, default=str(DEFAULT_CACHE))
    args = ap.parse_args(argv)

    df = load_gold_h1(Path(args.cache), refresh=args.refresh_data)
    peers = load_peers(refresh=args.refresh_data)
    result = run_ablation(df, peers)
    report = build_features_report(result)
    out = REPO_ROOT / "FEATURES.md"
    out.write_text(report, encoding="utf-8")
    print(report)
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main3()
