"""Phase 3.5 validation: the winning-combo test + out-of-sample runs.

Phase 3 ablated feature families ONE at a time on the in-sample gold
window and found three ADDS families (relstr, volume, phases) and one
borderline (bollinger: return slightly down, MaxDD down).  The exact
combo was never run together.  This module runs:

1. IN-SAMPLE (GC=F H1, Oct 2024 -> Oct 2026 — the development window):
   baseline (features off, MUST reproduce BACKTEST2/FEATURES numbers)
   vs combo A {relstr, volume, phases} vs combo B {A + bollinger}.
   Winner rule, fixed before the run: higher book-@>=60 return wins;
   if within 1.0pp, the lower MaxDD wins.  The winner becomes the
   documented recommended config and goes out-of-sample.

2. OUT-OF-SAMPLE (same code, same DetectorConfig, same costs/exits —
   NO parameter changes):
   - Silver SI=F H1 over the main window (a different instrument the
     detector was never developed on; the relstr 'silver' peer leg is
     then the instrument itself — ratio 1.0, trend flat by
     construction, so the dollar leg carries RS there).
   - BTC-USD H1 over the main window (different asset class, 24/7).
   Both run baseline + BOTH combos, so a cherry-picked winner cannot
   hide behind the runner-up.

3. The earlier gold window (Oct 2022 -> Oct 2024) requested for this
   phase CANNOT be run: Yahoo refuses 1h bars older than 730 days
   (API error, verified), and Dukascopy/Stooq are unreachable from
   this environment (connection resets).  VALIDATION.md documents the
   evidence instead of substituting an in-sample split dressed up as
   out-of-sample.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..features import FeatureEngine
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..reader.reader import MarketReader
from .ablation import (
    P2_FLAGS,
    book_consistent,
    check_families,
    check_peers,
    check_peers_available,
    check_states,
    count_measured,
    peers_available,
    peers_line,
    result_counts_ok,
    window_key,
    window_ok,
)
from .data import (
    REPO_ROOT,
    _read_cache_csv,
    fetch_series_h1,
    load_gold_h1,
    load_peer_h1,
    load_peers,
)
from .harness import (
    BANDS,
    _check_run_frame,
    _fin,
    _frame_arrays,
    _int_ok,
    book_metrics,
    build_book,
    simulate_signal_v2,
    slice_stats,
)

COMBO_A = frozenset({"relstr", "volume", "phases"})
COMBO_B = frozenset({"relstr", "volume", "phases", "bollinger"})
CONFIGS = [("baseline (features off)", None),
           ("combo A {relstr, volume, phases}", COMBO_A),
           ("combo B {A + bollinger}", COMBO_B)]


@dataclass
class ValResult:
    name: str
    n_signals: int
    book60: dict
    book50: dict
    shadow60: dict
    bands: list = field(default_factory=list)
    window: tuple | None = None   # window_key(df) the config ran on


@dataclass
class SuiteResult:
    label: str
    instrument: str
    bars: int
    start: str
    end: str
    years: float
    peers_note: str
    results: dict = field(default_factory=dict)   # config name -> ValResult
    peers_available: dict = field(default_factory=dict)


def run_config(df: pd.DataFrame, states, families, name: str) -> ValResult:
    """Mirror ablation._run_config exactly, plus score-band grading.

    Degenerate frames (empty/one-bar/unsorted/duplicated/NaT/non-
    datetime), states from another window, and unknown family sets
    are named refusals — they used to crash with IndexError or run
    on a negative span and report it as a measurement."""
    # _check_run_frame returns (years, primary, thresholds);
    # years is the span float alone — the whole tuple in
    # SuiteResult/AblationResult.years failed the suite's own
    # window check and poisoned book_metrics (battery45 C).
    years, _primary, _thresholds = _check_run_frame(df, 60.0)
    families = check_families(families)
    if type(name) is not str or not name.strip() or any(
            c in name for c in "|\n\r") or any(
            ord(c) < 32 for c in name):
        raise ValueError("config name would forge report rows")
    if isinstance(states, (list, tuple)):
        states = list(states)   # one plain pass: no flipping list
    check_states(df, states, families=families)
    detector = GoldenSwingDetector(DetectorConfig(
        emit_floor=35.0, golden_threshold=60.0,
        feature_families=families, **P2_FLAGS))
    signals = detector.scan(states)
    outcomes = []
    for sig in signals:
        o = simulate_signal_v2(df, sig)
        if o is not None:
            outcomes.append(o)
    bands = []
    for lo_b, hi_b in BANDS:
        st = slice_stats([o for o in outcomes
                          if _fin(o.signal.score) is not None
                          and lo_b <= o.signal.score < hi_b])
        bands.append({"lo": lo_b, "hi": hi_b, **st})
    return ValResult(
        name=name, n_signals=len(outcomes),
        book60=book_metrics(build_book(outcomes, 60.0), years),
        book50=book_metrics(build_book(outcomes, 50.0), years),
        shadow60=slice_stats([o for o in outcomes
                              if _fin(o.signal.score) is not None
                              and o.signal.score >= 60.0]),
        bands=bands, window=window_key(df))


def run_suite(df: pd.DataFrame, peers: dict | None, label: str,
              instrument: str, peers_note: str) -> SuiteResult:
    # _check_run_frame returns (years, primary, thresholds);
    # years is the span float alone — the whole tuple in
    # SuiteResult/AblationResult.years failed the suite's own
    # window check and poisoned book_metrics (battery45 C).
    years, _primary, _thresholds = _check_run_frame(df, 60.0)
    if len(df) < 60:
        raise ValueError("suite frame too short to measure")
    if not all(isinstance(x, str)
               for x in (label, instrument, peers_note)):
        raise ValueError("suite label/instrument/peers_note are text")
    check_peers(peers)
    plain_states = MarketReader().read(df)
    featured_states = MarketReader().read(df)
    FeatureEngine().attach(df, featured_states, peers)
    results = {}
    for name, fams in CONFIGS:
        states = plain_states if fams is None else featured_states
        results[name] = run_config(df, states, fams, name)
    return SuiteResult(
        label=label, instrument=instrument, bars=len(df),
        start=str(df.index[0]), end=str(df.index[-1]), years=years,
        peers_note=peers_note, results=results,
        peers_available=peers_available(peers))


def _measured(r: ValResult):
    """(return_pct, max_dd_pct) when ``r`` is a measured book, else
    None: absent window/counts, n_signals below its own trades,
    non-finite numbers, an impossible return (<-100%) or
    drawdown (outside [0, 100]), pf/win/avg that cannot coexist,
    or tiny/forged trade counts are unmeasured and cannot win."""
    try:
        book = getattr(r, "book60", None)
        if isinstance(book, dict):
            book = dict(book)   # plain snapshot, no flipping get()
        if not isinstance(book, dict) \
                or not count_measured(book, "trades") \
                or not window_ok(getattr(r, "window", None)) \
                or not result_counts_ok(r) \
                or not book_consistent(book):
            return None
        ret, dd = _fin(book.get("return_pct")), \
            _fin(book.get("max_dd_pct"))
        if ret is None or dd is None or ret < -100.0 \
                or not 0.0 <= dd <= 100.0:
            return None
        return ret, dd
    except Exception:  # noqa: BLE001 - forged shape: unmeasured
        return None


def pick_winner(a: ValResult, b: ValResult) -> ValResult:
    """Pre-declared rule: higher book-@60 return; within 1.0pp, lower
    MaxDD wins.  A config whose numbers are absent/non-finite/
    inconsistent is unmeasured and cannot win; both unmeasured
    keeps ``a`` — no winner is invented.  A 1-trade book cannot
    beat a measured one, and configs from different (or absent)
    windows are never compared (keeps ``a``)."""
    wa, wb = getattr(a, "window", None), getattr(b, "window", None)
    if not window_ok(wa) or not window_ok(wb) or wa != wb:
        return a
    ma, mb = _measured(a), _measured(b)
    if ma is None:
        return b if mb is not None else a
    if mb is None:
        return a
    (ra, da), (rb, db) = ma, mb
    if abs(ra - rb) > 1.0:
        return a if ra > rb else b
    return a if da <= db else b


def _usable_h1(df) -> bool:
    """A frame a suite can honestly run on: >1000 sound OHLC bars
    at hourly spacing on a sorted, deduplicated, NaT-free,
    tz-aware DatetimeIndex.  Daily/1-minute/30-day spacing, inf
    or geometrically impossible bars, and missing OHLC all read
    unusable — they used to pass on bar count alone."""
    if not (isinstance(df, pd.DataFrame) and len(df) > 1000
            and isinstance(df.index, pd.DatetimeIndex)
            and df.index.tz is not None
            and not df.index.isna().any()
            and df.index.is_monotonic_increasing
            and not df.index.has_duplicates):
        return False
    if df.index.max() > pd.Timestamp.now(tz="UTC"):
        return False  # future bars are not history
    if (df.index.minute != 0).any() or (df.index.second != 0).any():
        return False  # shifted clock, not H1 opens
    diffs = df.index.to_series().diff().dropna()
    if not len(diffs):
        return False
    median_min = diffs.median().total_seconds() / 60.0
    min_min = diffs.min().total_seconds() / 60.0
    # Regular 54/55/66-minute bars are not H1 however complete:
    # an honest H1 tape's median step is one hour (2% band).
    if not (58.8 <= median_min <= 61.2 and min_min >= 58.8):
        return False
    arrs = _frame_arrays(df)
    return arrs is not None and bool(arrs[4].all())


def load_btc_h1(refresh: bool = False) -> pd.DataFrame:
    if type(refresh) is not bool:
        raise ValueError(
            f"refresh must be bool, got {refresh!r}")
    cache_path = REPO_ROOT / "data" / "BTCUSD_H1_2y.csv"
    if cache_path.is_file() and not cache_path.is_symlink() \
            and not refresh:
        try:
            df = _read_cache_csv(cache_path)
            df.index = pd.to_datetime(df.index, utc=True,
                                      errors="coerce")
            if _usable_h1(df):
                return df
        except Exception:
            pass
    df = fetch_series_h1("BTC-USD", cache_path)
    if not _usable_h1(df):
        raise RuntimeError("could not fetch BTC-USD hourly data")
    return df


# ------------------------------------------------------------------ report
def _fmt(v, spec: str) -> str:
    """Format a measured number; non-finite reads as an em dash,
    never 'nan'/'inf' dressed as a result (PF inf = no losses is
    the one honest infinity and keeps its name)."""
    f = _fin(v)
    if f is not None:
        return format(f, spec)
    return "inf" if v == float("inf") else "—"


_BOOK_KEYS = {"trades", "win_rate", "pf", "return_pct",
              "max_dd_pct", "sharpe", "avg_r", "avg_hold"}
_SLICE_KEYS = {"n", "win_rate", "avg_r", "pf"}
_BAND_KEYS = {"lo", "hi", "n", "win_rate", "avg_r", "pf"}


def _plain_text(value) -> bool:
    return type(value) is str and "|" not in value and all(
        ord(c) >= 32 for c in value)


def _check_suite(s: SuiteResult) -> dict:
    """A suite that can be printed/exported honestly: plain-text
    header (no forged sections/rows), bars/years/start/end that
    agree arithmetically, exactly the declared configs as
    distinct results on the suite's own window, complete books
    with no extra (secret-bearing) keys, and score bands that
    partition the declared BANDS.  Anything else is a named
    refusal in tables and JSON alike."""
    if not isinstance(s, SuiteResult) \
            or not isinstance(s.results, dict) \
            or _int_ok(s.bars) is None or s.bars < 60 \
            or not all(_plain_text(x) for x in
                       (s.label, s.instrument, s.start, s.end,
                        s.peers_note)) \
            or not s.label.strip() or not s.instrument.strip():
        raise ValueError("suite result is not a measured suite")
    peers_avail = check_peers_available(s.peers_available)
    if set(s.results) != {name for name, _ in CONFIGS}:
        raise ValueError(
            f"suite {s.label!r} results must carry exactly the "
            f"declared configs {[n for n, _ in CONFIGS]}, got "
            f"{sorted(s.results)}")
    try:
        start, end = pd.Timestamp(s.start), pd.Timestamp(s.end)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("suite window is not a clock") from exc
    if pd.isna(start) or pd.isna(end) or start >= end \
            or ":" not in s.start or ":" not in s.end \
            or (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("suite window is not a clock")
    span_years = (end - start).total_seconds() / (365.25 * 86400)
    if _fin(s.years) is None or s.years <= 0 or abs(
            s.years - span_years) > max(0.01, 0.01 * span_years):
        raise ValueError("suite years do not match its window")
    if s.bars - 1 > (end - start).total_seconds() / 60.0:
        raise ValueError("suite bars exceed its window span")
    results = [s.results[name] for name, _ in CONFIGS]
    if len({id(r) for r in results}) != len(results) or len(
            {id(getattr(r, "book60", None)) for r in results}) \
            != len(results):
        raise ValueError("suite rows are the same result/book "
                         "respelled as every config")
    for name, _ in CONFIGS:
        r = s.results[name]
        if not isinstance(r, ValResult) \
                or _int_ok(r.n_signals) is None \
                or not 0 <= r.n_signals <= s.bars \
                or not window_ok(r.window) \
                or r.window[0] != s.start or r.window[1] != s.end \
                or r.window[2] != s.bars \
                or not result_counts_ok(r):
            raise ValueError(f"suite config {name!r} is forged")
        for book, keys in ((r.book60, _BOOK_KEYS),
                           (r.book50, _BOOK_KEYS),
                           (r.shadow60, _SLICE_KEYS)):
            if not isinstance(book, dict) or set(book) != keys:
                raise ValueError(f"suite config {name!r} is forged")
        if not book_consistent(dict(r.book60)) \
                or not book_consistent(dict(r.book50)) \
                or not book_consistent(dict(r.shadow60), "n"):
            raise ValueError(f"suite config {name!r} is forged")
        if not isinstance(r.bands, (list, tuple)) \
                or len(r.bands) != len(BANDS):
            raise ValueError(f"suite config {name!r} bands forged")
        band_n = 0
        for band, (lo_b, hi_b) in zip(r.bands, BANDS):
            if not isinstance(band, dict) \
                    or set(band) != _BAND_KEYS \
                    or _fin(band.get("lo")) != lo_b \
                    or _fin(band.get("hi")) != hi_b \
                    or _int_ok(band.get("n")) is None \
                    or band["n"] < 0 \
                    or not book_consistent(dict(band), "n"):
                raise ValueError(
                    f"suite config {name!r} bands forged")
            band_n += band["n"]
        if band_n > r.n_signals:
            raise ValueError(f"suite config {name!r} bands forged")
    return peers_avail


def _suite_tables(s: SuiteResult) -> list[str]:
    peers_avail = _check_suite(s)
    lines = [
        f"### {s.label}",
        "",
        f"**{s.instrument}** — {s.bars:,} bars, {s.start} → {s.end} "
        f"({_fmt(s.years, '.2f')} years). {s.peers_note}",
        "",
        peers_line(peers_avail),
        "",
        "| Config | Signals | Book trades | Win% | PF | Return | MaxDD | "
        "Sharpe | Book avg R | Shadow @≥60 avg R | Book@50 return |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, _ in CONFIGS:
        r = s.results[name]
        b = dict(r.book60)
        shadow60, book50 = dict(r.shadow60), dict(r.book50)
        lines.append(
            f"| {name} | {r.n_signals} | {b['trades']} | "
            f"{_fmt(b['win_rate'], '.1f')} | {_fmt(b['pf'], '.2f')} | "
            f"{_fmt(b['return_pct'], '+.2f')}% | "
            f"{_fmt(b['max_dd_pct'], '.2f')}% | "
            f"{_fmt(b['sharpe'], '.2f')} | {_fmt(b['avg_r'], '+.3f')} | "
            f"{_fmt(shadow60['avg_r'], '+.3f')} "
            f"(n={shadow60['n']}) | "
            f"{_fmt(book50['return_pct'], '+.2f')}% |")
    lines += ["", "Score-band discrimination (shadow book — every "
              "signal standalone; backing must rank: higher band, "
              "better avg R):", ""]
    for name, _ in CONFIGS:
        r = s.results[name]
        cells = " · ".join(
            f"{bd['lo']:.0f}–{bd['hi']:.0f}: "
            f"{_fmt(bd['avg_r'], '+.3f')}R "
            f"(n={bd['n']})" for bd in [dict(x) for x in r.bands])
        lines.append(f"- **{name}:** {cells}")
    lines.append("")
    return lines


def _jsonable(v):
    """Strict-JSON value: non-finite floats (PF inf on a no-loss
    book, NaN Sharpe) become None instead of the invalid JSON
    literals Infinity/NaN json.dumps emits by default."""
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, float) and _fin(v) is None:
        return None
    return v


def suite_to_json(s: SuiteResult) -> dict:
    peers_avail = _check_suite(s)
    return _jsonable({
        "label": s.label, "instrument": s.instrument, "bars": s.bars,
        "start": s.start, "end": s.end, "years": s.years,
        "peers_available": peers_avail,
        "results": {
            name: {
                "n_signals": r.n_signals, "book60": dict(r.book60),
                "book50": dict(r.book50),
                "shadow60": dict(r.shadow60),
                "bands": [dict(bd) for bd in r.bands],
            } for name, r in s.results.items()
        },
    })


def main35(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="GoldenSwing Phase-3.5 validation",
        allow_abbrev=False)
    ap.add_argument("--refresh-data", action="store_true")
    args = ap.parse_args(argv)

    peers = load_peers(refresh=args.refresh_data)

    gold = load_gold_h1(refresh=args.refresh_data)
    in_sample = run_suite(
        gold, peers, "Test 1 — IN-SAMPLE combo test (development window)",
        "GC=F hourly (gold futures)",
        "RS peers: silver SI=F + dollar DX-Y.NYB, same caches as Phase 3.")

    a = in_sample.results["combo A {relstr, volume, phases}"]
    b = in_sample.results["combo B {A + bollinger}"]
    winner = pick_winner(a, b)
    if _measured(winner) is None:
        raise RuntimeError(
            "no measured combo book in-sample (tiny/non-finite "
            "trades) — no winner is invented")
    winner_name = winner.name

    silver = load_peer_h1("silver", refresh=args.refresh_data)
    if silver is None:
        raise RuntimeError("silver SI=F data unavailable — OOS-1 cannot run")
    oos_silver = run_suite(
        silver, peers, "Test 2 — OUT-OF-SAMPLE: silver (instrument change)",
        "SI=F hourly (silver futures)",
        "RS peers: silver leg is the instrument itself (ratio 1.0, flat "
        "by construction); the dollar leg carries RS. Same peer dict, "
        "same config — no rewiring.")

    btc = load_btc_h1(refresh=args.refresh_data)
    oos_btc = run_suite(
        btc, peers, "Test 3 — OUT-OF-SAMPLE: BTC (asset-class change)",
        "BTC-USD hourly (Yahoo spot)",
        "RS peers: silver + dollar (both exogenous to BTC). 24/7 series; "
        "session/killzone tags are UTC-hour based as in-sample.")

    suites = [in_sample, oos_silver, oos_btc]
    payload = {"winner": winner_name,
               "suites": [suite_to_json(s) for s in suites]}
    (REPO_ROOT / "data" / "validation_results.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        "# GoldenSwing — Validation (Phase 3.5)",
        "",
        "Combo test + out-of-sample validation of the Phase-3 feature "
        "verdicts. Same detector, same Phase-2 flags "
        "(`require_sweep_confirmation`, `daily_veto`), same v2 exits, "
        "same $0.45/oz cost, 1% risk — NO parameter changes between "
        "in-sample and out-of-sample runs.",
        "",
        "## Recommended config (decided in-sample, rule fixed pre-run)",
        "",
        f"**Winner: {winner_name}** — higher book-@≥60 return wins; "
        "if within 1.0pp, lower MaxDD wins.",
        "",
    ]
    for s in suites:
        lines += _suite_tables(s)
    lines += [
        "## The earlier-window test (Oct 2022 → Oct 2024 gold) — NOT RUN",
        "",
        "Yahoo (the repo's only wired hourly source) refuses 1h bars "
        "older than 730 days: `1h data not available … The requested "
        "range must be within the last 730 days` (verified "
        "2026-10-11 against GC=F for Nov 2022). Dukascopy's public "
        "datafeed and Stooq intraday both reset/empty-reply from this "
        "environment after repeated probes. No local cache of "
        "2022–2024 hourly gold exists on this machine. Rather than "
        "dress an in-sample split up as out-of-sample, this test is "
        "recorded as BLOCKED on data; it is the first run to execute "
        "when a 2022–2024 hourly gold feed becomes available.",
        "",
        "## Verdict",
        "",
        "VERDICT_PLACEHOLDER",
        "",
    ]
    out = REPO_ROOT / "VALIDATION.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main35()
