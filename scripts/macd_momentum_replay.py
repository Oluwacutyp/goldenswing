"""MACD Momentum Entry Engine replay — owner-shared 2026-12-12.

Measures the port (goldenswing/playbooks/macd_momentum.py) on the
real MT5 export with the owner's method as the PRIMARY
configuration (H1+M15 EMA200 direction gate + M1 retest entries +
fixed-pips ladder), plus labelled ablations: bias on/off, retest
on/off, fixed-pips vs ATR risk model, M5/M15 entries as secondary
context.  Corrected spread $0.24/trade charged in R.  No parameter
is tuned: every number is the source default or a labelled
ablation/variant.

Usage:
  python scripts/macd_momentum_replay.py [export_dir] [out_json]
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.playbooks.macd_momentum import (
    DEFAULT_PARAMS,
    bias_series,
    compute_indicators,
    retest_series,
    run_machine,
)
from goldenswing.reader.session_timeframes import session_of

# Defaults only: argv is parsed in main(), never captured at
# import time (under pytest argv[1] is a test path, and a later
# main() would have written to a pytest argument).
EXPORT = Path("~/workspace/gs-mt5-export-20261211").expanduser()
OUT = None



# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)


def _basis(row, source, rule, scope="population"):
    return _sn_basis.basis_named_row(
        row, source, overlap=(rule, scope),
        charged=(0.24,) if source == _FLAT else ())


_FLAT = _sn_basis.FLAT_SPREAD_SOURCE

def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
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
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip():
        return "refusing blank report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None



_TFS = ("M1", "M5", "M15", "H1", "H4", "D1")


def load(tf: str) -> pd.DataFrame:
    if type(tf) is not str or tf not in _TFS:
        raise ValueError(f"unknown timeframe {tf!r}")
    path = EXPORT / f"mt5-{tf}-20251201-20261211.csv"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"{path}: symlinked/non-regular input")
    df = pd.read_csv(path, parse_dates=["time"])
    # scripts9b: pandas mangles a duplicate header to close.1,
    # so duplicated() never fired — the impostor first close,
    # a respelled/homoglyph twin, or a secret-shaped extra
    # column measured beside the honest series.  Exact export
    # columns only.
    if not {"time", "open", "high", "low", "close"} <= set(
            df.columns) or not set(df.columns) <= {
            "time", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: missing/duplicate/extra columns")
    times = pd.DatetimeIndex(df["time"])
    if not len(df) or not times.is_monotonic_increasing:
        # Sorting a shuffled export is lookahead with extra steps.
        raise ValueError(f"{path}: time not increasing")
    if times.has_duplicates:
        # Exact duplicate rows are export repeats; divergent
        # rows at one instant are ambiguous — keep neither story.
        dup = df[times.duplicated(keep=False)]
        if dup.drop_duplicates().shape[0] != \
                dup["time"].nunique():
            raise ValueError(
                f"{path}: divergent duplicate timestamps")
        df = df[~times.duplicated(keep="last")]
        times = pd.DatetimeIndex(df["time"])
    for col in ("open", "high", "low", "close"):
        vals = df[col].to_numpy(float)
        if not np.isfinite(vals).all() or (vals < 50).any() \
                or (vals > 20000).any():
            raise ValueError(f"{path}: corrupt {col} values")
    if (df["high"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any():
        raise ValueError(f"{path}: impossible OHLC")
    # scripts9b: wrong-timeframe spacing and a forming last
    # bar (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _times_utc = pd.DatetimeIndex(
        pd.to_datetime(df["time"], utc=True))
    _steps = sorted(
        s / 60.0 for s in _times_utc.to_series().diff(
        ).dt.total_seconds().dropna())
    if _times_utc.isna().any() or (
            len(_times_utc) and _times_utc.max()
            + pd.Timedelta(minutes=_tf_min)
            > pd.Timestamp.now(tz="UTC")) or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{path}: forming or wrong-spacing bars")
    return df.set_index("time")



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        # Exact plain numbers: a lying float subclass minted
        # via __float__ (stored -100, claimed +5), Decimal/str
        # coerced, huge ints crashed float() with OverflowError.
        if type(r).__name__ not in ("int", "float", "int64",
                                    "int32", "float64", "float32"):
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError, OverflowError):
            nonfinite += 1
            continue
        if not _isfinite(v) or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; bool/str never coerced."""
    if type(x).__name__ not in ("int", "float", "int64", "int32",
                                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) and abs(v) <= 1e12 else None


def _dir_ok(d):
    return type(d).__name__ in ("int", "int64", "int32") and int(d) in (1, -1)


def _idx_ok(i, n):
    return (type(i).__name__ in ("int", "int64", "int32")
            and 0 <= int(i) < n)

