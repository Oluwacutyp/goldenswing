"""Re-measure every m1_bos hierarchy earner after the play5b
entry-mapping fix (entry = first M5 close at/after the M1 BOS
bar ends; the old mapping entered at the M5 bar that closed
BEFORE an intra-bar BOS — a stale fill).  All registered
hierarchy numbers were measured with the stale mapping in the
*_variants.py scripts, so they are re-measured here through the
live playbook classes themselves on the real MT5 export:
full history (scan tail widened), $0.24 spread, stop-first
simulate, target/stop from the candidate, non-overlap per
playbook (active_until in candidates), halves by trade order.
Wire rule unchanged: expectancy > 0, both halves > 0, n >= 30.
Open-at-end candidates are counted, never graded.

Usage: remeasure_m1bos.py <export_dir> [name ...]
Prints one JSON object per playbook.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext

TFS = ("M1", "M5", "M15", "H1", "H4", "D1")


def summarize(rs):
    # Non-finite/junk R used to be silently dropped: n shrank and
    # the wire rule could pass on a censored sample.
    clean, invalid = [], 0
    for r in rs:
        if isinstance(r, bool) or not isinstance(r, (int, float)) \
                or not math.isfinite(float(r)):
            invalid += 1
        else:
            clean.append(float(r))
    rs = clean
    n = len(rs)
    if not n:
        return {"n": 0, "exp": None, "pf": None, "half1": None,
                "half2": None, "win": None, "wire": False,
                "invalid": invalid}
    half = n // 2
    h1 = sum(rs[:half]) / half if half else None
    h2 = sum(rs[half:]) / (n - half)
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    exp = sum(rs) / n
    return {
        "n": n, "exp": round(exp, 4),
        "pf": round(gains / losses, 3) if losses > 0 else None,
        "half1": None if h1 is None else round(h1, 4),
        "half2": round(h2, 4),
        "win": round(sum(r > 0 for r in rs) / n, 3),
        "wire": bool(exp > 0 and h1 is not None and h1 > 0
                     and h2 > 0 and n >= 30 and not invalid),
        "invalid": invalid,
    }


def load_frames(export_dir):
    frames = {}
    for tf in TFS:
        hits = sorted(Path(export_dir).glob(f"mt5-{tf}-*.csv"))
        if not hits:
            raise FileNotFoundError(f"no mt5-{tf} csv in {export_dir}")
        df = pd.read_csv(hits[-1], parse_dates=["time"])
        df = df[["time", "open", "high", "low", "close",
                 "volume"]]
        # the export repeats month-boundary bars verbatim;
        # exact duplicates only, divergent prints stay (and
        # _norm then refuses the frame, honestly)
        df = df.drop_duplicates().reset_index(drop=True)
        # Corrupt bars must refuse here, not flow into candidates:
        # NaN OHLC, impossible prints, duplicate/divergent times,
        # or unsorted time all fabricate the remeasure.
        if not len(df):
            raise ValueError(f"{tf}: empty frame in {hits[-1]}")
        if df["time"].isna().any() \
                or df["time"].duplicated().any() \
                or not df["time"].is_monotonic_increasing:
            raise ValueError(
                f"{tf}: times not strictly increasing in {hits[-1]}")
        for col in ("open", "high", "low", "close"):
            vals = pd.to_numeric(df[col], errors="coerce")
            if vals.isna().any() \
                    or not vals.map(math.isfinite).all() \
                    or (vals <= 0).any():
                raise ValueError(
                    f"{tf}: corrupt {col} in {hits[-1]}")
        if (df["high"] < df["low"]).any() \
                or (df["close"] > df["high"]).any() \
                or (df["close"] < df["low"]).any():
            raise ValueError(f"{tf}: impossible OHLC in {hits[-1]}")
        frames[tf] = df
    return frames


def measure(spec, frames, trigger=None):
    attrs = {"_scan_tail": {}}
    if trigger:
        attrs["trigger_kind"] = trigger
    cls = type("Wide" + spec.playbook_class.__name__,
               (spec.playbook_class,), attrs)
    pb = cls()
    pb.set_frames(m5_df=frames["M5"], h1_df=frames["H1"],
                  h4_df=frames["H4"], d1_df=frames["D1"],
                  m15_df=frames["M15"], m1_df=frames["M1"])
    m5 = frames["M5"]
    ctx = EngineContext(
        df=m5.set_index(pd.DatetimeIndex(m5["time"])),
        states=[], years=1.0, instrument="XAUUSD")
    cands = pb.candidates(ctx)
    graded = [c for c in cands
              if c.outcome.exit_reason != "open"]
    out = summarize([c.outcome.r_net for c in graded])
    out.update({
        "name": spec.name,
        "open": len(cands) - len(graded),
        "registered": getattr(spec.playbook_class, "measured", ""),
        "first": (str(m5["time"].iloc[graded[0].entry_index])
                  if graded else None),
        "last": (str(m5["time"].iloc[graded[-1].entry_index])
                 if graded else None),
    })
    return out


def main(argv) -> int:
    if len(argv) < 2 or argv[1].startswith("-"):
        print("usage: remeasure_m1bos.py <export_dir> "
              "[--trigger=KIND] [name ...]", file=sys.stderr)
        return 2
    trigger = None
    rest = argv[2:]
    if rest and rest[0].startswith("--trigger="):
        trigger = rest[0].split("=", 1)[1]
        if not trigger or not all(
                c.isalnum() or c == "_" for c in trigger):
            print(f"junk --trigger={trigger!r}", file=sys.stderr)
            return 2
        rest = rest[1:]
    want = set(rest)
    eligible = {spec.name for spec in PLAYBOOK_REGISTRY
                if getattr(spec.playbook_class, "trigger_kind", "")
                == "m1_bos"}
    unknown = want - eligible
    if unknown:
        # Unknown names used to print nothing and exit 0.
        print(f"not m1_bos earners: {sorted(unknown)}",
              file=sys.stderr)
        return 2
    frames = load_frames(argv[1])
    measured = 0
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in eligible:
            continue
        if want and spec.name not in want:
            continue
        print(json.dumps(measure(spec, frames, trigger),
                         allow_nan=False), flush=True)
        measured += 1
    if not measured:
        print("INCONCLUSIVE: no m1_bos earners measured",
              file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
