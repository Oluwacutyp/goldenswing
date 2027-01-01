"""Floor-aware producer selection replay (2026-12-12).

Geometry floor (execution/geometry_floor.py, measured, NOT
loosened here): invalidation >= 0.50xATR, first target >=
1.00xATR, fail-closed.  Strictness audit found floor massacres:
killzone_open 18/198, auction_value_acceptance 5/83,
auction_value_rejection 20/72, inversion 199/624, judas 11/42,
turtle 13/44 pass.

This replay, on the real MT5 export, (1) diagnoses WHY each
producer's geometry fails (inv_x / tgt_x distributions, fail
split), and (2) measures repair-at-production variants against
the current floor-passing subset: expectancy must not dilute
materially.  Variants:

- orig_all / orig_floor_pass: produced geometry as-is.
- inv_floor_exact: widen invalidation to exactly 0.50xATR
  (volatility stop), stop = inv -/+ 0.25ATR, target 1.5R_new
  (roster) / targets unchanged (auction).
- inv_struct: nearest confirmed swing (or playbook structural
  level) behind entry at >= 0.50xATR and <= 2.00xATR becomes
  the invalidation; abstain when none exists.
- tgt_select: first declared/structural target at >= 1.00xATR
  becomes the first target; abstain when none.
- inv_struct+tgt_select, inv_floor_exact+tgt_select: combined.
- Playbook shapes: kz opposite-edge / midpoint invalidation,
  turtle invalidation = sweep extreme (its stop already sits
  there), entry at retest close (killzone/inversion).

Exits: roster sleeves keep common discipline (invalidation
close first, then stop, stop wins same-bar target, 48-bar max
hold, unresolved dropped) with actual target R; auction keeps
simulate_signal_v2 with its default exit arm.  Spread $0.24
charged as 0.24/risk (auction: ExitConfig cost=0.24).
Halves split by entry bar at frame midpoint.

Usage: python scripts/floor_repair_replay.py [--out PATH]
"""
from __future__ import annotations

import argparse
import copy
import inspect
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.backtest.harness import ExitConfig, simulate_signal_v2
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.frame_identity import arrays_content_key, frame_content_key
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.common import confirmed_swings

SPREAD = 0.24
NAMES = ("killzone_open", "auction_value_acceptance",
         "auction_value_rejection", "inversion", "judas_swing",
         "turtle_soup")
AUCTION = ("auction_value_acceptance", "auction_value_rejection")
INV_FLOOR, TGT_FLOOR, BUFFER, TARGET_R = 0.50, 1.00, 0.25, 1.5
STRUCT_CAP_ATR = 2.00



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

def _indexed(df):
    return df.set_index(pd.DatetimeIndex(df["time"]))


def collect(frames, months):
    """Candidates for NAMES, threaded like strictness_replay."""
    # These six producers are frame-driven: candidates() reads
    # ctx.df only (verified in source), so no reader states.
    states = {"H1": [], "M15": []}
    out = {}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in NAMES:
            continue
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            params = inspect.signature(pb.set_frames).parameters
            kw = {}
            for tf in ("M5", "M15", "H1", "H4", "D1"):
                for key in (f"{tf.lower()}_df", tf.lower()):
                    if key in params:
                        kw[key] = frames[tf]
            pb.set_frames(**kw)
        clock = spec.native_tf
        if hasattr(pb, "set_formation") and spec.trigger_tf:
            clock = spec.trigger_tf
            if hasattr(pb, "set_formation_tf"):
                pb.set_formation_tf(clock)
            pb.set_formation(frames[spec.native_tf], spec.native_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames["H4"])
        ctx = EngineContext(df=frames[clock], states=states[clock],
                            years=months / 12.0, instrument="XAUUSD")
        cands = pb.candidates(ctx)
        out[spec.name] = (pb, clock, cands)
        print(spec.name, clock, len(cands), flush=True)
    return out


