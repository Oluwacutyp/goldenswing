"""OB vs breaker hold measurement — owner's claim, tested.

Owner read (2026-12-12): "Ob no dey hold / Breaker block holds
sha" — order blocks do not hold as support/resistance; breaker
blocks (failed OBs flipped) do.

DEFINITIONS FIXED BEFORE MEASURING (no definition shopping; every
variant below is reported, none selected post-hoc):

Primary — smc_reference (vendored pyvsmc, the repo's reference
SMC definitions): OB = last opposing candle within 10 bars before
an FVG or BOS/CHOCH impulse, zone = full candle range.  Breaker =
that OB closed through its far edge (bullish OB: close < zone
low), polarity flips.

Secondary — live census definitions (live/patterns.py), made
causal: OB = candle immediately before a displacement bar (body
> 1.5x mean body of prior 20 bars; the snapshot function averages
its whole 60-bar window including future bars, so the causal form
is the measurable one), zone = full range.  Two breaker variants:
(a) as coded in patterns.breaker_blocks — bullish OB "broken" by
a close ABOVE its top (same direction as the OB; note this is the
opposite polarity from standard SMC and from smc_reference);
(b) corrected polarity — close through the far edge.

TRADE CONSTRUCTION (identical for OB and breaker, both
definitions): after validation the zone must first DEPART —
a close >= 0.5 ATR beyond the zone edge in the trade direction —
then the FIRST RETURN touching the zone is the test.  Entry at
the near zone edge (limit fill on touch; gap-through fills at the
bar open).  Stop 0.25 ATR beyond the far edge.  Target 1.5R.
Max hold 64 bars, timeout exits at close.  Same-bar resolution
stop-first, entry bar included.  Return must occur within 500
bars of validation/failure or the zone is stale (counted,
excluded).  Spread $0.24/trade deducted in R (0.24 / risk).
Wilder ATR(14) via live/atr.py — the repo's one ruler.
"Hold" = 1.5R target reached before stop.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_gs_overlap_semantics",
    Path(__file__).with_name("overlap_semantics.py"))
_overlap = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_overlap)
stamp_overlap = _overlap.stamp_overlap

# Spread basis: every row stamped here charged the flat
# $0.24 (audited); stamp_overlap now names it per row.
_spec_sn = _ilu.spec_from_file_location(
    "_gs_spread_naming",
    Path(__file__).with_name("spread_naming.py"))
_sn = _ilu.module_from_spec(_spec_sn)
_spec_sn.loader.exec_module(_sn)


def stamp_overlap(row, scope, rule):
    return _sn.basis_named_row(
        row, _sn.FLAT_SPREAD_SOURCE, overlap=(rule, scope),
        charged=(0.24,))
overlap_fields = _overlap.overlap_fields

from goldenswing.live.atr import atr_series
from goldenswing.smc_reference.order_blocks import (
    detect_order_blocks,
)

SPREAD = 0.24
DEPART_ATR = 0.5
STOP_BUFFER_ATR = 0.25
TARGET_R = 1.5
MAX_HOLD = 64
STALE_BARS = 500
EXPORT = Path.home() / "workspace/gs-mt5-export-20261211"


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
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
                parser.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(f"unknown flag {tok}")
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



@dataclass
class Zone:
    direction: int          # trade direction the zone defends
    top: float
    bottom: float
    valid_from: int         # bar index the zone is known / flipped
    kind: str               # "ob" | "breaker"
    anchor: int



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
            # |R|>1e6 is corrupt; uncapped 1e308s overflowed
            # exp/PF to inf in the JSON report.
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

def simulate(o, h, l, c, atr, entry_bar, direction, entry, stop,
             target):
    """One zone test. Returns dict with outcome/R/MFE/MAE."""
    if (not _dir_ok(direction) or not _idx_ok(entry_bar, len(c))
            or _fin(entry) is None or _fin(stop) is None
            or _fin(target) is None):
        return None
    direction = int(direction)
    entry, stop, target = float(entry), float(stop), float(target)
    risk = (entry - stop) * direction
    if not risk > 0 or not _isfinite(risk) \
            or SPREAD / risk > 0.10 \
            or entry <= 0 or stop <= 0 or target <= 0 \
            or entry_bar >= len(c) - 1 \
            or (target - entry) * direction <= 0:
        # Epsilon risk booked r_net=-240000; negative prices and
        # last-bar entries minted R (scripts8b).  Friction cap
        # matches every other replay sim.
        return None
    try:
        _arrays = [np.asarray(x, dtype=float)
                   for x in (o, h, l, c)]
    except (TypeError, ValueError):
        return None
    if not all(np.isfinite(a).all() for a in _arrays):
        # NaN bars read as a timeout exit at a NaN close.
        return None
    _o, _h, _l, _c = _arrays
    if not (len(_o) == len(_h) == len(_l) == len(_c)
            and (_c > 0).all() and (_h >= _c).all()
            and (_l <= _c).all() and (_h >= _l).all()):
        return None  # impossible bars (scripts8b)
    _a = max(0, entry_bar - 1)
    if not (_l[_a:entry_bar + 1].min() - SPREAD <= entry
            <= _h[_a:entry_bar + 1].max() + SPREAD):
        return None  # stale fill never traded (scripts8b)
    mfe = mae = 0.0
    end = min(entry_bar + MAX_HOLD, len(c) - 1)
    outcome, exit_price, exit_bar = "timeout", c[end], end
    for i in range(entry_bar, end + 1):
        fav = (h[i] - entry) if direction > 0 else (entry - l[i])
        adv = (entry - l[i]) if direction > 0 else (h[i] - entry)
        mfe, mae = max(mfe, fav), max(mae, adv)
        stop_hit = l[i] <= stop if direction > 0 else h[i] >= stop
        tgt_hit = h[i] >= target if direction > 0 else l[i] <= target
        if stop_hit:  # stop-first, entry bar included
            outcome, exit_price, exit_bar = "stop", stop, i
            break
        if tgt_hit:
            outcome, exit_price, exit_bar = "target", target, i
            break
    r_gross = direction * (exit_price - entry) / risk
    _a = _fin(atr[entry_bar]) if _idx_ok(entry_bar, len(atr)) else None
    a = _a if _a is not None and _a > 0 else None
    return {
        "outcome": outcome, "exit_bar": int(exit_bar),
        "r_net": r_gross - SPREAD / risk,
        "mfe_r": mfe / risk, "mae_r": mae / risk,
        "mfe_atr": mfe / a if a else None,
        "mae_atr": mae / a if a else None,
        "risk_atr": risk / a if a else None,
    }


def zone_test(o, h, l, c, atr, zone: Zone):
    """Departure -> first return -> trade. None if never tested."""
    if not _dir_ok(zone.direction) or _fin(zone.top) is None \
            or _fin(zone.bottom) is None \
            or float(zone.top) < float(zone.bottom) \
            or type(zone.valid_from) is not int \
            or not 0 <= zone.valid_from < len(c) \
            or type(zone.kind) is not str \
            or zone.kind not in ("ob", "breaker"):
        return {"tested": False, "why": "forged_zone"}
    d, top, bottom = (int(zone.direction), float(zone.top),
                      float(zone.bottom))
    near = top if d > 0 else bottom      # edge price returns to
    far = bottom if d > 0 else top
    start = zone.valid_from + 1
    limit = min(start + STALE_BARS, len(c))
    departed = None
    for i in range(start, limit):
        if _fin(atr[i]) is None or atr[i] <= 0:
            continue
        if d * (c[i] - near) >= DEPART_ATR * atr[i]:
            departed = i
            break
        if d * (c[i] - far) < 0:        # closed through: dead
            return {"tested": False, "why": "closed_through_first"}
    if departed is None:
        return {"tested": False, "why": "never_departed"}
    for i in range(departed + 1, limit):
        touched = l[i] <= near if d > 0 else h[i] >= near
        if not touched:
            continue
        entry = near
        if d > 0 and o[i] < near:
            entry = o[i]                 # gapped into/through zone
        if d < 0 and o[i] > near:
            entry = o[i]
        stop = far - d * STOP_BUFFER_ATR * atr[i]
        if d * (entry - stop) <= 0:
            return {"tested": False, "why": "entry_beyond_stop"}
        target = entry + d * TARGET_R * abs(entry - stop)
        sim = simulate(o, h, l, c, atr, i, d, entry, stop, target)
        if sim is None:
            return {"tested": False, "why": "zero_risk"}
        return {"tested": True, "entry_bar": i, "direction": d,
                **sim}
    return {"tested": False, "why": "never_returned"}


def smc_zones(o, h, l, c):
    """OB + breaker zones under smc_reference definitions."""
    res = detect_order_blocks(o, h, l, c, compute_mitigation=True)
    obs, breakers = [], []
    for a in range(len(c)):
        bull, bear = bool(res.bullish_ob[a]), bool(res.bearish_ob[a])
        if bull == bear:                 # neither, or "both"
            continue
        d = 1 if bull else -1
        top, bottom = float(res.ob_high[a]), float(res.ob_low[a])
        v = int(res.validated_index[a])
        if v < 0 or v >= len(c) or not np.isfinite(top) \
                or not np.isfinite(bottom) or top < bottom:
            continue
        obs.append(Zone(d, top, bottom, v, "ob", a))
        if res.is_breaker[a]:
            _bi = int(res.breaker_index[a])
            if 0 <= _bi < len(c):
                breakers.append(Zone(-d, top, bottom, _bi,
                                     "breaker", a))
    return obs, breakers


def census_zones(o, h, l, c):
    """OB + breaker zones under live/patterns.py definitions
    (causal form). Returns (obs, breakers_as_coded,
    breakers_corrected)."""
    bodies = np.abs(c - o)
    obs, brk_coded, brk_corr = [], [], []
    for i in range(21, len(c) - 1):
        mean_body = bodies[i - 20:i].mean()
        if bodies[i] <= 1.5 * mean_body or bodies[i] <= 0:
            continue
        d = 1 if c[i] > o[i] else -1
        j = i - 1
        if (c[j] > o[j]) == (d > 0):
            continue
        top, bottom = float(h[j]), float(l[j])
        obs.append(Zone(d, top, bottom, i, "ob", j))
        # as coded: bullish broken by close above top (same dir)
        coded = np.where(c[i + 1:] > top)[0] if d > 0 else \
            np.where(c[i + 1:] < bottom)[0]
        if len(coded):
            brk_coded.append(Zone(-d, top, bottom,
                                  i + 1 + int(coded[0]),
                                  "breaker", j))
        corr = np.where(c[i + 1:] < bottom)[0] if d > 0 else \
            np.where(c[i + 1:] > top)[0]
        if len(corr):
            brk_corr.append(Zone(-d, top, bottom,
                                 i + 1 + int(corr[0]),
                                 "breaker", j))
    return obs, brk_coded, brk_corr


def _summarize_raw(rows, times):
    _seen, _uniq = set(), []
    for r in rows:
        if id(r) in _seen:
            continue
        _seen.add(id(r))
        _uniq.append(r)
    rows = _uniq
    tested = [r for r in rows if r.get("tested") is True
              and type(r.get("entry_bar")) is int
              and 0 <= r["entry_bar"] < len(times)
              and r.get("outcome") in ("target", "stop", "timeout")
              and _dir_ok(r.get("direction"))]
    out = {"formed": len(rows), "tested": len(tested),
           "untested_why": {}}
    for r in rows:
        if r not in tested:
            _why = r.get("why")
            _why = _why if type(_why) is str else "invalid_row"
            out["untested_why"][_why] = \
                out["untested_why"].get(_why, 0) + 1
    if not tested:
        return out
    _clean, _nf, _cen = _finite_rs([r.get("r_net") for r in tested])
    tested = [r for r in tested
              if _fin(r.get("r_net")) is not None
              and abs(float(r["r_net"])) <= 1e6]
    if not tested:
        out["nonfinite"] = _nf
        out["censored"] = _cen
        return out
    rs = np.array(_clean)
    mid = times[len(times) // 2]
    halves = {}
    for name, sel in (("h1", [r for r in tested
                              if times[r["entry_bar"]] < mid]),
                      ("h2", [r for r in tested
                              if times[r["entry_bar"]] >= mid])):
        hr = np.array([float(r["r_net"]) for r in sel])
        _exp = float(hr.mean()) if len(hr) else None
        halves[name] = {"n": len(sel),
                        "exp": _exp if _exp is not None
                        and _isfinite(_exp) else None}
    wins, losses = rs[rs > 0], rs[rs < 0]
    out.update({
        "nonfinite": _nf, "censored": _cen,
        "hold_pct": float(np.mean([r["outcome"] == "target"
                                   for r in tested])),
        "stop_pct": float(np.mean([r["outcome"] == "stop"
                                   for r in tested])),
        "timeout_pct": float(np.mean([r["outcome"] == "timeout"
                                      for r in tested])),
        "win_pct": float(np.mean(rs > 0)),
        "exp_r": float(rs.mean()),
        "pf": float(wins.sum() / -losses.sum()) if len(losses)
        and losses.sum() != 0 else None,
        "mfe_r": float(np.median([r["mfe_r"] for r in tested])),
        "mae_r": float(np.median([r["mae_r"] for r in tested])),
        "mfe_atr": (float(np.median(_finite_rs(
            [r.get("mfe_atr") for r in tested])[0]))
            if _finite_rs([r.get("mfe_atr") for r in tested])[0]
            else None),
        "mae_atr": (float(np.median(_finite_rs(
            [r.get("mae_atr") for r in tested])[0]))
            if _finite_rs([r.get("mae_atr") for r in tested])[0]
            else None),
        "risk_atr_med": (float(np.median(_finite_rs(
            [r.get("risk_atr") for r in tested])[0]))
            if _finite_rs([r.get("risk_atr") for r in tested])[0]
            else None),
        "halves": halves,
        "by_dir": {
            str(d): {
                "n": len([r for r in tested
                          if r["direction"] == d]),
                "exp": (float(np.mean(
                    [float(r["r_net"]) for r in tested
                     if r["direction"] == d]))
                    if any(r["direction"] == d for r in tested)
                    else None),
                "hold": float(np.mean(
                    [r["outcome"] == "target" for r in tested
                     if r["direction"] == d]))
                if any(r["direction"] == d for r in tested)
                else None,
            } for d in (1, -1)},
    })
    return out



def summarize(rows, times):
    """Unspaced summary; halves/by_dir inherit the basis."""
    out = stamp_overlap(_summarize_raw(rows, times),
                        "all_candidates",
                        "unspaced_all_candidates_v1")
    for key in ("halves", "by_dir"):
        if isinstance(out.get(key), dict):
            out[key] = {
                k: stamp_overlap(
                    v, "population_once_subsets_inherit",
                    "unspaced_all_candidates_v1")
                if isinstance(v, dict) else v
                for k, v in out[key].items()}
    return out


def run_tf(tf):
    if type(tf) is not str or tf not in ("M15", "H1", "H4"):
        raise ValueError(f"unknown timeframe {tf!r}")
    _path = EXPORT / f"mt5-{tf}-20251201-20261211.csv"
    if _path.is_symlink() or (_path.exists()
                              and not _path.is_file()):
        raise ValueError(f"{_path}: symlinked/non-regular input")
    df = pd.read_csv(_path, parse_dates=["time"])
    _times = pd.DatetimeIndex(df["time"])
    if not len(df) or _times.has_duplicates \
            or not _times.is_monotonic_increasing:
        raise ValueError(f"{_path}: time not strictly increasing")
    for _col in ("open", "high", "low", "close"):
        _vals = df[_col].to_numpy(float)
        if not np.isfinite(_vals).all() or (_vals <= 0).any():
            raise ValueError(f"{_path}: corrupt {_col} values")
    if (df["high"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any():
        raise ValueError(f"{_path}: impossible OHLC")
    o, h, l, c = (df[k].to_numpy(float)
                  for k in ("open", "high", "low", "close"))
    atr = atr_series(h, l, c)
    times = df["time"].to_numpy()
    result = {"tf": tf, "bars": len(df),
              "from": str(df["time"].iloc[0]),
              "to": str(df["time"].iloc[-1])}
    smc_ob, smc_brk = smc_zones(o, h, l, c)
    cen_ob, cen_coded, cen_corr = census_zones(o, h, l, c)
    for name, zones in (("smc_ob", smc_ob),
                        ("smc_breaker", smc_brk),
                        ("census_ob", cen_ob),
                        ("census_breaker_as_coded", cen_coded),
                        ("census_breaker_corrected", cen_corr)):
        rows = [zone_test(o, h, l, c, atr, z) for z in zones]
        result[name] = summarize(rows, times)
        # Robustness 1: sequential non-overlapping subset (one
        # trade at a time) — overlapping zones are dependent.
        tested = sorted((r for r in rows if r.get("tested")),
                        key=lambda r: r["entry_bar"])
        seq, busy_until = [], -1
        for r in tested:
            if r["entry_bar"] > busy_until:
                seq.append(r)
                busy_until = r["exit_bar"]
        if seq:
            result[name]["nonoverlap"] = stamp_overlap({
                "n": len(seq),
                "exp": float(np.mean([r["r_net"] for r in seq])),
                "hold": float(np.mean(
                    [r["outcome"] == "target" for r in seq]))}, "per_subset_bucket", "sequential_exit_bar_v1")
    # Robustness 2: placebo — same zones shifted 3-6 ATR away
    # (width/direction/timing preserved, seed fixed).  If shifted
    # zones "hold" as well, the geometry, not the zone, is the
    # effect.
    rng = np.random.default_rng(20261212)
    for name, zones in (("smc_ob", smc_ob),
                        ("smc_breaker", smc_brk)):
        shifted = []
        for z in zones:
            a = atr[min(z.valid_from, len(c) - 1)]
            if a <= 0:
                continue
            off = rng.uniform(3, 6) * a * rng.choice([-1, 1])
            shifted.append(Zone(z.direction, z.top + off,
                                z.bottom + off, z.valid_from,
                                z.kind, z.anchor))
        rows = [zone_test(o, h, l, c, atr, z) for z in shifted]
        result[name + "_placebo"] = summarize(rows, times)
        # Placebo 2: same zone prices, timing shifted +200 bars.
        timed = [Zone(z.direction, z.top, z.bottom,
                      z.valid_from + 200, z.kind, z.anchor)
                 for z in zones if z.valid_from + 200 < len(c)]
        rows = [zone_test(o, h, l, c, atr, z) for z in timed]
        result[name + "_placebo_time"] = summarize(rows, times)
        # Placebo 3: direction flip on the real tested entries
        # (same entry bar/price/risk, opposite direction).
        real = [zone_test(o, h, l, c, atr, z) for z in zones]
        flips = []
        for z, r in zip(zones, real):
            if not r.get("tested"):
                continue
            i, d = r["entry_bar"], -z.direction
            near = z.top if z.direction > 0 else z.bottom
            entry = near
            if z.direction > 0 and o[i] < near:
                entry = o[i]
            if z.direction < 0 and o[i] > near:
                entry = o[i]
            risk = abs(entry - ((z.bottom if z.direction > 0
                                 else z.top)
                                - z.direction
                                * STOP_BUFFER_ATR * atr[i]))
            sim = simulate(o, h, l, c, atr, i, d, entry,
                           entry - d * risk,
                           entry + d * TARGET_R * risk)
            if sim:
                flips.append({"tested": True, "entry_bar": i,
                              "direction": d, **sim})
        result[name + "_flip"] = summarize(flips, times)
        # Matched market entry: same entry bar/direction/risk,
        # entry at the return bar's close instead of zone edge.
        mkt = []
        for z, r in zip(zones, real):
            if not r.get("tested"):
                continue
            i, d = r["entry_bar"], z.direction
            near = z.top if d > 0 else z.bottom
            entry_edge = near
            if d > 0 and o[i] < near:
                entry_edge = o[i]
            if d < 0 and o[i] > near:
                entry_edge = o[i]
            far = z.bottom if d > 0 else z.top
            risk = abs(entry_edge
                       - (far - d * STOP_BUFFER_ATR * atr[i]))
            entry = c[i]
            # market fill at close: evaluate from the NEXT bar
            sim = simulate(o, h, l, c, atr, i + 1, d, entry,
                           entry - d * risk,
                           entry + d * TARGET_R * risk)
            if sim:
                mkt.append({"tested": True, "entry_bar": i,
                            "direction": d, **sim})
        result[name + "_market_entry"] = summarize(mkt, times)
    return result



def _hostile_parse(parser, argv, guard=None):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile25): non-list argv crashed, guard/argparse
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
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
            _toks = guard(parser, argv) if guard else argv
            return parser.parse_args(_toks), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None) -> int:
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, argv, _argv_guard)
    if _code is not None:
        return _code
    dest = Path.home() / "workspace/gs-ob-breaker-verify/results.json"
    _refusal = _out_refusal(dest)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    out = [run_tf(tf) for tf in ("M15", "H1", "H4")]
    print(json.dumps(out, indent=1, default=str, allow_nan=False))
    _tested = sum(v.get("tested", 0) for row in out
                  if type(row) is dict
                  for v in row.values() if type(v) is dict)
    if not _tested:
        print("INCONCLUSIVE: zero tested zones — report not "
              "overwritten", file=sys.stderr)
        return 3
    _refusal = _out_refusal(dest)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, default=str, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
