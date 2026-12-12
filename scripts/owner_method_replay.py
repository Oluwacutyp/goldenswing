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

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.owner_method import (
    Trigger,
    bos_events,
    confirmation_candle,
    direction_series,
    fvg_zones,
    simulate,
    swings,
)

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
DUR = {"M5": 5, "M15": 15, "H1": 60, "H4": 240}


def load(tf: str) -> pd.DataFrame:
    df = pd.read_csv(EXP / f"mt5-{tf}-20251201-20261211.csv",
                     parse_dates=["time"])
    return df.sort_values("time").reset_index(drop=True)


def asof_dir(htf: pd.DataFrame, dirs: np.ndarray, tf: str,
             times: pd.Series) -> np.ndarray:
    """Direction of last HTF bar CLOSED by each M15 bar end."""
    end = (htf["time"] + pd.Timedelta(minutes=DUR[tf])).to_numpy()
    q = (times + pd.Timedelta(minutes=15)).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(times), dtype=int)
    ok = idx >= 0
    out[ok] = dirs[idx[ok]]
    return out


def key_level(h4: pd.DataFrame, times: pd.Series,
              price: np.ndarray) -> np.ndarray:
    """Price within 0.25xH4-ATR of a recent H4 swing or unfilled FVG."""
    h = h4["high"].to_numpy(float); lo = h4["low"].to_numpy(float)
    c = h4["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    fvgs = fvg_zones(h4)
    end = (h4["time"] + pd.Timedelta(minutes=240)).to_numpy()
    q = (times + pd.Timedelta(minutes=15)).to_numpy()
    out = np.zeros(len(times), dtype=bool)
    for n in range(len(times)):
        k = np.searchsorted(end, q[n], side="right") - 1
        if k < 0 or not np.isfinite(atr[k]) or atr[k] <= 0:
            continue
        tol = 0.25 * atr[k]
        levels = [p for (i, p, _) in sw if k - 60 <= i and i + 2 <= k]
        if any(abs(price[n] - p) <= tol for p in levels):
            out[n] = True
            continue
        for (i, d, zlo, zhi) in fvgs:
            if i > k or i < k - 60:
                continue
            seg = slice(i + 1, k + 1)
            filled = (lo[seg] <= zlo).any() if d > 0 else \
                (h[seg] >= zhi).any()
            if not filled and zlo - tol <= price[n] <= zhi + tol:
                out[n] = True
                break
    return out


def gen_triggers(m15: pd.DataFrame, m5: pd.DataFrame):
    h = m15["high"].to_numpy(float); lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float); o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    trig: list[Trigger] = []

    def add(kind, i, d, stop, target, zone=(0.0, 0.0)):
        if i < 210 or not np.isfinite(atr[i]) or atr[i] <= 0:
            return
        if abs(c[i] - stop) < 0.2 * atr[i]:
            return
        trig.append(Trigger(kind, i, d, float(c[i]), float(stop),
                            float(target), zone))

    # --- break and retest (20-bar swing level) ---
    sw = swings(h, lo)
    for (si, lvl, kind) in sw:
        d = kind  # break of swing high = long
        for j in range(si + 3, min(len(c), si + 40)):
            broke = c[j] > lvl if d > 0 else c[j] < lvl
            if not broke:
                continue
            for k in range(j + 1, min(len(c), j + 11)):
                touched = lo[k] <= lvl + 0.05 * atr[k] if d > 0 else \
                    h[k] >= lvl - 0.05 * atr[k]
                back = c[k] > lvl if d > 0 else c[k] < lvl
                if touched and back:
                    stop = (min(lo[j:k + 1]) - 0.1 * atr[k]) if d > 0 \
                        else (max(h[j:k + 1]) + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("break_retest", k, d, stop,
                        c[k] + d * 1.5 * risk, (lvl, lvl))
                    break
            break

    # --- FVG return / iFVG ---
    for (i, d, zlo, zhi) in fvg_zones(m15):
        state = "open"
        for k in range(i + 1, min(len(c), i + 41)):
            if state == "open":
                inside = lo[k] <= zhi and h[k] >= zlo
                violated = c[k] < zlo if d > 0 else c[k] > zhi
                if violated:
                    state = "inverse"
                    continue
                if inside and ((c[k] > zlo) if d > 0 else (c[k] < zhi)):
                    stop = (zlo - 0.1 * atr[k]) if d > 0 else \
                        (zhi + 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("fvg", k, d, stop, c[k] + d * 1.5 * risk,
                        (zlo, zhi))
                    break
            else:  # inverse FVG: retest flipped zone, trade violation dir
                nd = -d
                inside = lo[k] <= zhi and h[k] >= zlo
                back = c[k] < zhi if nd < 0 else c[k] > zlo
                if inside and back:
                    stop = (zhi + 0.1 * atr[k]) if nd < 0 else \
                        (zlo - 0.1 * atr[k])
                    risk = abs(c[k] - stop)
                    add("ifvg", k, nd, stop, c[k] + nd * 1.5 * risk,
                        (zlo, zhi))
                    break

    # --- breaker block: OB failed, retest flipped ---
    for i in range(210, len(c) - 45):
        disp = abs(c[i] - o[i]) >= 1.5 * atr[i] if np.isfinite(atr[i]) \
            else False
        if not disp:
            continue
        d = 1 if c[i] > o[i] else -1
        # OB = last opposite candle within prior 3 bars
        ob = None
        for j in range(i - 1, i - 4, -1):
            if (c[j] < o[j]) == (d > 0):
                ob = j
                break
        if ob is None:
            continue
        zlo, zhi = float(lo[ob]), float(h[ob])
        failed = None
        for k in range(i + 1, min(len(c), i + 41)):
            if (c[k] < zlo) if d > 0 else (c[k] > zhi):
                failed = k
                break
        if failed is None:
            continue
        nd = -d
        for k in range(failed + 1, min(len(c), failed + 21)):
            inside = lo[k] <= zhi and h[k] >= zlo
            back = c[k] < zhi if nd < 0 else c[k] > zlo
            if inside and back:
                stop = (zhi + 0.1 * atr[k]) if nd < 0 else \
                    (zlo - 0.1 * atr[k])
                risk = abs(c[k] - stop)
                add("breaker", k, nd, stop, c[k] + nd * 1.5 * risk,
                    (zlo, zhi))
                break

    # --- fib continuation (M5 BOS = continuation structure) ---
    m5_bos = bos_events(m5)
    m5_end = (m5["time"] + pd.Timedelta(minutes=5)).to_numpy()
    bos_by_m15: dict[int, list[int]] = {}
    m15_end = (m15["time"] + pd.Timedelta(minutes=15)).to_numpy()
    for (bi, bd) in m5_bos:
        k = int(np.searchsorted(m15_end, m5_end[bi], side="left"))
        if k < len(c):
            bos_by_m15.setdefault(k, []).append(bd)
    sw_sorted = sorted(sw)
    for a in range(len(sw_sorted)):
        for b in range(a + 1, min(len(sw_sorted), a + 4)):
            ia, pa, ka = sw_sorted[a]
            ib, pb, kb = sw_sorted[b]
            if ka == kb or ib - ia > 24 or ib < 210:
                continue
            d = 1 if kb > 0 else -1
            move = abs(pb - pa)
            if not np.isfinite(atr[ib]) or move < 3 * atr[ib]:
                continue
            lvl618 = pb - d * 0.618 * move
            lvl236 = pb - d * 0.236 * move
            retraced = False
            extreme = pb
            for k in range(ib + 3, min(len(c), ib + 49)):
                if (c[k] < lvl618) if d > 0 else (c[k] > lvl618):
                    break  # 61.8 broken: setup dead
                extreme = min(extreme, lo[k]) if d > 0 else \
                    max(extreme, h[k])
                if (lo[k] <= lvl236) if d > 0 else (h[k] >= lvl236):
                    retraced = True
                if retraced and d in bos_by_m15.get(k, []):
                    stop = (min(extreme, lvl618) - 0.1 * atr[k]) \
                        if d > 0 else \
                        (max(extreme, lvl618) + 0.1 * atr[k])
                    add("fib", k, d, stop, float(pb), (lvl618, lvl236))
                    break
    # dedupe same kind/bar/dir
    seen, out = set(), []
    for t in sorted(trig, key=lambda x: x.index):
        key = (t.kind, t.index, t.direction)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out, bos_by_m15


def stats(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    r = np.array([x["r"] for x in rows])
    wins, losses = r[r > 0], r[r < 0]
    half = len(rows) // 2
    return {
        "n": len(rows), "win": round(float((r > 0).mean()), 3),
        "exp": round(float(r.mean()), 3),
        "pf": round(float(wins.sum() / abs(losses.sum())), 2)
        if len(losses) else None,
        "total_r": round(float(r.sum()), 1),
        "h1_exp": round(float(np.mean([x["r"] for x in rows[:half]])), 3)
        if half else None,
        "h2_exp": round(float(np.mean([x["r"] for x in rows[half:]])), 3),
    }


def session(hour: int) -> str:
    return ("asia" if hour < 7 else "london" if hour < 12 else
            "overlap" if hour < 16 else "newyork" if hour < 21 else "off")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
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
    print(json.dumps(out, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