_SWING_CACHE = {}


def _swings(h, l, t):
    # Content identity: id(h) alone served a dead array's swings
    # to a recycled id, and l was not in the key at all.
    content = arrays_content_key(h, l)
    key = (content, t) if content is not None else None
    if key is None:
        return confirmed_swings(h, l, t - 3)
    if key not in _SWING_CACHE:
        if len(_SWING_CACHE) >= 64:
            _SWING_CACHE.clear()
        _SWING_CACHE[key] = confirmed_swings(h, l, t - 3)
    return _SWING_CACHE[key]


def levels_behind(h, l, entry, d, t):
    highs, lows = _swings(h, l, t)
    if d > 0:
        return sorted((p for _i, p in lows if p < entry), reverse=True)
    return sorted(p for _i, p in highs if p > entry)


def levels_ahead(h, l, entry, d, t):
    highs, lows = _swings(h, l, t)
    if d > 0:
        return sorted(p for _i, p in highs if p > entry)
    return sorted((p for _i, p in lows if p < entry), reverse=True)


def geom_of(cand):
    sig = cand.outcome.signal
    entry = sig.entry_ref or (
        sum(sig.entry_zone) / 2.0 if sig.entry_zone else 0.0)
    return {"entry": float(entry), "inv": float(sig.invalidation),
            "targets": [float(x) for x in sig.targets],
            "atr": float(sig.atr), "d": int(sig.direction),
            "t": int(sig.index)}


def stop_of(name, g):
    # Auction invalidation IS the stop (edge -/+ buffer); roster
    # stop sits BUFFER beyond the structural invalidation.
    if name in AUCTION:
        return g["inv"]
    return g["inv"] - g["d"] * BUFFER * g["atr"]


def variant_geoms(name, cand, frame):
    """{variant: geom or None(abstain)} for one candidate."""
    g = geom_of(cand)
    d, atr, entry = g["d"], g["atr"], g["entry"]
    ctx = cand.context or {}
    h, l, close = _arrays(frame)[1], _arrays(frame)[2], _arrays(frame)[3]
    inv_x = (entry - g["inv"]) * d / atr
    out = {"orig": dict(g)}

    def roster_target(inv):
        risk = (entry - (inv - d * BUFFER * atr)) * d
        return [entry + d * TARGET_R * risk]

    # -- invalidation repairs
    inv_exact = g["inv"] if inv_x >= INV_FLOOR else \
        entry - d * (INV_FLOOR + 1e-6) * atr
    ge = dict(g, inv=inv_exact)
    if name not in AUCTION:
        ge["targets"] = roster_target(inv_exact)
    out["inv_floor_exact"] = ge

    behind = levels_behind(h, l, entry, d, g["t"])
    extra = []
    if name == "killzone_open" and "pre_low" in ctx:
        opp = ctx["pre_low"] if d > 0 else ctx["pre_high"]
        extra = [opp, (ctx["pre_low"] + ctx["pre_high"]) / 2.0]
    if name in ("turtle_soup", "judas_swing") \
            and ctx.get("sweep_extreme") is not None:
        extra = [float(ctx["sweep_extreme"])]
    pool = sorted(set(behind + extra),
                  key=lambda p: (entry - p) * d)
    def struct_at(cap):
        if inv_x >= INV_FLOOR:
            return dict(g)
        for p in pool:
            dist = (entry - p) * d / atr
            if INV_FLOOR <= dist <= cap:
                gs = dict(g, inv=float(p))
                if name not in AUCTION:
                    gs["targets"] = roster_target(float(p))
                return gs
        return None

    out["inv_struct"] = struct_at(STRUCT_CAP_ATR)
    out["inv_struct_cap1"] = struct_at(1.00)
    out["inv_struct_cap15"] = struct_at(1.50)

    # -- target selection: declared targets first, then swings
    def tgt_select(base):
        ahead = [t for t in base["targets"]
                 if (t - entry) * d >= TGT_FLOOR * atr]
        if ahead:
            first = min(ahead, key=lambda t: (t - entry) * d)
            rest = [t for t in base["targets"] if t != first]
            return dict(base, targets=[first] + rest)
        swings = [p for p in levels_ahead(h, l, entry, d, g["t"])
                  if (p - entry) * d >= TGT_FLOOR * atr]
        if swings:
            first = min(swings, key=lambda t: (t - entry) * d)
            return dict(base, targets=[float(first)]
                        + list(base["targets"]))
        return None

    out["tgt_select"] = tgt_select(dict(g))
    out["inv_floor_exact+tgt_select"] = tgt_select(dict(ge))
    out["inv_struct+tgt_select"] = (
        tgt_select(dict(out["inv_struct"]))
        if out["inv_struct"] is not None else None)

    # -- playbook-specific shapes
    if name == "killzone_open" and "pre_low" in ctx:
        for label, lvl in (
                ("kz_inv_opposite",
                 ctx["pre_low"] if d > 0 else ctx["pre_high"]),
                ("kz_inv_midpoint",
                 (ctx["pre_low"] + ctx["pre_high"]) / 2.0)):
            if (entry - lvl) * d > 0:
                out[label] = dict(g, inv=float(lvl),
                                  targets=roster_target(float(lvl)))
            else:
                out[label] = None
    if name == "turtle_soup" and ctx.get("sweep_extreme") is not None:
        # Invalidation relabel only: stop/target already anchored
        # to the sweep extreme; exit on close through it.
        out["turtle_inv_sweep"] = dict(
            g, inv=float(ctx["sweep_extreme"]))
    if name in ("killzone_open", "inversion"):
        e2 = float(close[g["t"]])
        if (e2 - g["inv"]) * d > 0:
            risk = (e2 - stop_of(name, g)) * d
            out["entry_close"] = dict(
                g, entry=e2,
                targets=[e2 + d * TARGET_R * risk])
        else:
            out["entry_close"] = None
    return out


