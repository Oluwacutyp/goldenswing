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
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..features import FeatureEngine
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from ..intelligence.data import plain_numeric_dtype, plain_tz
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
    _h1_bars,
    _read_cache_csv,
    _strict_times,
    clean_bars,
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
    _NoDupAction,
    _plain_items,
    _write_report_file,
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
    df = df.copy(deep=True)  # checked-frame snapshot (bt8a)
    families = check_families(families)
    if not _plain_text(name) or not name.strip():
        raise ValueError("config name would forge report rows")
    plain_states = _plain_items(states)
    if plain_states is not None:
        # Underlying storage only: a lying list iterated honest
        # states over stored junk (bt8a).
        states = plain_states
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
    if not all(_plain_text(x)
               for x in (label, instrument, peers_note)) \
            or not label.strip() or not instrument.strip():
        raise ValueError("suite label/instrument/peers_note are text")
    df = df.copy(deep=True)  # checked-frame snapshot (bt8a)
    if isinstance(peers, dict):
        # Plain snapshot: a flipping peers dict checked honest
        # and attached forged frames (bt8a).
        peers = {k: dict.__getitem__(peers, k)
                 for k in dict.__iter__(peers)}
    peers = check_peers(peers)  # canonical snapshot RS reads (data14c)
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


def _plain_mapping(x):
    """Underlying dict storage as a plain dict, or None: a dict
    subclass whose keys()/get() flip between check and render
    is read as stored (bt8a)."""
    if not isinstance(x, dict):
        return None
    out = {}
    for k in dict.__iter__(x):
        if type(k) is not str:
            return None
        out[k] = dict.__getitem__(x, k)
    return out


