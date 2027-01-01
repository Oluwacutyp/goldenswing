"""Validate the Daily QM playbook (qm_d1) on resampled daily bars.

No D1 CSV exists in this repo, so daily bars are built by resampling
the OANDA XAUUSD H1 files (open=first, high=max, low=min,
close=last, volume=sum) — the same source the other playbooks are
validated on, one timeframe up.  Resampling is calendar-true: each
daily bar aggregates exactly that UTC day's H1 bars.

Primary window (like the other playbooks): H1 2024-10 -> 2026-10
(~2y, ~500 daily bars).  Extended window: H1 2022-01 -> 2026-10
(~4y, ~1000 daily bars) — reported alongside, because a D1
pattern is rare and the 2y sample is thin.

NATIVE D1 MODE (--csv PATH): validate on a native MT5 D1 export
instead of resampled bars (see data/MT5_XAUUSD_D1_native_*.NOTES.md).
Native exports can be FRAGMENTED (MT5 history holes): pattern
detection must never run across a hole, so native mode splits the
frame into contiguous segments (a gap > 3 days breaks a segment)
and validates the LONGEST segment only — EXTENDED = the whole
longest segment, PRIMARY = its last 2 years.  Short fragments are
reported as skipped, never validated.  --replay-oct14 additionally
attempts the owner's Oct 14 2026 setup replay on the native file
and reports exactly what the playbook finds (or why it is blocked).

Backtests map WHERE a setup works, never binary kill/adopt: the
script reports the reading against the historical bar (PF >= 1.10
AND total R > 0 AND >= 30 trades) AND breakdowns by direction, tags
(sweep_head / displacement_break), drift alignment (QM direction vs
the 50-bar drift into the touch — a reversal that runs WITH the
longer drift vs one that fights it), ATR regime (touch-bar ATR vs
its median), and first/second half.  The reading is the map, not a
gate: qm_d1 is LIVE on the demo (owner directive 2026-10-22) and
forward live-demo performance is the verdict.

Usage:  python3 scripts/validate_qm_d1.py [--csv PATH] [--replay-oct14]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import (
    MIN_PF, MIN_TRADES, promotion_verdict, summarize)
from goldenswing.playbooks.qm_d1 import QMD1Playbook

#: A D1 QM needs up to 60 bars of formation history; below twice
#: that the sample cannot support a reading either way.
MIN_D1_BARS = 120

ROOT = Path(__file__).resolve().parents[1]
H1_PRIMARY = ROOT / "data" / "OANDA_XAU_USD_H1_20241001_20261012.csv"
H1_EARLY = ROOT / "data" / "OANDA_XAU_USD_H1_20220101_20241001.csv"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _validate_frame(df: pd.DataFrame, label: str) -> pd.DataFrame:
    """NaN/duplicate/non-positive bars are not a validation sample:
    a 2-row, all-NaN or duplicated CSV used to exit 0 with a
    meaningless reading."""
    if df.empty:
        raise ValueError(f"{label}: no bars")
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None or df.index.hasnans:
        raise ValueError(f"{label}: index is not a UTC timeline")
    if df.index.has_duplicates:
        raise ValueError(f"{label}: duplicate timestamps")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{label}: timestamps not increasing")
    cols = ["open", "high", "low", "close", "volume"]
    values = df[cols].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{label}: non-finite OHLCV values")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{label}: non-positive prices")
    if (df["high"] < df["low"]).any() or (df["volume"] < 0).any():
        raise ValueError(f"{label}: high<low or negative volume")
    if (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{label}: open/close outside high/low")
    from datetime import datetime, timedelta, timezone
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError(f"{label}: future-stamped bars")
    return df



def _input_refusal(path) -> None:
    """Symlink/FIFO/non-regular input is not the data file it
    claims to be (stale cache redirected, FIFO blocks)."""
    import stat as _stat
    p = Path(path)
    _abs = p if p.is_absolute() else Path.cwd() / p
    if p.is_symlink() or any(
            a.is_symlink() for a in _abs.parents) \
            or not _stat.S_ISREG(p.lstat().st_mode) \
            or p.lstat().st_nlink > 1:
        raise ValueError(f"{p.name}: not a regular file")

def load_h1(paths: list[Path]) -> pd.DataFrame:
    frames = []
    for path in paths:
        _input_refusal(path)
        with open(path, encoding="utf-8") as _fh:
            _header = _fh.readline().strip().split(",")
        if len(_header) != len(set(_header)):
            raise ValueError(f"H1 {path.name}: duplicate columns")
        df = pd.read_csv(path, parse_dates=["ts"])
        if df["ts"].dtype.kind in "fiu":
            raise ValueError(f"H1 {path.name}: numeric timestamps")
        df["ts"] = pd.to_datetime(df["ts"], utc=True,
                                  errors="coerce")
        df = df.set_index("ts")  # shuffled export refuses below
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames.append(_validate_frame(
            df[["open", "high", "low", "close", "volume"]],
            f"H1 {path.name}"))
    # The two H1 files abut at the seam stamp; duplicates WITHIN a
    # file already raised above, so dedupe only that seam — and
    # only when the seam prints agree.  A divergent seam silently
    # kept the stale first print as measured.
    joined = pd.concat(frames).sort_index()
    dup = joined[joined.index.duplicated(keep=False)]
    if len(dup) and dup.groupby(level=0).nunique().max().max() > 1:
        raise ValueError("H1 seam stamps diverge between files")
    joined = joined[~joined.index.duplicated(keep="first")]
    return _validate_frame(joined, "H1")


def to_daily(h1: pd.DataFrame) -> pd.DataFrame:
    """H1 -> D1 (UTC calendar days).  Days with no H1 bars (weekends /
    holidays) produce no bar — the D1 frame is trading days only."""
    grouped = h1.resample("1D")
    d1 = grouped.agg(
        {"open": "first", "high": "max", "low": "min", "close": "last",
         "volume": "sum"}).dropna()
    # A partial/forming day (1 H1 bar) is not a D1 bar: its
    # high/low/close are intraday-so-far, lookahead dressed as a
    # daily print.  Gold trades ~23 H1 bars/day; require >= 20.
    counts = grouped.size()
    return d1[counts.reindex(d1.index).fillna(0) >= 20]


def _atr_series(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["high"], df["low"], df["close"]
    prev = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - prev).abs(),
                    (l - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def _breakdown(label: str, cands) -> None:
    if not cands:
        print(f"  {label}: no trades")
        return
    s = summarize([c.outcome.r_net for c in cands])
    print(f"  {label}: trades={s['trades']} win={s['win_rate']:.1%} "
          f"total_R={s['total_r']:+.1f} PF={(f"{s['pf']:.3f}" if np.isfinite(s['pf']) else 'n/a')} "
          f"avg_R={s['avg_r']:+.2f}")


def validate(label: str, h1: pd.DataFrame) -> dict:
    return report(label, to_daily(h1))


def report(label: str, d1: pd.DataFrame) -> dict:
    if d1 is None or len(d1) < 2:
        raise ValueError(
            f"{label}: {0 if d1 is None else len(d1)} daily bars "
            "is not a validation sample")
    _validate_frame(d1, label)
    years = (d1.index[-1] - d1.index[0]).total_seconds() / 86400 / 365.25
    ctx = EngineContext(df=d1, states=[], years=years,
                        instrument="XAUUSD")
    pb = QMD1Playbook()
    raw_cands = pb.candidates(ctx)
    seen, cands = set(), []
    for c in raw_cands:
        key = (getattr(c, "signal_index", None),
               getattr(c, "direction", None))
        if id(c) in seen or key in seen:
            continue
        seen.add(id(c))
        seen.add(key)
        if type(c.signal_index) is int \
                and 0 <= c.signal_index < len(d1) \
                and type(c.direction) is int \
                and c.direction in (1, -1) \
                and isinstance(c.context, dict) \
                and isinstance(c.context.get("tags"),
                               (list, tuple, set)):
            cands.append(c)
    if len(cands) != len(raw_cands):
        print(f"  dropped {len(raw_cands) - len(cands)} forged/"
              "out-of-range candidates (never booked)")
    rs = [c.outcome.r_net for c in cands]
    s = summarize(rs)
    mid = len(d1) // 2
    # Halves sum the SAME finite sample summarize() books:
    # raw sums let a censored inf/NaN R print as the half total
    # while trades/PF silently excluded it.
    def _finite(c):
        r = c.outcome.r_net
        return float(r) if type(r) in (int, float) \
            and abs(r) <= 1e6 and np.isfinite(r) else None
    first = [r for c in cands if c.signal_index < mid
             for r in [_finite(c)] if r is not None]
    second = [r for c in cands if c.signal_index >= mid
              for r in [_finite(c)] if r is not None]
    ok, reason = promotion_verdict(s)
    print(f"{label}: daily bars={len(d1)} window: "
          f"{d1.index[0].date()} -> {d1.index[-1].date()} "
          f"({years:.2f} years)")
    print(f"  qm_d1: trades={s['trades']} win={s['win_rate']:.1%} "
          f"total_R={s['total_r']:+.1f} PF={(f"{s['pf']:.3f}" if np.isfinite(s['pf']) else 'n/a')} "
          f"avg_R={s['avg_r']:+.2f} maxDD={s['max_dd_r']:.1f}R "
          f"first_half_R={sum(first):+.1f} "
          f"second_half_R={sum(second):+.1f} -> "
          f"{'clears the historical bar' if ok else 'under the bar'} ({reason})")
    print("  breakdowns (where it works / doesn't):")
    _breakdown("long", [c for c in cands if c.direction == 1])
    _breakdown("short", [c for c in cands if c.direction == -1])
    _breakdown("sweep_head",
               [c for c in cands if "sweep_head" in c.context["tags"]])
    _breakdown("no sweep_head",
               [c for c in cands if "sweep_head" not in c.context["tags"]])
    _breakdown("displacement_break",
               [c for c in cands
                if "displacement_break" in c.context["tags"]])
    _breakdown("no displacement_break",
               [c for c in cands
                if "displacement_break" not in c.context["tags"]])
    # Drift alignment: QM direction vs the 50-bar drift into the
    # touch.  A QM is a reversal — "with drift" means the post-QM
    # move runs WITH the longer drift (the failed rally was the
    # counter-drift leg); "against drift" means it fights it.
    closes = d1["close"].to_numpy(dtype=float)
    with_drift, against_drift = [], []
    for c in cands:
        t = c.signal_index
        if t < 50:
            continue
        drift = np.sign(closes[t] - closes[t - 50])
        (with_drift if drift == c.direction else against_drift).append(c)
    _breakdown("with 50-bar drift", with_drift)
    _breakdown("against 50-bar drift", against_drift)
    # ATR regime: touch-bar ATR vs the median touch-bar ATR.
    atrs = _atr_series(d1).to_numpy(dtype=float)
    touch_atrs = [atrs[c.signal_index] for c in cands
                  if np.isfinite(atrs[c.signal_index])]
    med = float(np.median(touch_atrs)) if touch_atrs else 0.0
    _breakdown("ATR >= median (expanded)",
               [c for c in cands if atrs[c.signal_index] >= med])
    _breakdown("ATR < median (compressed)",
               [c for c in cands if atrs[c.signal_index] < med])
    # Exit reasons: how trades actually end (target / stop /
    # invalidation / timeout).
    reasons: dict[str, list[float]] = {}
    for c in cands:
        r = _finite(c)
        if r is not None:
            reasons.setdefault(str(c.outcome.exit_reason),
                               []).append(r)
    for reason_name, rlist in sorted(reasons.items()):
        print(f"  exit {reason_name}: n={len(rlist)} "
              f"total_R={sum(rlist):+.1f}")
    print()
    return s


def load_native_d1(path: Path) -> pd.DataFrame:
    """Native MT5 D1 export: time,open,high,low,close,volume,..."""
    _input_refusal(path)
    with open(path, encoding="utf-8") as _fh:
        _header = _fh.readline().strip().split(",")
    if len(_header) != len(set(_header)):
        raise ValueError("native D1: duplicate columns")
    df = pd.read_csv(path, parse_dates=["time"])
    if df["time"].dtype.kind in "fiu":
        raise ValueError("native D1: numeric timestamps")
    df["time"] = pd.to_datetime(df["time"], utc=True,
                                errors="coerce")
    df = df.set_index("time")  # shuffled export refuses below
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return _validate_frame(
        df[["open", "high", "low", "close", "volume"]], "native D1")


def contiguous_segments(d1: pd.DataFrame,
                        max_gap_days: int = 3) -> list[pd.DataFrame]:
    """Split a D1 frame at holes.  A gap > ``max_gap_days`` between
    consecutive bars breaks a segment — pattern detection must never
    run across a hole (a 60-bar lookback spanning a 275-day hole is
    meaningless).  Normal weekend gaps are 1-3 days and stay inside
    a segment."""
    if isinstance(max_gap_days, bool) \
            or not isinstance(max_gap_days, (int, float)) \
            or not np.isfinite(max_gap_days) or max_gap_days <= 0:
        raise ValueError(
            f"max_gap_days must be positive, got {max_gap_days!r}")
    if d1.empty:
        raise ValueError("no bars to segment")
    gaps = d1.index.to_series().diff().dt.total_seconds() / 86400
    breaks = gaps > max_gap_days
    groups = breaks.cumsum()
    return [g for _, g in d1.groupby(groups)]


def replay_oct14(d1: pd.DataFrame) -> None:
    """Replay the owner's Oct 14 2026 setup on native D1.

    The owner spotted a Daily QM at ~4,133-4,140 that held as
    resistance and dropped to ~4,104.  This runs the playbook on
    the native frame and reports exactly what it finds: pattern
    found? POI in the 4133-4140 zone? limit triggered? filled?
    A pattern needs up to 60 bars of formation history — if that
    history is inside a data hole, the replay is BLOCKED and this
    says so instead of claiming anything about the setup."""
    print("REPLAY Oct 14 2026 setup (owner: QM ~4,133-4,140, drop to ~4,104)")
    target = d1[d1.index.date == pd.Timestamp("2026-10-14").date()]
    if len(target):
        row = target.iloc[0]
        print(f"  Oct 14 D1 bar: O {row['open']:.3f} H {row['high']:.3f} "
              f"L {row['low']:.3f} C {row['close']:.3f} "
              f"(range ${row['high'] - row['low']:.2f})")
    else:
        print("  Oct 14 bar ABSENT from the native file — replay impossible.")
        return
    # Formation history available before Oct 14 within its segment.
    segs = contiguous_segments(d1)
    target_ts = pd.Timestamp("2026-10-14", tz="UTC")
    seg = next((s for s in segs
                if s.index[0] <= target_ts <= s.index[-1]), None)
    if seg is None:
        print("  Oct 14 bar is not in any contiguous segment — replay blocked.")
        return
    n_before = int((seg.index < target_ts).sum())
    print(f"  Bars before Oct 14 in the same contiguous segment: {n_before}")
    if n_before < 60:
        print("  REPLAY BLOCKED: the QM formation history (up to 60 bars) "
              "lies inside a data hole before Oct 11.  The 4-bar "
              "Oct 11-14 fragment cannot support QM detection.  "
              "No claim is made for or against the owner's Oct 14 QM.")
        return
    ctx = EngineContext(df=seg, states=[], years=1.0, instrument="XAUUSD")
    cands = QMD1Playbook().candidates(ctx)
    print(f"  Playbook candidates on the Oct-14 segment: {len(cands)}")
    for c in cands:
        print(f"    dir={c.direction:+d} signal_idx={c.signal_index} "
              f"tags={sorted(c.context.get('tags', []))} "
              f"R={c.outcome.r_net:+.2f} exit={c.outcome.exit_reason}")



def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile18)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--csv', '--replay-oct14')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--csv", default=None,
                    help="native MT5 D1 CSV (skips H1 resampling)")
    ap.add_argument("--replay-oct14", action="store_true",
                    help="attempt the Oct 14 2026 setup replay")
    args = ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("validate_qm_d1.py"))
    if args.csv is not None and str(args.csv).strip() in ("", "-"):
        print('--csv must not be blank', file=sys.stderr)
        return 2
    if args.csv is not None:
        args.csv = Path(args.csv)
    if args.replay_oct14 and args.csv is None:
        # The replay is defined on the native file; without --csv
        # it was silently ignored and the resampled run exited 0.
        print("--replay-oct14 requires --csv (native D1 file)",
              file=sys.stderr)
        return 2
    print(f"historical bar (map reference, not a gate): PF >= "
          f"{MIN_PF} AND total R > 0 AND trades >= {MIN_TRADES}")
    print("qm_d1 is LIVE on the demo (owner directive 2026-10-22) — "
          "this script only measures the historical map.")
    print()
    try:
        if args.csv is not None:
            print(f"Daily QM (qm_d1) validation — NATIVE MT5 D1 ({args.csv.name})")
            d1 = load_native_d1(args.csv)
            print(f"  native file: {len(d1)} bars "
                  f"{d1.index[0].date()} -> {d1.index[-1].date()}")
            segs = contiguous_segments(d1)
            print(f"  contiguous segments: {len(segs)}")
            for i, s in enumerate(segs):
                print(f"    seg {i}: {len(s)} bars "
                      f"{s.index[0].date()} -> {s.index[-1].date()}")
            main_seg = max(segs, key=len)
            if len(main_seg) < MIN_D1_BARS:
                print(f"INCONCLUSIVE: longest contiguous segment "
                      f"has {len(main_seg)} daily bars "
                      f"(< {MIN_D1_BARS} floor) — no QM reading "
                      f"is possible on this sample.")
                return 3
            skipped = [s for s in segs if s is not main_seg]
            for s in skipped:
                print(f"  SKIPPED fragment ({len(s)} bars "
                      f"{s.index[0].date()} -> {s.index[-1].date()}): "
                      "too short for QM validation, never run across holes")
            print()
            two_y_ago = main_seg.index[-1] - pd.Timedelta(days=730)
            primary = main_seg[main_seg.index >= two_y_ago]
            if len(primary) >= MIN_D1_BARS:
                report("PRIMARY native D1 (last 2y of longest "
                       "segment)", primary)
            else:
                print(f"PRIMARY native D1: INCONCLUSIVE — last-2y "
                      f"slice has {len(primary)} bars "
                      f"(< {MIN_D1_BARS} floor); EXTENDED only.")
            report("EXTENDED native D1 (longest contiguous segment)", main_seg)
            if args.replay_oct14:
                replay_oct14(d1)
            return 0
        print("Daily QM (qm_d1) validation — H1 resampled to D1")
        primary_h1 = load_h1([H1_PRIMARY])
        if len(to_daily(primary_h1)) < MIN_D1_BARS:
            print(f"INCONCLUSIVE: primary window resamples to "
                  f"{len(to_daily(primary_h1))} daily bars "
                  f"(< {MIN_D1_BARS} floor).")
            return 3
        validate("PRIMARY 2024-10 -> 2026-10 (~2y)", primary_h1)
        validate("EXTENDED 2022-01 -> 2026-10 (~4y)",
                 load_h1([H1_EARLY, H1_PRIMARY]))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot validate: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