_ARR_CACHE = {}


def _arrays(frame):
    # Content identity, never id(frame): a recycled id must not
    # inherit a dead frame's arrays.
    key = frame_content_key(
        frame, columns=("open", "high", "low", "close"))
    if key is None:
        return tuple(frame[k].to_numpy(float, copy=True)
                     for k in ("open", "high", "low", "close"))
    if key not in _ARR_CACHE:
        if len(_ARR_CACHE) >= 64:
            _ARR_CACHE.clear()
        _ARR_CACHE[key] = tuple(
            frame[k].to_numpy(float, copy=True)
            for k in ("open", "high", "low", "close"))
    return _ARR_CACHE[key]


def sim_roster(frame, g):
    _o, h, l, c = _arrays(frame)
    d, entry, inv = g["d"], g["entry"], g["inv"]
    if (not _dir_ok(d) or _fin(entry) is None or _fin(inv) is None
            or _fin(g.get("atr")) is None or not float(g["atr"]) > 0
            or not _idx_ok(g.get("t"), len(c))):
        return None
    d, entry, inv = int(d), float(entry), float(inv)
    stop = inv - d * BUFFER * float(g["atr"])
    target = g["targets"][0] if g["targets"] else None
    if _fin(target) is None:
        return None
    target = float(target)
    risk = (entry - stop) * d
    if not risk > 0 or (target - entry) * d <= 0 \
            or entry <= 0 or inv <= 0 or target <= 0 \
            or (entry - inv) * d <= 0 or SPREAD / risk > 0.10 \
            or g["t"] >= len(c) - 1:
        # Stale/negative fills and epsilon risk minted R; the
        # roster sim had no friction cap (scripts8b).
        return None
    if not (np.isfinite(h).all() and np.isfinite(l).all()
            and np.isfinite(c).all() and (c > 0).all()
            and (h >= c).all() and (l <= c).all()
            and (h >= l).all()):
        return None  # NaN/impossible bars (scripts8b)
    for k in range(g["t"] + 1, min(g["t"] + 49, len(c))):
        if (d == 1 and c[k] < inv) or (d == -1 and c[k] > inv):
            return d * (c[k] - entry) / risk - SPREAD / risk
        if (d == 1 and l[k] <= stop) or (d == -1 and h[k] >= stop):
            return -1.0 - SPREAD / risk
        if (d == 1 and h[k] >= target) or \
                (d == -1 and l[k] <= target):
            return d * (target - entry) / risk - SPREAD / risk
    return None


