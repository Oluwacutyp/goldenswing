"""Fib extension-target variants on the owner-method fib entries.

Reuses owner_method_replay.gen_triggers verbatim (entry construction
unchanged), filters kind=fib, keeps the population the original lane
simulated (simulate() not None), then swaps only the target.
Spread $0.24, point 0.001, Wilder ATR14 (M15), stop-first, timeout
96 M15 bars — all as the original lane.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
from owner_method_replay import gen_triggers, load, session

from goldenswing.live.atr import atr_series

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
from goldenswing.playbooks.fib_extension import (
    excursions,
    extension_target,
    impulse_leg,
    simulate_ladder,
    structural_target,
    variant_stats,
)
from goldenswing.playbooks.owner_method import simulate, swings

VARIANTS = ["control", "ext1272", "ext1618", "structural", "ladder"]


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
    m15, m5 = load("M15"), load("M5")
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    swing_list = swings(h, lo)

    trig, _bos = gen_triggers(m15, m5)
    fib = [t for t in trig if t.kind == "fib"]
    # Original population: triggers simulate() accepts, entry order.
    pop = [t for t in fib if simulate(m15, t) is not None]
    pop.sort(key=lambda t: t.index)
    print(f"fib triggers={len(fib)} population={len(pop)}", flush=True)
    if not pop:
        print("INCONCLUSIVE: no fib population to measure")
        return 3

    rows: dict[str, list[dict]] = {v: [] for v in VARIANTS}
    geo: dict[str, dict] = {}
    struct_available = []
    for t in pop:
        risk = abs(t.entry - t.stop)
        leg = impulse_leg(t)
        # zone consistency: lvl236 must match the recovered leg
        assert abs(t.zone[1] - (t.target - t.direction * 0.236 * leg)) \
            < 1e-6, (t.index, t.zone, leg)
        targets = {
            "control": t.target,
            "ext1272": extension_target(t, 1.272),
            "ext1618": extension_target(t, 1.618),
            "structural": structural_target(t, swing_list),
            # ladder blended target R = 50/50 of the two legs
            "ladder": 0.5 * t.target + 0.5 * extension_target(t, 1.618),
        }
        if targets["structural"] is not None:
            struct_available.append((t.index, t.direction))
        base = {"idx": t.index, "dir": t.direction,
                "time": str(m15["time"].iloc[t.index]),
                "session": session(m15["time"].iloc[t.index].hour),
                "risk_atr": risk / atr[t.index]}
        for v in VARIANTS:
            tgt = targets[v]
            if tgt is None:
                continue
            if v == "ladder":
                sim = simulate_ladder(h, lo, c, t,
                                      extension_target(t, 1.618),
                                      open_=o)
            else:
                sim = simulate(m15, replace(t, target=float(tgt)))
            if sim is None:
                continue
            mae, mfe = excursions(h, lo, t, sim["exit"])
            rows[v].append({
                **base, **sim, "mae_r": mae, "mfe_r": mfe,
                "tgt_r": abs(tgt - t.entry) / risk,
                "tgt_atr": abs(tgt - t.entry) / atr[t.index],
            })

    for v in VARIANTS:
        rs = rows[v]
        geo[v] = {
            "n": len(rs),
            "invalidation_ge_0.50atr_frac": round(float(np.mean(
                [x["risk_atr"] >= 0.50 for x in rs])), 3) if rs else None,
            "target_ge_1.00atr_frac": round(float(np.mean(
                [x["tgt_atr"] >= 1.00 for x in rs])), 3) if rs else None,
            "both_frac": round(float(np.mean(
                [(x["risk_atr"] >= 0.50) and (x["tgt_atr"] >= 1.00)
                 for x in rs])), 3) if rs else None,
            "median_risk_atr": round(float(np.median(
                [x["risk_atr"] for x in rs])), 3) if rs else None,
            "median_tgt_atr": round(float(np.median(
                [x["tgt_atr"] for x in rs])), 3) if rs else None,
        }

    def nonoverlap(rs):
        taken, until = [], -1
        for r in sorted(rs, key=lambda r: r["idx"]):
            if r["idx"] > until:
                taken.append(r)
                until = r["exit"]
        return variant_stats(taken)

    avail = set(struct_available)
    out = {
        "population": len(pop),
        "span": [str(m15["time"].iloc[pop[0].index]),
                 str(m15["time"].iloc[pop[-1].index])] if pop else [],
        "variants": {v: stamp_overlap(variant_stats(rows[v]), "per_subset_bucket", "unspaced_all_candidates_v1") for v in VARIANTS},
        "geometry_floor": geo,
        "structural_available": len(struct_available),
        "control_on_structural_subset": stamp_overlap(variant_stats(
            [r for r in rows["control"] if (r["idx"], r["dir"]) in avail]), "population_once_subsets_inherit", "unspaced_all_candidates_v1"),
        "nonoverlap": {v: stamp_overlap({k: nonoverlap(rows[v])[k]
                           for k in ["n", "win", "exp", "pf",
                                     "median_tgt_r"]}, "per_variant", "sequential_exit_bar_v1")
                       for v in VARIANTS},
        "ladder_legs_median_tgt_r": {
            "partial_at_extreme": round(float(np.median(
                [r["tgt_r"] for r in rows["control"]])), 3),
            "runner_1618": round(float(np.median(
                [r["tgt_r"] for r in rows["ext1618"]])), 3),
        },
    }
    print(json.dumps(out, indent=1, allow_nan=False))
    if args.out and not _write_report(args.out, json.dumps(
            out, indent=1, allow_nan=False)):
        print(f"--out {args.out} aliased — refusing")
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
