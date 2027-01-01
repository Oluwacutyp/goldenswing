"""Strictness/starvation audit replay (2026-12-12).

Owner observation: "Stricter explains why it never traded" — our
structure breaks are close-based and stricter than Deviant's
definition (his: BOS close beyond swing, wick doesn't count; ours
adds close >= swing + 0.1 ATR, body/wick >= 1.2, body direction,
BOS past BOTH reference and minor swing).  This replay answers
with numbers:

1. Candidate production per registered playbook per month on the
   real MT5 export, through each playbook's own producer.
2. Funnel attrition: candidates -> context -> live score ->
   geometry floor -> friction gate.
3. BOS strictness variants head-to-head in OB/breaker contexts
   (the sequenced midpoint systems), M15/H1/H4: strict-ours vs
   Deviant-close vs wick-tolerant vs no-displacement-gate.
   Frequency AND expectancy, halves, score>=4 subset.

Usage: python scripts/strictness_replay.py [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24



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


def production_and_funnel(frames, months):
    # States only where roster-family producers read them; M5/D1
    # natives are frame-driven producers (earners/QM) and get [].
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        t = time.time()
        states[tf] = MarketReader().read(frames[tf])
        print(f"states {tf}: {len(states[tf])} "
              f"({time.time() - t:.1f}s)", flush=True)
    rows = []
    for spec in PLAYBOOK_REGISTRY:
        t = time.time()
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            import inspect
            params = inspect.signature(pb.set_frames).parameters
            kw = {}
            for tf in ("M5", "M15", "H1", "H4", "D1"):
                for key in (f"{tf.lower()}_df", tf.lower()):
                    if key in params:
                        kw[key] = frames[tf]
            pb.set_frames(**kw)
        # Two-clock families: ctx.df is the TRIGGER frame and the
        # formation frame is threaded, mirroring the runner.
        clock = spec.native_tf
        if hasattr(pb, "set_formation") and spec.trigger_tf:
            clock = spec.trigger_tf
            if hasattr(pb, "set_formation_tf"):
                pb.set_formation_tf(clock)
            pb.set_formation(frames[spec.native_tf], spec.native_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames["H4"])
        ctx = EngineContext(df=frames[clock],
                            states=states[clock],
                            years=months / 12.0, instrument="XAUUSD")
        row = {"name": spec.name, "tf": spec.native_tf,
               "route": spec.route}
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001 - audit records it
            row["error"] = f"{type(exc).__name__}: {exc}"[:160]
            row = _basis(
                row,
                "producer_candidate_charge_not_proven_in_row",
                "producer_spacing_inherited_v1",
                "per_playbook")
            rows.append(row)
            print(row, flush=True)
            continue
        row["candidates"] = len(cands)
        row["per_month"] = round(len(cands) / months, 2)
        rs = [c.r_net for c in cands if c.r_net is not None]
        row["exp_r"] = round(float(np.mean(rs)), 3) if rs else None
        # Funnel stages (each counted on the full candidate set,
        # and cumulatively in live order).
        ctx_ok = score_ok = floor_ok = fric_ok = 0
        cum = 0
        for c in cands:
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            ok_score = c.base_score >= pb.live_threshold
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2.0 if sig.entry_zone else 0.0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            ok_floor = not geo.refused
            fric = assess_entry_friction(
                entry=entry, stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            ok_fric = not getattr(fric, "refused", False)
            ctx_ok += ok_ctx
            score_ok += ok_score
            floor_ok += ok_floor
            fric_ok += ok_fric
            cum += bool(ok_ctx and ok_score and ok_floor and ok_fric)
        row["funnel"] = {"context_ok": ctx_ok, "score_ok": score_ok,
                         "floor_ok": floor_ok, "friction_ok": fric_ok,
                         "all_gates": cum,
                         "all_gates_per_month": round(cum / months, 2)}
        row = _basis(
            row, "producer_candidate_charge_not_proven_in_row",
            "producer_spacing_inherited_v1", "per_playbook")
        row["secs"] = round(time.time() - t, 1)
        rows.append(row)
        print(f"{spec.name:32s} {spec.native_tf:4s} "
              f"cand={len(cands):5d} /mo={row['per_month']:7.2f} "
              f"exp={row['exp_r']} funnel={row['funnel']}",
              flush=True)
    return rows


def find_setups_variant(df, htf, variant):
    """OB formations under a BOS-strictness variant.

    Variants (formation bar i, direction d, last confirmed swing):
    - strict: displacement gate + close beyond swing+0.1ATR +
      body/wick>=1.2 (ours, multitf.detect_bos_msch_choch shape)
    - deviant: displacement gate + close beyond swing (his)
    - wick: displacement gate + wick beyond swing, close in
      direction anywhere (wick counts)
    - loose: NO displacement gate + close beyond swing
    Everything downstream (zone, evidence, midpoint entry, stop,
    2R/liquidity target via evaluate) is identical.
    """
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    times = df["time"].to_numpy()
    atr = obd.wilder_atr(df)
    highs, lows = obd.confirmed_swings(h, lo)
    hi_idx, hi_px = obd._swing_arrays(highs)
    lo_idx, lo_px = obd._swing_arrays(lows)
    bodies = np.abs(c - o)
    ht_times, ht_bias = obd.htf_bias_series(htf)
    setups = []
    for i in range(30, len(df) - 1):
        if atr[i] <= 0 or c[i] == o[i]:
            continue
        d = 1 if c[i] > o[i] else -1
        avg_body = float(np.mean(bodies[i - 20:i]))
        disp_gate = bodies[i] >= max(1.0 * atr[i], 1.5 * avg_body)
        if variant != "loose" and not disp_gate:
            continue
        swing = obd._last_swing_arr(hi_idx, hi_px, i - 1) if d > 0 \
            else obd._last_swing_arr(lo_idx, lo_px, i - 1)
        if swing is None:
            continue
        if variant == "strict":
            wick = (h[i] - max(o[i], c[i])) if d > 0 else \
                (min(o[i], c[i]) - lo[i])
            if bodies[i] / max(wick, 1e-9) < 1.2:
                continue
            broke = c[i] > swing[1] + 0.1 * atr[i] if d > 0 \
                else c[i] < swing[1] - 0.1 * atr[i]
        elif variant == "wick":
            broke = h[i] > swing[1] if d > 0 else lo[i] < swing[1]
        else:  # deviant / loose
            broke = c[i] > swing[1] if d > 0 else c[i] < swing[1]
        if not broke:
            continue
        j = None
        for k in range(i - 1, max(i - 6, -1), -1):
            if (c[k] > o[k]) != (d > 0):
                j = k
                break
        if j is None:
            continue
        top, bottom = float(h[j]), float(lo[j])
        disp = bodies[i] >= 1.5 * atr[i] and (
            c[i] > h[i - 1] if d > 0 else c[i] < lo[i - 1])
        break_dist = abs(c[i] - swing[1]) / atr[i]
        fvg = (lo[i + 1] > h[i - 1]) if d > 0 else \
            (h[i + 1] < lo[i - 1])
        sweep = False
        for k in range(max(j - 10, 0), j + 1):
            ref = obd._last_swing_arr(lo_idx, lo_px, k - 1) if d > 0 \
                else obd._last_swing_arr(hi_idx, hi_px, k - 1)
            if ref is None:
                continue
            if d > 0 and lo[k] < ref[1] and c[k] > ref[1]:
                sweep = True
            if d < 0 and h[k] > ref[1] and c[k] < ref[1]:
                sweep = True
        w = slice(max(i - 100, 0), i)
        rng_hi, rng_lo = float(np.max(h[w])), float(np.min(lo[w]))
        pos = ((top + bottom) / 2 - rng_lo) / max(rng_hi - rng_lo, 1e-9)
        setups.append({
            "kind": "ob", "direction": d, "top": top,
            "bottom": bottom, "mid": (top + bottom) / 2.0,
            "formed": i, "ob_bar": j, "atr": float(atr[i]),
            "pos": float(pos),
            "evidence": {
                "displacement": int(disp),
                "structure_break": int(break_dist >= 0.1),
                "fvg_left": int(fvg),
                "sweep_before": int(sweep),
                "location": int(pos < 0.5 if d > 0 else pos > 0.5),
                "htf_align": int(
                    obd._bias_at(ht_times, ht_bias, times[i]) == d),
            },
            "break_dist_atr": float(break_dist),
            "disp_body_atr": float(bodies[i] / atr[i]),
            "variant": variant,
        })
    return setups


def bos_variants(raw, months):
    out = {}
    for tf, htf_name in (("M15", "H1"), ("H1", "H4"), ("H4", "D1")):
        df, htf = raw[tf], raw[htf_name]
        out[tf] = {}
        for variant in ("strict", "deviant", "wick", "loose"):
            setups = find_setups_variant(df, htf, variant)
            breakers = obd.breaker_setups(df, setups)
            cell = {"setups": len(setups),
                    "setups_per_month": round(len(setups) / months, 1)}
            for kind, pool in (("ob", setups), ("breaker", breakers)):
                trades = obd.evaluate(df, pool, entry_mode="midpoint",
                                      rr=2.0,
                                      target_mode="liquidity_max")
                summ = obd.summarize(df, trades)
                cell[kind] = {
                    "all": _basis(summ["all"], _FLAT, "sequential_formed_after_exit_v1", "population_once_subsets_inherit"),
                    "h1": _basis(summ["h1"], _FLAT, "sequential_formed_after_exit_v1", "population_once_subsets_inherit"),
                    "h2": _basis(summ["h2"], _FLAT, "sequential_formed_after_exit_v1", "population_once_subsets_inherit"),
                    "score>=4": _basis(summ["score>=4"], _FLAT, "sequential_formed_after_exit_v1", "population_once_subsets_inherit"),
                    "trades_per_month": round(
                        summ["all"].get("n", 0) / months, 1),
                }
            out[tf][variant] = cell
            print(tf, variant, json.dumps(cell, allow_nan=False), flush=True)
    return out




def _out_refusal(out) -> str | None:
    """Why this report path must not be written, or None.

    Symlink (final or any ancestor), FIFO/device, and hardlink
    destinations all write through to a victim the operator
    never named (scripts7c).  Checked before compute AND again
    immediately before the write (TOCTOU flip)."""
    out = Path(out)
    absolute = out if out.is_absolute() else Path.cwd() / out
    if out.is_symlink() or any(p.is_symlink()
                               for p in absolute.parents):
        return f"--out {out} is a symlink or under a symlinked directory"
    if out.exists():
        if not out.is_file():
            return f"--out {out} exists and is not a regular file"
        if out.stat().st_nlink > 1:
            return f"--out {out} is a hardlink"
    return None


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    --help-plus-junk exit 0, unknown/positional echo and
    non-list/non-str crash in duplicate-only parse_args
    (hostile19)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) in (str, bytes):
        parser.error("argv must be a token list")
    else:
        try:
            tokens = list(argv)
        except TypeError:
            parser.error("argv must be a token list")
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
    if argv is not None and type(argv) not in (list, tuple):
        print('argv is not a list — refusing', file=sys.stderr)
        return 2
    if _duplicate_flag(argv, ('--out',)):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(_argv_guard(ap, argv))
    if args.out is not None and not args.out.strip():
        print("--out must not be blank", file=sys.stderr)
        return 2
    if args.out:
        # Refuse before compute: write_text would follow the link
        # and overwrite the victim after a long measurement.
        refusal = _out_refusal(args.out)
        if refusal is not None:
            print(refusal + " — refusing", file=sys.stderr)
            return 2
    raw = {tf: obd.load(tf)
           for tf in ("M5", "M15", "H1", "H4", "D1")}
    span_days = (raw["M15"]["time"].iloc[-1]
                 - raw["M15"]["time"].iloc[0]).days
    months = span_days / 30.44
    frames = {tf: _indexed(df) for tf, df in raw.items()}
    result = {
        "span": [str(raw["M15"]["time"].iloc[0]),
                 str(raw["M15"]["time"].iloc[-1])],
        "months": round(months, 2), "spread": SPREAD,
        "production_funnel": production_and_funnel(frames, months),
        "bos_variants": bos_variants(raw, months),
    }
    if args.out:
        refusal = _out_refusal(args.out)
        if refusal is not None:
            print(refusal + " — refusing", file=sys.stderr)
            return 2
        Path(args.out).write_text(json.dumps(result, indent=1,
                                             default=str, allow_nan=False), encoding="utf-8", newline="\n")
        print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
