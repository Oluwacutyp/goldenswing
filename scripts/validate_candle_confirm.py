"""Validate the POI candle-shape confirmation filter (rejection /
engulfing at the POI) against the existing hierarchy backtest.

WITH vs WITHOUT on the SAME trade book: the harness takes every
trade as before (WITHOUT) and annotates each with
``candle_confirmed`` / ``candle_shape`` from the entry-TF bars
composing the signal H1 bar — the bars live would have seen before
the next-open entry, so the comparison is causally clean.  WITH =
the confirmed-only subset.  No params are tuned; the numbers are
reported as they are, even if the filter hurts.

Window is limited by the M5 file (2026-04 -> 2026-10): the harness
needs the full stack incl. M5, and M5 history starts 2026-04-01.

Usage:  python3 scripts/validate_candle_confirm.py
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from goldenswing.backtest.mtf_hierarchy import (
    PRODUCTION_STAMPS, build_hierarchy_frames, run_hierarchy_backtest)

ROOT = Path(__file__).resolve().parents[1]
H1 = ROOT / "data" / "OANDA_XAU_USD_H1_20241001_20261012.csv"
M15 = ROOT / "data" / "OANDA_XAU_USD_M15_20241001_20261012.csv"
M5 = ROOT / "data" / "OANDA_XAU_USD_M5_20260401_20261012.csv"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _validate_ohlc(df: pd.DataFrame, label: str) -> pd.DataFrame:
    """Corrupt bars are not a validation sample: NaN/duplicate/
    non-positive bars used to measure as a reading (or crash)."""
    if df.empty:
        raise ValueError(f"{label}: no bars")
    if not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None or df.index.hasnans:
        raise ValueError(f"{label}: index is not a UTC timeline")
    if df.index.has_duplicates or not df.index.is_monotonic_increasing:
        raise ValueError(f"{label}: duplicate/unsorted timestamps")
    if df.index.isna().any():
        raise ValueError(f"{label}: NaT timestamps")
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

def load(path: Path) -> pd.DataFrame:
    _input_refusal(path)
    with open(path, encoding="utf-8") as _fh:
        _header = _fh.readline().strip().split(",")
    if len(_header) != len(set(_header)):
        raise ValueError(f"{path.name}: duplicate columns")
    df = pd.read_csv(path, parse_dates=["ts"])
    if df["ts"].dtype.kind in "fiu":
        raise ValueError(f"{path.name}: numeric timestamps")
    # No silent sort: a shuffled export is corrupt, sorting it
    # fabricates a causal sample.  Mixed-offset respellings
    # normalise to UTC so duplicate instants collide.
    df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    df = df.set_index("ts")
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return _validate_ohlc(
        df[["open", "high", "low", "close", "volume"]], path.name)


def _row(label: str, s: dict) -> str:
    # PF inf (wins-only) / NaN / win>100% are unmeasured, never
    # printed as a perfect score.
    import math as _math
    def num(key, fmt, lo=None, hi=None):
        v = s.get(key)
        if type(v) not in (int, float) or not _math.isfinite(v) \
                or (lo is not None and v < lo) \
                or (hi is not None and v > hi):
            return "n/a"
        return format(v, fmt)
    trades = s.get("total_trades")
    trades = trades if type(trades) is int and trades >= 0 else "n/a"
    return (f"  {label}: trades={trades} "
            f"win={num('win_rate', '.2f', 0.0, 100.0)}% "
            f"total_R={num('total_R', '+.1f')} "
            f"PF={num('profit_factor', '.3f', 0.0)} "
            f"avg_R={num('avg_R', '+.2f')} "
            f"maxDD={num('max_drawdown_R', '.1f', 0.0)}R")



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile15)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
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
    # argv used to be ignored entirely: --help started the full
    # backtest.  argparse owns it now (unknown -> rc2).
    ap = _Parser(description=__doc__, allow_abbrev=False)
    ap.parse_args(_argv_guard(ap, argv))
    print(_reg_basis.basis_line("validate_candle_confirm.py"))
    try:
        h1 = load(H1)
        m15 = load(M15)
        m5 = load(M5)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot load data: {exc}", file=sys.stderr)
        return 2
    frames = build_hierarchy_frames(h1, m15, m5)
    h1f = frames["H1"]
    if len(h1f) == 0:
        print("INCONCLUSIVE: full-stack intersection is empty — "
              "the H1/M15/M5 windows do not overlap.")
        return 3
    print(f"window: {h1f.index[0].date()} -> {h1f.index[-1].date()} "
          f"({len(h1f)} H1 bars, full-stack intersection)")
    result = run_hierarchy_backtest(frames, stamps=PRODUCTION_STAMPS)
    trades = result["trades"]
    print(f"  gate_counts: {result['gate_counts']}")
    print(_row("WITHOUT (all trades)", result["summary"]))
    print(_row("WITH (candle-confirmed only)",
               result["candle_confirmed"]))
    n = len(trades)
    n_conf = result["candle_confirmed_trades"]
    print(f"  confirm rate: {n_conf}/{n} "
          f"({100.0 * n_conf / n:.0f}% of trades)" if n else
          "  confirm rate: no trades")
    shapes = Counter(t["candle_shape"] for t in trades)
    print(f"  shapes (first): {dict(shapes)}")
    fam = Counter(s for t in trades
                  for s in t.get("candle_shapes", []))
    print(f"  shapes (family, all confirmed): {dict(fam)}")
    if n < 30:
        print(f"  INCONCLUSIVE: {n} trades is below the 30-trade "
              f"minimum for a WITH-vs-WITHOUT verdict — the filter "
              f"is built and annotated, but NOT validated.")
    for direction, label in ((1, "WITH long"), (-1, "WITH short")):
        sub = [t for t in trades
               if t["candle_confirmed"]
               and type(t["direction"]) is int
               and t["direction"] == direction]
        if not sub:
            print(f"  {label}: no trades")
            continue
        import math as _math
        rs = [float(t["r_net"]) for t in sub
              if type(t["r_net"]) in (int, float)
              and abs(t["r_net"]) <= 1e6
              and _math.isfinite(t["r_net"])]
        censored = len(sub) - len(rs)
        if not rs:
            print(f"  {label}: trades=0 censored={censored} "
                  f"(no finite R measured)")
            continue
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) \
            else None  # wins-only PF is undefined, never inf
        pf_txt = f"{pf:.3f}" if pf is not None else "n/a"
        print(f"  {label}: trades={len(rs)} censored={censored} "
              f"win={100.0 * len(wins) / len(rs):.1f}% "
              f"total_R={sum(rs):+.1f} PF={pf_txt} "
              f"avg_R={sum(rs) / len(rs):+.2f}")
    return 3 if n < 30 else 0


if __name__ == "__main__":
    raise SystemExit(main())
