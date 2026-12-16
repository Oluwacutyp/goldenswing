"""Replay owner method components 2+3 on the real export (gold).

Definitions are pre-declared in goldenswing/playbooks/owner_method.py.
Output: JSON tables to stdout / --out.  Spread $0.24, point 0.001.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.playbooks.owner_method import (
    asof_dir,
    confirmation_candle,
    direction_series,
    gen_triggers,
    key_level,
    session,
    simulate,
    stats,
)

EXP = Path.home() / "workspace/gs-mt5-export-20261211"


def load(tf: str) -> pd.DataFrame:
    df = pd.read_csv(EXP / f"mt5-{tf}-20251201-20261211.csv",
                     parse_dates=["time"])
    return df.sort_values("time").reset_index(drop=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.out and (Path(args.out).is_symlink()
                     or (Path(args.out).exists() and not Path(args.out).is_file())):
        # Refuse before compute: write_text would follow the link
        # and overwrite the victim after a long measurement.
        print(f"--out {args.out} is a symlink/directory — refusing")
        return 2
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")
    trig, bos_by_m15 = gen_triggers(m15, m5)
    d_h4 = asof_dir(h4, direction_series(h4), "H4", m15["time"])
    d_h1 = asof_dir(h1, direction_series(h1), "H1", m15["time"])
    d_m15 = direction_series(m15)
    at_key = key_level(h4, m15["time"], m15["close"].to_numpy(float))

    rows = []
    for t in trig:
        sim = simulate(m15, t)
        if sim is None:
            continue
        i = t.index
        # M5 structure: BOS in direction at trigger bar or prior 3
        # M15 bars (12 M5 bars), no opposite BOS after the latest one
        struct = False
        for k in range(i, max(-1, i - 4), -1):
            ev = bos_by_m15.get(k, [])
            if t.direction in ev:
                struct = True
                break
            if -t.direction in ev:
                break
        rows.append({
            **sim, "kind": t.kind, "dir": t.direction, "idx": i,
            "time": str(m15["time"].iloc[i]),
            "session": session(m15["time"].iloc[i].hour),
            "confirm": confirmation_candle(m15, i, t.direction),
            "struct": struct, "h4": int(d_h4[i]), "h1": int(d_h1[i]),
            "m15d": int(d_m15[i]), "key": bool(at_key[i]),
            "risk": abs(t.entry - t.stop),
            "tgt_r": abs(t.target - t.entry) / abs(t.entry - t.stop),
        })
    rows.sort(key=lambda x: x["idx"])

    def fw(r, name):
        d = r["dir"]
        if name == "none":
            return True
        if name == "h1_m15":      # direction from 1H+15m agreement
            return r["h1"] == d and r["m15d"] == d
        if name == "follow_h4":   # H4 direction + H1 agrees
            return r["h4"] == d and r["h1"] == d
        if name == "fade_h4":     # counter H4, H1+M15 with the fade
            return r["h4"] == -d and r["h1"] == d and r["m15d"] == d
        if name == "fade_h4_key":  # fade, except at key level follow H4
            if r["key"]:
                return r["h4"] == d and r["h1"] == d
            return r["h4"] == -d and r["h1"] == d and r["m15d"] == d
        if name == "all_align":
            return r["h4"] == d and r["h1"] == d and r["m15d"] == d
        raise ValueError(name)

    out: dict = {"triggers": len(rows),
                 "span": [rows[0]["time"], rows[-1]["time"]] if rows else []}
    kinds = ["fib", "break_retest", "fvg", "ifvg", "breaker"]
    out["by_kind_raw"] = {k: stats([r for r in rows if r["kind"] == k])
                          for k in kinds}
    out["framework_all_kinds"] = {
        f: stats([r for r in rows if fw(r, f)])
        for f in ["none", "h1_m15", "follow_h4", "fade_h4",
                  "fade_h4_key", "all_align"]}
    # confirmation + structure ablations under h1_m15 and fade_h4_key
    for f in ["none", "h1_m15", "fade_h4_key"]:
        base = [r for r in rows if fw(r, f)]
        out[f"ablation_{f}"] = {
            "base": stats(base),
            "confirm": stats([r for r in base if r["confirm"]]),
            "struct": stats([r for r in base if r["struct"]]),
            "both": stats([r for r in base
                           if r["confirm"] and r["struct"]]),
            "neither": stats([r for r in base
                              if not r["confirm"] and not r["struct"]]),
        }
    out["by_kind_h1m15_both"] = {
        k: stats([r for r in rows if r["kind"] == k
                  and fw(r, "h1_m15") and r["confirm"] and r["struct"]])
        for k in kinds}
    out["by_kind_fade_key_both"] = {
        k: stats([r for r in rows if r["kind"] == k
                  and fw(r, "fade_h4_key") and r["confirm"]
                  and r["struct"]]) for k in kinds}
    fib = [r for r in rows if r["kind"] == "fib"]
    out["fib_detail"] = {
        "raw": stats(fib),
        "sessions": {s: stats([r for r in fib if r["session"] == s])
                     for s in ["asia", "london", "overlap", "newyork"]},
        "median_tgt_r": round(float(np.median(
            [r["tgt_r"] for r in fib])), 2) if fib else None,
        "why": {w: sum(1 for r in fib if r["why"] == w)
                for w in ["target", "stop", "timeout"]},
    }
    def nonoverlap(rs):
        taken, until = [], -1
        for r in rs:
            if r["idx"] > until:
                taken.append(r); until = r["exit"]
        return stats(taken)
    out["nonoverlap"] = {
        f: nonoverlap([r for r in rows if fw(r, f)])
        for f in ["none", "h1_m15", "follow_h4", "fade_h4",
                  "fade_h4_key", "all_align"]}
    out["nonoverlap_h1m15_both"] = nonoverlap(
        [r for r in rows if fw(r, "h1_m15") and r["confirm"]
         and r["struct"]])
    out["nonoverlap_by_kind"] = {
        k: nonoverlap([r for r in rows if r["kind"] == k])
        for k in kinds}
    print(json.dumps(out, indent=1, allow_nan=False))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1, allow_nan=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