def cells(trades: list[dict]) -> dict:
    _seen, _uniq = set(), []
    for _t in trades or []:
        if id(_t) in _seen:
            continue  # same trade object counted thrice before
        _seen.add(id(_t))
        _uniq.append(_t)
    trades = _uniq
    _clean, _nf, _cen = _finite_rs(
        [t.get("r_net") for t in trades])
    n = len(_clean)
    if not n:
        return _basis({"n": 0, "nonfinite": _nf, "censored": _cen}, _FLAT, "one_active_8bar_cooldown_v1", "population_once_subsets_inherit")
    r = np.array(_clean)
    wins = r[r > 0]
    losses = r[r <= 0]
    curve = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(curve) - curve)) \
        if n else 0.0

    def _stat(v, digits):
        return round(float(v), digits) if _isfinite(float(v)) \
            else None

    _pf = (float(wins.sum() / abs(losses.sum()))
           if len(losses) and losses.sum() else None)
    return _basis({
        "n": n, "nonfinite": _nf, "censored": _cen,
        "win_rate": round(len(wins) / n, 3),
        "total_r": _stat(r.sum(), 2),
        "expectancy": _stat(r.mean(), 3),
        "pf": _stat(_pf, 2) if _pf is not None else None,
        "max_dd_r": _stat(dd, 2),
        "avg_win": _stat(wins.mean(), 3) if len(wins) else None,
        "avg_loss": _stat(losses.mean(), 3)
        if len(losses) else None,
    }, _FLAT, "one_active_8bar_cooldown_v1",
        "population_once_subsets_inherit")


def run_config(df, h1, m15, *, bias_on, retest_on, risk_model,
               entry_minutes, retest_window=30):
    p = replace(DEFAULT_PARAMS, risk_model=risk_model)
    o, h, l, c = (df[k].to_numpy(dtype=float)
                  for k in ("open", "high", "low", "close"))
    ind = compute_indicators(o, h, l, c, p)
    bias = bias_series(df, h1, m15, entry_minutes) if bias_on else None
    rl = rs = None
    if retest_on:
        rl, rs = retest_series(o, h, l, c, ind["atr"],
                               window=retest_window)
    res = run_machine(o, h, l, c, p, bias=bias, retest_long=rl,
                      retest_short=rs, ind=ind)
    for tr in res["trades"]:
        tr["ts"] = str(df.index[tr["signal_idx"]])
        tr["session"] = session_of(df.index[tr["signal_idx"]])[0]
    return res