def sim_auction(pb, frame, cand, g):
    sig = copy.copy(cand.outcome.signal)
    sig.invalidation = g["inv"]
    sig.targets = list(g["targets"])
    mode = getattr(pb, "default_exit_mode", "control")
    exits = ExitConfig(cost=SPREAD,
                       nina_ladder=(mode == "ladder"))
    oc = simulate_signal_v2(frame, sig, exits=exits)
    return None if oc is None else float(oc.r_net)



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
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
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

def summarize(rs, source=None):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return _basis({"n": 0, "nonfinite": _nf,
                       "censored": _cen, "exp": None,
                       "pf": None, "total_r": 0.0},
                      source or _FLAT,
                      "unspaced_all_candidates_v1",
                      "population_once_subsets_inherit")
    wins = sum(r for r in rs if r > 0)
    losses = abs(sum(r for r in rs if r < 0))
    return _basis({"n": len(rs), "nonfinite": _nf,
                   "censored": _cen,
                   "exp": round(float(np.mean(rs)), 3),
                   "pf": round(wins / losses, 2)
                   if losses else None,
                   "total_r": round(float(sum(rs)), 1)},
                  source or _FLAT,
                  "unspaced_all_candidates_v1",
                  "population_once_subsets_inherit")


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional/type
    echo and bare parse_args()/duplicate-only guard
    (hostile20)."""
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


def main(argv=None) -> int:
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--out", action=_OnceAction, default=None)
    args = ap.parse_args(_argv_guard(ap, argv))
    if args.out is not None and not args.out.strip():
        # Explicit blank --out silently meant "no report".
        print("--out must not be blank", file=sys.stderr)
        return 2
    if args.out and (Path(args.out).is_symlink()
                     or (Path(args.out).exists() and not Path(args.out).is_file())):
        # Refuse before compute: write_text would follow the link
        # and overwrite the victim after a long measurement.
        print(f"--out {args.out} is a symlink/directory — refusing")
        return 2
    raw = {tf: obd.load(tf) for tf in ("M15", "H1", "H4")}
    span_days = (raw["H1"]["time"].iloc[-1]
                 - raw["H1"]["time"].iloc[0]).days
    months = span_days / 30.44
    frames = {tf: _indexed(df) for tf, df in raw.items()}
    collected = collect(frames, months)
    result = {"span": [str(raw["H1"]["time"].iloc[0]),
                       str(raw["H1"]["time"].iloc[-1])],
              "months": round(months, 2), "spread": SPREAD,
              "floor": {"inv_atr": INV_FLOOR, "tgt_atr": TGT_FLOOR},
              "playbooks": {}}
    for name in NAMES:
        pb, clock, cands = collected[name]
        frame = frames[clock]
        mid = len(frame) // 2
        diag_inv, diag_tgt, atrs = [], [], []
        fail = {"inv_only": 0, "tgt_only": 0, "both": 0, "pass": 0}
        per_variant = {}
        for cand in cands:
            g0 = geom_of(cand)
            d, atr = g0["d"], g0["atr"]
            inv_x = (g0["entry"] - g0["inv"]) * d / atr
            tgt_x = ((g0["targets"][0] - g0["entry"]) * d / atr
                     if g0["targets"] else None)
            diag_inv.append(inv_x)
            if tgt_x is not None:
                diag_tgt.append(tgt_x)
            atrs.append(atr)
            bad_inv = inv_x < INV_FLOOR
            bad_tgt = tgt_x is None or tgt_x < TGT_FLOOR
            fail["both" if bad_inv and bad_tgt else
                 "inv_only" if bad_inv else
                 "tgt_only" if bad_tgt else "pass"] += 1
            orig_pass = not bad_inv and not bad_tgt
            for vname, g in variant_geoms(name, cand, frame).items():
                slot = per_variant.setdefault(
                    vname, {"produced": 0, "floor_pass": 0,
                            "rs": [], "h1": [], "h2": [],
                            "rs_repaired_only": [],
                            "unresolved": 0, "inv_x": []})
                if g is None:
                    continue
                slot["produced"] += 1
                geo = assess_geometry(
                    entry=g["entry"], invalidation=g["inv"],
                    targets=g["targets"], direction=g["d"],
                    atr=g["atr"])
                if geo.refused:
                    continue
                slot["floor_pass"] += 1
                slot["inv_x"].append(
                    (g["entry"] - g["inv"]) * g["d"] / g["atr"])
                r = (sim_auction(pb, frame, cand, g)
                     if name in AUCTION else sim_roster(frame, g))
                if r is None:
                    slot["unresolved"] += 1
                    continue
                slot["rs"].append(r)
                if not orig_pass:
                    slot["rs_repaired_only"].append(r)
                slot["h1" if g["t"] < mid else "h2"].append(r)
        # orig_all: every produced candidate traded (no floor)
        rs_all, h1, h2 = [], [], []
        for cand in cands:
            g = geom_of(cand)
            r = (sim_auction(pb, frame, cand, g)
                 if name in AUCTION else sim_roster(frame, g))
            if r is None:
                continue
            rs_all.append(r)
            (h1 if g["t"] < mid else h2).append(r)
        # Auction re-sim charges ExitConfig(cost=0.24)
        # through v2: banked-scaled to $0.36, not flat.
        _src = ("flat_cost_024_v2_banked_scaled_up_to_036"
                if name in AUCTION else _FLAT)
        variants = {"orig_all": {"all": summarize(rs_all, _src),
                                 "h1": summarize(h1, _src),
                                 "h2": summarize(h2, _src)}}
        for vname, slot in per_variant.items():
            label = "orig_floor_pass" if vname == "orig" else vname
            variants[label] = {
                "produced": slot["produced"],
                "floor_pass": slot["floor_pass"],
                "unresolved": slot["unresolved"],
                "median_inv_x": (round(float(np.median(
                    slot["inv_x"])), 3) if slot["inv_x"] else None),
                "all": summarize(slot["rs"], _src),
                "repaired_only": summarize(
                    slot["rs_repaired_only"], _src),
                "h1": summarize(slot["h1"], _src),
                "h2": summarize(slot["h2"], _src)}
        pct = lambda xs, q: round(float(np.percentile(xs, q)), 3) \
            if xs else None
        result["playbooks"][name] = {
            "clock": clock, "candidates": len(cands),
            "diagnosis": {
                "inv_x_p10_med_p90": [pct(diag_inv, 10),
                                      pct(diag_inv, 50),
                                      pct(diag_inv, 90)],
                "tgt_x_p10_med_p90": [pct(diag_tgt, 10),
                                      pct(diag_tgt, 50),
                                      pct(diag_tgt, 90)],
                "atr_median": round(float(np.median(atrs)), 2)
                if atrs else None,
                "fail_split": fail},
            "variants": variants}
        print(name, json.dumps(result["playbooks"][name], allow_nan=False),
              flush=True)
    if args.out:
        if not _write_report(args.out, json.dumps(
                result, indent=1, allow_nan=False)):
            print(f"--out {args.out} aliased — refusing")
            return 2
        print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
