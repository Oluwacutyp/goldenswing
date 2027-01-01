"""Replay: sweep-reclaim (tradewsamet) on the real MT5 export.

Usage: python scripts/sweep_reclaim_replay.py [export_dir]
Prints headline + ablations + grade splits as JSON.  Spread
$0.24/trade charged in R, stop-first, hold 64 M15 bars.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks.sweep_reclaim import detect, simulate

# Default only: argv parsed in main(), not captured at import.
EXPORT = Path.home() / "workspace/gs-mt5-export-20261211"


def load(tf: str) -> pd.DataFrame:
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M15", "H1"):
        raise ValueError(f"unknown timeframe {tf!r}")
    _hits = sorted(EXPORT.glob(f"mt5-{tf}-*.csv"))
    if len(_hits) != 1:
        # next(glob) silently measured whichever export the
        # filesystem listed first (scripts8b).
        raise ValueError(f"{tf}: {len(_hits)} export files")
    src = _hits[0]
    if src.is_symlink() or not _stat.S_ISREG(src.lstat().st_mode):
        raise ValueError(f"{tf}: not a regular export file")
    df = pd.read_csv(src, parse_dates=["time"])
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
    times = pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() + pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf])
            > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    if (not np.isfinite(vals).all() or (vals <= 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{tf}: impossible OHLC")
    # scripts9b: foreign-scale tape (EURUSD ~1.08, BTC ~90000)
    # in a gold file, bars of another timeframe wearing this
    # filename (spacing median/min), and a forming last bar
    # (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _steps = sorted(
        s / 60.0 for s in times.to_series().diff(
        ).dt.total_seconds().dropna())
    if (vals < 50).any() or (vals > 20000).any() or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{tf}: foreign-scale or wrong-spacing bars")
    df = df.assign(time=times.tz_localize(None))
    return df.reset_index(drop=True)



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

# Row basis stamping (unstamped-replay audit): every
# summary row names its audited spread + overlap basis.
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

def stats(rs) -> dict:

    _clean, _nf, _cen = _finite_rs(list(rs) if rs is not None else [])
    rs = np.asarray(_clean, dtype=float)
    if len(rs) == 0:
        return _basis({"n": 0, "nonfinite": _nf, "censored": _cen}, _FLAT, "cooldown_5_signal_suppression_v1", "population_once_subsets_inherit")
    gp, gl = rs[rs > 0].sum(), -rs[rs < 0].sum()
    half = len(rs) // 2
    return _basis({"n": len(rs), "nonfinite": _nf, "censored": _cen, "win": round(float((rs > 0).mean()), 3),
            "exp": round(float(rs.mean()), 3),
            "pf": round(float(gp / gl), 2) if gl > 0 else None,
            "total": round(float(rs.sum()), 1),
            "h1": round(float(rs[:half].mean()), 3) if half else None,
            "h2": round(float(rs[half:].mean()), 3)}, _FLAT, "cooldown_5_signal_suppression_v1", "population_once_subsets_inherit")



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


def main(argv=None) -> int:
    global EXPORT
    ap = _Parser(
        description="Sweep-reclaim replay [export_dir]",
        allow_abbrev=False)
    ap.add_argument("export_dir", nargs="?",
                    default=str(EXPORT))
    _parsed = ap.parse_args(_argv_guard(ap, argv)).export_dir
    if not str(_parsed).strip():
        print('export_dir must not be blank',
              file=sys.stderr)
        return 2
    EXPORT = Path(_parsed)
    m15, h1 = load("M15"), load("H1")
    if not len(m15) or not len(h1):
        print("INCONCLUSIVE: empty export frame")
        return 3
    out = {}
    for name, kw in [("his_defaults", {}),
                     ("no_bias", {"bias": False}),
                     ("target_1.5R", {"target_r": 1.5}),
                     ("strict_Aplus_only", {"min_score": 80}),
                     ("balanced_Aplus_A", {"min_score": 65})]:
        sigs = detect(m15, h1, **kw)
        rs = [simulate(m15, s) for s in sigs]
        out[name] = stats(rs)
        if name == "his_defaults":
            out["long"] = stats([r for s, r in zip(sigs, rs)
                                 if s.direction > 0])
            out["short"] = stats([r for s, r in zip(sigs, rs)
                                  if s.direction < 0])
            for g in ("A+", "A", "B"):
                out[f"grade_{g}"] = stats(
                    [r for s, r in zip(sigs, rs) if s.grade == g])
    print(json.dumps(out, indent=1, allow_nan=False))
    if not out["his_defaults"]["n"]:
        print("INCONCLUSIVE: no sweep-reclaim signals")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