def _measured(r: ValResult, window=None):
    """(return_pct, max_dd_pct) when ``r`` is a measured book, else
    None: absent window/counts, n_signals below its own trades,
    non-finite numbers, an impossible return (<-100%) or
    drawdown (outside [0, 100]), pf/win/avg that cannot coexist,
    or tiny/forged trade counts are unmeasured and cannot win."""
    try:
        book = _plain_mapping(getattr(r, "book60", None))
        if window is None:
            window = getattr(r, "window", None)
        if book is None \
                or not count_measured(book, "trades") \
                or not window_ok(window) \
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
    # Windows judged are the windows measured: re-reading them
    # inside _measured let a flipping window compare on one
    # window and measure on another (bt8a).
    ma, mb = _measured(a, wa), _measured(b, wb)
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
    unusable — they used to pass on bar count alone.  Exact
    frame/clock types, a proven tz, micro/nanosecond-shifted
    stamps, the still-open current hour, junk columns and
    inf/huge volume likewise (bt8a)."""
    if not (type(df) is pd.DataFrame and len(df) > 1000
            and type(df.index) is pd.DatetimeIndex
            and plain_tz(df.index.tz)
            and not df.index.isna().any()
            and df.index.is_monotonic_increasing
            and not df.index.has_duplicates):
        return False
    plain_cols = [c if type(c) is str else None for c in df.columns]
    if any(c is None for c in plain_cols) \
            or not set(plain_cols) <= {"open", "high", "low",
                                       "close", "volume"} \
            or len(set(plain_cols)) != len(plain_cols):
        return False
    if df.index.max() + pd.Timedelta(hours=1) \
            > pd.Timestamp.now(tz="UTC"):
        return False  # future / still-open bars are not history
    if (df.index.minute != 0).any() or (df.index.second != 0).any() \
            or (df.index.microsecond != 0).any() \
            or (df.index.nanosecond != 0).any():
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
    if "volume" in plain_cols:
        vol = df.iloc[:, plain_cols.index("volume")]
        if not plain_numeric_dtype(vol.dtype):
            return False
        vals = vol.to_numpy(dtype=float, na_value=float("nan"))
        if not ((vals >= 0) & (vals <= 1e15)).all():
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
            # The loader gate, never raw cache bytes (bt8a): an
            # epoch-ns index fabricated a clock under to_datetime,
            # and junk columns / inf volume rode through verbatim.
            raw = _read_cache_csv(cache_path)
            clock = _strict_times(raw.index)
            if clock.isna().any() or clock.has_duplicates \
                    or not clock.is_monotonic_increasing:
                raise ValueError("BTC cache clock is corrupt")
            df = _h1_bars(clean_bars(raw))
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
    # No pipe/control/format/bidi/line-separator characters: a
    # label carrying U+202E or U+2028 renders as a different
    # report row than the one that was checked (bt8a).
    return type(value) is str and "|" not in value and all(
        ord(c) >= 32
        and unicodedata.category(c) not in ("Cf", "Cc", "Cs",
                                            "Zl", "Zp")
        for c in value)


def _check_suite(s: SuiteResult):
    """A suite that can be printed/exported honestly: plain-text
    header (no forged sections/rows), bars/years/start/end that
    agree arithmetically, exactly the declared configs as
    distinct results on the suite's own window, complete books
    with no extra (secret-bearing) keys, and score bands that
    partition the declared BANDS.  Anything else is a named
    refusal in tables and JSON alike.

    Returns (plain SuiteResult snapshot, peers_available): every
    field is read ONCE into plain copies and rendering only ever
    sees the snapshot — a flipping label/book/bands property
    checked honest and rendered forged rows (bt8a)."""
    if not isinstance(s, SuiteResult):
        raise ValueError(  # noqa: TRY004 - named refusal
            "suite result is not a measured suite")
    label = getattr(s, "label", None)
    instrument = getattr(s, "instrument", None)
    bars = _int_ok(getattr(s, "bars", None))
    start_s = getattr(s, "start", None)
    end_s = getattr(s, "end", None)
    years = _fin(getattr(s, "years", None))
    peers_note = getattr(s, "peers_note", None)
    results_raw = _plain_mapping(getattr(s, "results", None))
    peers_raw = _plain_mapping(getattr(s, "peers_available", None))
    if results_raw is None or bars is None or bars < 60 \
            or not all(_plain_text(x) for x in
                       (label, instrument, start_s, end_s,
                        peers_note)) \
            or not label.strip() or not instrument.strip():
        raise ValueError("suite result is not a measured suite")
    from .mtf12 import _secret_shaped
    if any(_secret_shaped(x) for x in
           (label, instrument, peers_note)):
        raise ValueError("suite label carries secret-shaped text")
    peers_avail = check_peers_available(peers_raw)
    if set(results_raw) != {name for name, _ in CONFIGS}:
        raise ValueError(
            f"suite {label!r} results must carry exactly the "
            f"declared configs {[n for n, _ in CONFIGS]}, got "
            f"{sorted(results_raw)}")
    try:
        start, end = pd.Timestamp(start_s), pd.Timestamp(end_s)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("suite window is not a clock") from exc
    if pd.isna(start) or pd.isna(end) or start >= end \
            or ":" not in start_s or ":" not in end_s \
            or (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("suite window is not a clock")
    span_years = (end - start).total_seconds() / (365.25 * 86400)
    if years is None or years <= 0 or abs(
            years - span_years) > max(0.01, 0.01 * span_years):
        raise ValueError("suite years do not match its window")
    if bars - 1 > (end - start).total_seconds() / 60.0:
        raise ValueError("suite bars exceed its window span")
    raw_results = [results_raw[name] for name, _ in CONFIGS]
    if len({id(r) for r in raw_results}) != len(raw_results) or len(
            {id(getattr(r, "book60", None)) for r in raw_results}) \
            != len(raw_results):
        raise ValueError("suite rows are the same result/book "
                         "respelled as every config")
    plain_results = {}
    for name, _ in CONFIGS:
        r = results_raw[name]
        if not isinstance(r, ValResult):
            raise ValueError(  # noqa: TRY004 - named refusal
                f"suite config {name!r} is forged")
        n_signals = _int_ok(getattr(r, "n_signals", None))
        window = getattr(r, "window", None)
        if isinstance(window, tuple):
            window = tuple(tuple.__iter__(window))
        books = {}
        for attr, keys in (("book60", _BOOK_KEYS),
                           ("book50", _BOOK_KEYS),
                           ("shadow60", _SLICE_KEYS)):
            book = _plain_mapping(getattr(r, attr, None))
            if book is None or set(book) != keys:
                raise ValueError(f"suite config {name!r} is forged")
            books[attr] = book
        bands_raw = _plain_items(getattr(r, "bands", None))
        if bands_raw is None or len(bands_raw) != len(BANDS):
            raise ValueError(f"suite config {name!r} bands forged")
        bands = []
        band_n = 0
        for band_raw, (lo_b, hi_b) in zip(bands_raw, BANDS):
            band = _plain_mapping(band_raw)
            if band is None or set(band) != _BAND_KEYS \
                    or _fin(band.get("lo")) != lo_b \
                    or _fin(band.get("hi")) != hi_b \
                    or _int_ok(band.get("n")) is None \
                    or band["n"] < 0 \
                    or not book_consistent(band, "n"):
                raise ValueError(
                    f"suite config {name!r} bands forged")
            bands.append(band)
            band_n += band["n"]
        plain_r = ValResult(
            name=name, n_signals=n_signals if n_signals is not None
            else -1, book60=books["book60"], book50=books["book50"],
            shadow60=books["shadow60"], bands=bands, window=window)
        if n_signals is None or not 0 <= n_signals <= bars \
                or not window_ok(window) \
                or window[0] != start_s or window[1] != end_s \
                or window[2] != bars \
                or not result_counts_ok(plain_r) \
                or not book_consistent(books["book60"]) \
                or not book_consistent(books["book50"]) \
                or not book_consistent(books["shadow60"], "n") \
                or band_n != n_signals \
                or books["shadow60"]["n"] \
                != bands[2]["n"] + bands[3]["n"] \
                or abs(bands[2]["n"] * bands[2]["avg_r"]
                       + bands[3]["n"] * bands[3]["avg_r"]
                       - books["shadow60"]["n"]
                       * books["shadow60"]["avg_r"]) \
                > 1e-6 * max(1.0, abs(
                    books["shadow60"]["n"]
                    * books["shadow60"]["avg_r"])) \
                or books["book60"]["trades"] \
                > books["shadow60"]["n"] \
                or books["book50"]["trades"] \
                > bands[1]["n"] + bands[2]["n"] + bands[3]["n"]:
            raise ValueError(f"suite config {name!r} is forged")
        plain_results[name] = plain_r
    plain = SuiteResult(
        label=label, instrument=instrument, bars=bars,
        start=start_s, end=end_s, years=years,
        peers_note=peers_note, results=plain_results,
        peers_available=peers_avail)
    return plain, peers_avail


def _suite_tables(s: SuiteResult) -> list[str]:
    s, peers_avail = _check_suite(s)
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
    s, peers_avail = _check_suite(s)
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
    ap.add_argument("--refresh-data", action=_NoDupAction,
                    nargs=0, const=True, default=False)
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
    # Report files are fixed paths: a planted symlink/hardlink
    # there is write-through to a victim, never a report (bt8a).
    _write_report_file(
        REPO_ROOT / "data" / "validation_results.json",
        json.dumps(payload, indent=2, default=str))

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
    _write_report_file(out, "\n".join(lines))
    print("\n".join(lines))
    print(f"\n[written to {out}]")


if __name__ == "__main__":
    main35()
