"""Manual run of the post-Dec-11 fresh-data pipeline.

The live runner evaluates automatically as fresh blocks
accumulate (mt5_runner._forecast_fresh_gate_cycle); this is
the same evaluation by hand against an MT5 export directory,
for the day new data lands. Design is predeclared in
goldenswing/forecast/fresh_pipeline.py — this script only
loads frames and prints the verdict. It promotes nothing:
live_allowed in the output is the verdict, and the runner's
persisted state is what the evidence vote reads.

Usage: python scripts/forecast_fresh_pipeline.py \
    [--export DIR] [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.fresh_pipeline import evaluate_frames

EXPORT = Path("/home/hatch/workspace/gs-mt5-export-20261211")


def _check_frame(df, name):
    """Corrupt/shuffled/future OHLCV is not a forecast sample:
    sorting hid shuffles, NaN/high<low flowed into features.
    Bool/string columns coerced under to_numeric (True->1.0,
    "4000"->4000) and duplicate columns hid a second claim
    on the same bar field (intel6c)."""
    import math as _math
    from datetime import datetime, timedelta, timezone
    if type(df) is not pd.DataFrame \
            or df.columns.duplicated().any() \
            or any(type(c) is not str for c in df.columns) \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.hasnans or df.index.has_duplicates:
        raise ValueError(f"{name}: corrupt frame shape")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{name}: timestamps not increasing")
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError(f"{name}: future-stamped bars")
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            raise ValueError(f"{name}: missing {col}")
        if df[col].dtype.kind not in "fiu":
            raise ValueError(f"{name}: corrupt {col}")
        vals = df[col].astype(float)
        if vals.isna().any() or not vals.map(_math.isfinite).all():
            raise ValueError(f"{name}: corrupt {col}")
        df[col] = vals
    if "spread" in df.columns \
            and df["spread"].dtype.kind not in "fiu":
        raise ValueError(f"{name}: corrupt spread")
    if (df[["open", "high", "low", "close"]] <= 0).any().any() \
            or (df["volume"] < 0).any() \
            or (df["high"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{name}: impossible OHLCV")
    return df

def load_frames(export: Path) -> dict:
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        matches = sorted(export.glob(f"mt5-{tf}-*.csv"))
        if not matches:
            raise ValueError(f"no mt5-{tf}-*.csv in {export}")
        if len(matches) > 1:
            # Lexicographic-last silently measured whichever
            # export/backup sorted last — a stale window read
            # as the fresh one.
            raise ValueError(
                f"ambiguous {tf} export in {export}: "
                f"{[m.name for m in matches]}")
        import stat as _stat
        if matches[0].is_symlink() or any(
                a.is_symlink()
                for a in matches[0].absolute().parents) \
                or not _stat.S_ISREG(matches[0].lstat().st_mode) \
                or matches[0].lstat().st_nlink > 1:
            raise ValueError(f"{matches[0].name}: not a regular file")
        df = pd.read_csv(matches[0])
        if "time" not in df.columns \
                or df.columns.duplicated().any() \
                or any(type(c) is not str or "." in c
                       for c in df.columns) \
                or df["time"].dtype.kind in "fiu" \
                or df["time"].astype(str).str.fullmatch(
                    r"[+-]?\d+(\.\d+)?").all():
            raise ValueError(
                f"{matches[0].name}: no timestamp column")
        df["time"] = pd.to_datetime(df["time"], utc=True,
                                    errors="coerce")
        if df.empty or df["time"].isna().any():
            raise ValueError(f"{matches[0].name}: empty/NaT bars")
        if df["time"].duplicated().any():
            raise ValueError(
                f"{matches[0].name}: duplicate timestamps")
        df = df.set_index("time")
        df.index = pd.DatetimeIndex(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames[tf] = _check_frame(df, matches[0].name)
    return frames


def _json_safe(obj, _seen=None, _depth=0):
    """JSON-safe copy: non-finite floats become None, numpy
    scalars become plain, cycles/depth bombs become None
    instead of a RecursionError at write time."""
    if _depth > 50:
        return None
    if type(obj) is bool:
        return obj
    if type(obj) is int or (isinstance(obj, np.integer)
                            and type(obj).__module__ == "numpy"):
        return int(obj) if abs(int(obj)) <= 10 ** 15 else None
    if type(obj) is float or (isinstance(obj, np.floating)
                              and type(obj).__module__ == "numpy"):
        v = float(obj)
        return v if math.isfinite(v) else None
    if type(obj) is dict:
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        # Known report keys only (intel6c): an arbitrary
        # key string (a token) never reaches the file.
        _KEYS = {
            "fresh_start", "block_bars", "blocks_evaluated",
            "fresh_rows_graded", "variants", "live_variant",
            "live_allowed", "status", "expanding_all",
            "trend_matched", "vol_matched", "trend_vol_matched",
            "n_scored", "abstained", "fit_failures", "auc_up",
            "auc_dn", "ece_up", "ece_dn", "fired", "hit_rate",
            "base_up", "base_dn", "verdict", "blockers", "gates",
            "gate_set_version", "system", "detail", "measured",
            "out_of_sample", "calibration", "friction",
            "stability", "n_holdout", "horizon", "n", "ece",
            "n_signals", "n_refused", "refused_ratio", "chunks",
            "pooled_auc", "auc", "label", "fired_up", "fired_dn",
            "refused", "A_gate_window", "B_fresh", "B_expanding"}
        out = {k: _json_safe(v, _seen, _depth + 1)
               for k, v in obj.items()
               if type(k) is str and k in _KEYS}
        _seen.discard(id(obj))
        return out
    if type(obj) in (list, tuple):
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        out = [_json_safe(v, _seen, _depth + 1) for v in obj]
        _seen.discard(id(obj))
        return out
    if type(obj) is str:
        # Single-line, bounded: report strings are verdict
        # vocabulary, not a channel for injected records.
        return obj[:512] if obj.isprintable() else None
    return None


def _out_refused(out: Path, export: Path) -> bool:
    """True when --out would overwrite an input CSV —
    directly, via symlink, or via a hardlink alias whose
    resolved path looks innocent."""
    if out.is_dir() or out.is_symlink() \
            or any(a.is_symlink() for a in out.parents) \
            or (out.exists() and not out.is_file()):
        return True
    inputs = list(export.glob("mt5-*.csv")) \
        if export.is_dir() else []
    if out.resolve() in {p.resolve() for p in inputs}:
        return True
    if out.exists():
        if out.stat().st_nlink > 1:
            return True
        return any(p.exists() and os.path.samefile(out, p)
                   for p in inputs)
    return False


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate value flags: argparse last-wins silently
    overwrote the first stated destination (intel6c)."""
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    if _duplicate_flag(argv, ('--export', '--out')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap.add_argument("--export", type=Path, default=EXPORT)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.export.is_symlink() or any(
            a.is_symlink() for a in args.export.absolute().parents) \
            or not args.export.is_dir():
        print(f"--export {args.export} is not a directory",
              file=sys.stderr)
        return 2
    if args.out is not None and _out_refused(args.out,
                                             args.export):
        print("--out must not overwrite an input CSV "
              "(or be a symlink/hardlink alias)",
              file=sys.stderr)
        return 2
    try:
        # Cap at bars closed by now: future-dated export bars
        # must not mint fresh labels (intel6c).
        result = evaluate_frames(
            load_frames(args.export),
            now=pd.Timestamp.now(tz="UTC"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot evaluate export: {exc}", file=sys.stderr)
        return 2
    for name, v in result["variants"].items():
        print(f"[{name}] n={v['n_scored']} abstained="
              f"{v['abstained']} AUC up {v['auc_up']} dn "
              f"{v['auc_dn']} hit {v['hit_rate']} "
              f"live={v['verdict']['live_allowed']} "
              f"blockers={v['verdict']['blockers']}")
    print(f"blocks={result['blocks_evaluated']} "
          f"live_allowed={result['live_allowed']} "
          f"live_variant={result['live_variant']}")
    if not result.get("blocks_evaluated"):
        print("INCONCLUSIVE: zero fresh blocks evaluated — "
              "nothing was measured.")
        return 3
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        from goldenswing.forecast._guard import atomic_write_text
        atomic_write_text(
            args.out,
            json.dumps(_json_safe(result), indent=2,
                       allow_nan=False),
            refuse_parent_symlink=True)
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
