"""Replay: sweep-reclaim (tradewsamet) on the real MT5 export.

Usage: python scripts/sweep_reclaim_replay.py [export_dir]
Prints headline + ablations + grade splits as JSON.  Spread
$0.24/trade charged in R, stop-first, hold 64 M15 bars.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks.sweep_reclaim import detect, simulate

EXPORT = Path(sys.argv[1] if len(sys.argv) > 1
              else Path.home() / "workspace/gs-mt5-export-20261211")


def load(tf: str) -> pd.DataFrame:
    f = next(EXPORT.glob(f"mt5-{tf}-*.csv"))
    return pd.read_csv(f, parse_dates=["time"]).reset_index(drop=True)


def stats(rs) -> dict:
    rs = np.asarray(rs, dtype=float)
    if len(rs) == 0:
        return {"n": 0}
    gp, gl = rs[rs > 0].sum(), -rs[rs < 0].sum()
    half = len(rs) // 2
    return {"n": len(rs), "win": round(float((rs > 0).mean()), 3),
            "exp": round(float(rs.mean()), 3),
            "pf": round(float(gp / gl), 2) if gl > 0 else None,
            "total": round(float(rs.sum()), 1),
            "h1": round(float(rs[:half].mean()), 3) if half else None,
            "h2": round(float(rs[half:].mean()), 3)}


def main() -> None:
    m15, h1 = load("M15"), load("H1")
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
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