def split(trades, key):
    groups: dict[str, list] = {}
    for t in trades:
        groups.setdefault(str(key(t)), []).append(t)
    return {k: cells(v) for k, v in sorted(groups.items())}



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile23): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None) -> int:
    global EXPORT, OUT
    import argparse
    ap = argparse.ArgumentParser(
        description="MACD momentum replay [export_dir] [out_json]",
        allow_abbrev=False)
    ap.add_argument("export_dir", nargs="?", type=Path,
                    default=Path(
                        "~/workspace/gs-mt5-export-20261211"
                    ).expanduser())
    ap.add_argument("out_json", nargs="?", type=Path, default=None)
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    if not str(args.export_dir).strip():
        print("export_dir must not be blank", file=sys.stderr)
        return 2
    if args.out_json is not None:
        _refusal = _out_refusal(args.out_json)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        # --out aliasing an export CSV destroys the evidence.
        for _tf in _TFS:
            _src = args.export_dir / \
                f"mt5-{_tf}-20251201-20261211.csv"
            try:
                if args.out_json.exists() and _src.exists() \
                        and args.out_json.samefile(_src):
                    print("out aliases an export input — refusing",
                          file=sys.stderr)
                    return 2
            except OSError:
                pass
    EXPORT, OUT = args.export_dir, args.out_json
    frames = {tf: load(tf) for tf in ("M1", "M5", "M15", "H1")}
    if any(not len(df) for df in frames.values()):
        print("INCONCLUSIVE: an export frame is empty")
        return 3
    h1, m15 = frames["H1"], frames["M15"]
    report: dict = {
        "export": str(EXPORT),
        "frames": {tf: {"bars": len(df),
                        "from": str(df.index[0]),
                        "to": str(df.index[-1])}
                   for tf, df in frames.items()},
        "configs": {},
    }
    print("frames:", report["frames"])

    def add(name, tf, minutes, **kw):
        res = run_config(frames[tf], h1, m15,
                         entry_minutes=minutes, **kw)
        trades = res["trades"]
        floor_pass = [t for t in trades
                      if _fin(t.get("atr")) is not None
                      and t["atr"] > 0
                      and _fin(t.get("stop_dist")) is not None
                      and _fin(t.get("entry")) is not None
                      and t.get("targets")
                      and _fin(t["targets"][0]) is not None
                      and t["stop_dist"] / t["atr"] >= 0.5
                      and abs(t["targets"][0] - t["entry"])
                      / t["atr"] >= 1.0]
        report["configs"][name] = {
            "cells": cells(trades),
            "floor_pass": cells(floor_pass),
            "floor_refused_n": len(trades) - len(floor_pass),
            "median_atr": round(float(np.median(
                [t["atr"] for t in trades])), 2) if trades else None,
            "open_at_end": res["open_trade"] is not None,
            "signals": len(res["signals"]),
        }
        print(f"{name:44s}", report["configs"][name]["cells"])
        return res

    # Primary + ablations on M1.
    primary = add("M1 PRIMARY bias+retest fixed",
                  "M1", 1, bias_on=True, retest_on=True,
                  risk_model="XAUUSD Fixed Pips")
    add("M1 bias+retest ATR", "M1", 1, bias_on=True, retest_on=True,
        risk_model="ATR Based")
    add("M1 bias only fixed", "M1", 1, bias_on=True,
        retest_on=False, risk_model="XAUUSD Fixed Pips")
    add("M1 retest only fixed", "M1", 1, bias_on=False,
        retest_on=True, risk_model="XAUUSD Fixed Pips")
    add("M1 engine-only fixed (script defaults)", "M1", 1,
        bias_on=False, retest_on=False,
        risk_model="XAUUSD Fixed Pips")
    add("M1 engine-only ATR", "M1", 1, bias_on=False,
        retest_on=False, risk_model="ATR Based")
    add("M1 PRIMARY retest-window-15 variant", "M1", 1,
        bias_on=True, retest_on=True,
        risk_model="XAUUSD Fixed Pips", retest_window=15)
    add("M1 PRIMARY retest-window-60 variant", "M1", 1,
        bias_on=True, retest_on=True,
        risk_model="XAUUSD Fixed Pips", retest_window=60)
    # Secondary clocks.
    for tf, minutes in (("M5", 5), ("M15", 15)):
        add(f"{tf} bias+retest fixed", tf, minutes, bias_on=True,
            retest_on=True, risk_model="XAUUSD Fixed Pips")
        add(f"{tf} bias+retest ATR", tf, minutes, bias_on=True,
            retest_on=True, risk_model="ATR Based")
        add(f"{tf} engine-only fixed", tf, minutes, bias_on=False,
            retest_on=False, risk_model="XAUUSD Fixed Pips")

    # Primary splits.
    trades = primary["trades"]
    mid = len(trades) // 2
    report["primary_splits"] = {
        "grade": split(trades, lambda t: t["grade"]),
        "a_plus_vs_rest": split(
            trades, lambda t: "A+" if t["grade"] == "A+" else "rest"),
        "setup_type": split(trades, lambda t: t["setup_type"]),
        "session": split(trades, lambda t: t["session"]),
        "direction": split(
            trades, lambda t: "long" if t["direction"] == 1
            else "short"),
        "exit_reason": split(trades, lambda t: t["exit_reason"]),
        "halves_by_trade_count": {
            "H1": cells(trades[:mid]), "H2": cells(trades[mid:])},
        "score_band": split(
            trades, lambda t: "85+" if t["score"] >= 85 else
            "75-85" if t["score"] >= 75 else "<75"),
    }
    # Geometry-floor admission on the primary (inv>=0.5x, TP1>=1x).
    floor_pass = [t for t in trades
                  if _fin(t.get("atr")) is not None and t["atr"] > 0
                  and _fin(t.get("stop_dist")) is not None
                  and _fin(t.get("entry")) is not None
                  and t.get("targets")
                  and _fin(t["targets"][0]) is not None
                  and t["stop_dist"] / t["atr"] >= 0.5
                  and abs(t["targets"][0] - t["entry"]) / t["atr"]
                  >= 1.0]
    report["primary_floor"] = {
        "pass": cells(floor_pass),
        "refused_n": len(trades) - len(floor_pass),
        "median_atr": round(float(np.median(
            [t["atr"] for t in trades])), 2) if trades else None,
    }
    days = max(1, (frames["M1"].index[-1]
                   - frames["M1"].index[0]).days)
    report["primary_character"] = {
        "signals_per_calendar_day": round(
            len(primary["signals"]) / days, 2),
        "a_plus_share": round(
            sum(1 for t in trades if t["grade"] == "A+")
            / max(1, len(trades)), 3),
        "tp3_rate": round(
            sum(1 for t in trades if t["exit_reason"] == "TP3")
            / max(1, len(trades)), 3),
        "tp3_rate_a_plus": round(
            sum(1 for t in trades if t["grade"] == "A+"
                and t["exit_reason"] == "TP3")
            / max(1, sum(1 for t in trades
                         if t["grade"] == "A+")), 3),
    }
    print(json.dumps(report["primary_splits"], indent=1, allow_nan=False))
    print("floor:", report["primary_floor"])
    print("character:", report["primary_character"])
    if not trades:
        print("INCONCLUSIVE: zero primary trades — report not "
              "overwritten", file=sys.stderr)
        return 3
    if OUT:
        _refusal = _out_refusal(OUT)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        OUT.write_text(json.dumps(report, indent=1, default=str, allow_nan=False), encoding="utf-8", newline="\n")
        print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
