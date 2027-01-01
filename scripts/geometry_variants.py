"""Geometry/friction floor variants (predeclared 2026-12-12).

Declared BEFORE measuring. Population: every registry playbook's
candidates on the real MT5 export, context+score gate only (the
geometry/friction floors are the variable), outcome r_net as the
candidate carries it, halves by order. Rows name the
candidate producer charge proven per population from the
precharged stamp; legacy rows unnamed: re-run, never relabel.

Variants (inv_floor, tgt_floor) in ATR units, tgt = NEAREST target
ahead: current (0.50,1.00), loose (0.40,0.80), tight-inv
(0.75,1.00), tight-tgt (0.50,1.50), tight-both (0.60,1.25).
Wire rule: a variant replaces current only if pooled expectancy
AND total R both beat current with both halves positive.
Also measured: inv_x / tgt_x buckets, friction-ratio buckets
(spread / broker stop), target-separation (min gap between
declared targets in R), first-vs-nearest target discrepancy.
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import stat
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for)

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
VARIANTS = {"current_0.50_1.00": (0.50, 1.00),
            "loose_0.40_0.80": (0.40, 0.80),
            "tight_inv_0.75_1.00": (0.75, 1.00),
            "tight_tgt_0.50_1.50": (0.50, 1.50),
            "tight_both_0.60_1.25": (0.60, 1.25)}
#: The predeclared table, frozen: a mutated/respelled/
#: duplicated variant id or loosened floor at runtime mints
#: no verdict — main refuses (geo6c).
_DECLARED_VARIANTS = dict(VARIANTS)



from math import isfinite as _isfinite


def _stored_seq(v, limit=1000000):
    """Stored items of a list/tuple (geo6c): a lying list
    subclass claimed expectancy rows over stored ones."""
    if isinstance(v, list):
        get, n = list.__getitem__, list.__len__(v)
    elif isinstance(v, tuple):
        get, n = tuple.__getitem__, tuple.__len__(v)
    else:
        return None
    return [get(v, i) for i in range(min(n, limit))]


def _fin(x):
    """Finite float or None; bool/str/Decimal/masked never
    coerced, subclasses read STORED (geo6c: a float subclass
    stored 0.6 claiming 9.9 passed every floor), exact
    Fraction is honest arithmetic."""
    if isinstance(x, bool):
        return None
    try:
        if isinstance(x, float):
            v = float.__float__(x)
        elif isinstance(x, int):
            v = float(int.__int__(x))
        elif type(x) is Fraction:
            v = x.numerator / x.denominator
        elif type(x) in (np.float16, np.float32, np.float64,
                         np.int8, np.int16, np.int32, np.int64,
                         np.uint8, np.uint16, np.uint32,
                         np.uint64):
            v = float(x.item())
        else:
            return None
    except Exception:  # noqa: BLE001 — overflow/hostile shape
        return None
    return v if _isfinite(v) else None


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    items = _stored_seq(rs) if rs is not None else []
    if items is None:
        try:
            items = list(rs)
        except Exception:  # noqa: BLE001 — unreadable stream
            return [], 1, 0
    for r in items:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _dir_ok(d):
    # Exact types only (geo6c): a class NAMED int64 with a
    # lying __int__ passed the type-name check.
    if isinstance(d, bool):
        return False
    if isinstance(d, int):
        return int.__int__(d) in (1, -1)
    return type(d) in (np.int32, np.int64) and int(d.item()) in (1, -1)


def _idx_ok(i, n):
    if isinstance(i, bool):
        return False
    if isinstance(i, int):
        v = int.__int__(i)
    elif type(i) in (np.int32, np.int64):
        v = int(i.item())
    else:
        return False
    return 0 <= v < n

def _summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen,
                "thin": True}
    h = len(rs) // 2
    # Thin samples are named, never minted as a verdict
    # (geo6c): n=1 expectancy is one trade, not evidence.
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,
            "thin": len(rs) < 30,
            "exp_r": round(float(np.mean(rs)), 4),
            "total_r": round(float(np.sum(rs)), 2),
            "h1": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2": round(float(np.mean(rs[h:])), 4) if h else None}



def _cand_summ(sel_rows):
    """_summ() row naming the candidate producer charge
    proven from the exact outcomes summarized."""
    rs = [r["r"] for r in sel_rows]
    return candidate_named_row(
        _summ(rs),
        candidate_outcomes_for(rs, [r["oc"] for r in sel_rows]), overlap=("candidate_pool_producer_spacing_v1", "per_subset_bucket"),
        pool_playbooks={pb: sum(1 for r in sel_rows if r["pb"] == pb)
                        for pb in {r["pb"] for r in sel_rows}})


def _select_rows(rows, inv_f, tgt_f=1.00):
    """Rows passing inv/tgt/friction floors.  None/NaN/inf in any
    of inv_x/tgt_x/fric FAILS the floor -- unknown geometry never
    passes a floor by absence.

    Geo6c: rows/dicts read stored, negative friction and
    absurd ATR multiples are corrupt (fric=-5 passed <=0.10),
    and floors below the declared measurement envelope
    (inv >= 0.30 invariant, tgt >= 0.80 loosest declared
    variant) select nothing — a mutated floor mints no pass."""
    inv_f, tgt_f = _fin(inv_f), _fin(tgt_f)
    if inv_f is None or tgt_f is None \
            or not 0.30 <= inv_f <= 10.0 \
            or not 0.80 <= tgt_f <= 10.0:
        return []
    items = _stored_seq(rows) if rows is not None else []
    if items is None:
        return []
    out = []
    for r in items:
        if not isinstance(r, dict):
            continue
        fields = dict(list(dict.items(r))[:64])
        inv_x, tgt_x, fric = (_fin(fields.get("inv_x")),
                              _fin(fields.get("tgt_x")),
                              _fin(fields.get("fric")))
        if inv_x is None or tgt_x is None or fric is None:
            continue
        if not (0.0 <= fric and inv_x <= 1000.0
                and tgt_x <= 1000.0):
            continue
        if inv_x >= inv_f and tgt_x >= tgt_f and fric <= 0.10:
            out.append(r)
    return out

def _out_refused(out: str) -> bool:
    """--out write-through guard, checked before compute:
    symlink file, symlinked parent, FIFO/device/directory,
    and HARDLINK (nlink>1: write_text truncates the victim
    sharing the inode) all refuse (geo6c)."""
    path = Path(out)
    try:
        if path.is_symlink():
            return True
        parent = path.parent
        if parent != Path(".") and parent.resolve() != \
                Path(os.path.abspath(parent)):
            return True
        st = path.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return not stat.S_ISREG(st.st_mode) or st.st_nlink > 1


def _write_out(out: str, text: str) -> bool:
    """Write via fd with O_NOFOLLOW and an nlink check on
    the OPEN file, so a swap between guard and write cannot
    redirect the truncation (geo6c TOCTOU)."""
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(out, flags, 0o644)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        os.ftruncate(fd, 0)
        os.write(fd, text.encode())
        return True
    finally:
        os.close(fd)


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



def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile22): non-list argv crashed, --help swallowed
    junk exit 0, argparse echoed unknown/secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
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
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--out", action=_OnceAction, default=None)
    args, _code = _hostile_parse(ap, argv)
    if args is None:
        return _code
    if args.out is not None and not args.out.strip():
        print("--out must not be blank")
        return 2
    if args.out and _out_refused(args.out):
        # Refuse before compute: write_text would follow the link
        # and overwrite the victim after a long measurement.
        print("--out is a symlink/hardlink/directory"
              " — refusing")
        return 2
    variants = dict(list(dict.items(VARIANTS))[:64]) \
        if isinstance(VARIANTS, dict) else {}
    if variants != _DECLARED_VARIANTS:
        print("variant table differs from predeclared — refusing")
        return 2
    raw = {tf: obd.load(tf) for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: df.set_index(pd.DatetimeIndex(df["time"]))
              for tf, df in raw.items()}
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    rows = []
    errors = {}
    seen_specs = set()
    for spec in PLAYBOOK_REGISTRY:
        if spec.name in seen_specs:
            continue  # duplicate registry id double-counts
        seen_specs.add(spec.name)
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
                            years=1.0, instrument="XAUUSD")
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001
            errors[spec.name] = f"{type(exc).__name__}: {exc}"[:120]
            continue
        for c in cands:
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            # Snapshot candidate scalars ONCE, strict stored
            # values (geo6c): flipping properties / lying
            # subclasses were validated sane and measured
            # inverted; string/bool scores never pass.
            base_score = _fin(c.base_score)
            threshold = _fin(pb.live_threshold)
            if not (ok_ctx and base_score is not None
                    and threshold is not None
                    and base_score >= threshold):
                continue
            entry_ref = _fin(sig.entry_ref)
            zone = _stored_seq(sig.entry_zone, 2) \
                if sig.entry_zone else None
            zone_vals = [_fin(z) for z in zone] if zone else []
            entry = entry_ref if entry_ref else (
                sum(zone_vals) / 2.0
                if len(zone_vals) == 2
                and all(z is not None for z in zone_vals)
                else 0.0)
            atr = _fin(sig.atr) or 0.0
            direction = sig.direction
            invalidation = _fin(sig.invalidation)
            if (_fin(entry) is None or not float(entry) > 0
                    or not atr > 0 or not _dir_ok(direction)
                    or invalidation is None):
                continue
            entry = float(entry)
            d = int(direction.item()) \
                if type(direction) in (np.int32, np.int64) \
                else int.__int__(direction)
            inv_x = (entry - invalidation) * d / atr
            raw_targets = _stored_seq(sig.targets) \
                if sig.targets else []
            tgts = [_fin(t) for t in raw_targets or []]
            tgts = [t for t in tgts if t is not None]
            ahead = sorted((t - entry) * d for t in tgts
                            if (t - entry) * d > 0)
            tgt_x = ahead[0] / atr if ahead else None
            first_x = ((tgts[0] - entry) * d / atr) if tgts else None
            stop = _fin(sig.broker_stop) or invalidation
            fric = (SPREAD / abs(entry - stop)
                    if entry != stop else None)
            risk = abs(entry - invalidation)
            gaps = ([(ahead[i + 1] - ahead[i]) / risk
                     for i in range(len(ahead) - 1)]
                    if risk > 0 and len(ahead) > 1 else [])
            r_net = c.r_net
            rows.append({"pb": spec.name,
                         "r": _fin(r_net)
                         if r_net is not None else None,
                         "inv_x": inv_x, "tgt_x": tgt_x,
                         "first_x": first_x, "fric": fric,
                         "min_gap_r": min(gaps) if gaps else None,
                         "oc": c.outcome})
        print(spec.name, len(rows), flush=True)
    out = {"population": len(rows), "errors": errors, "variants": {}}
    for name, (inv_f, tgt_f) in variants.items():
        out["variants"][name] = _cand_summ(
            _select_rows(rows, inv_f, tgt_f))
    base = _select_rows(rows, 0.50, 1.00)
    out["inv_buckets"] = {
        b: _cand_summ([r for r in rows
                  if lo <= r["inv_x"] < hi
                  and (r["tgt_x"] is None or r["tgt_x"] >= 1.00)])
        for b, lo, hi in [("<0.30", -9, 0.30), ("0.30-0.50", 0.30, 0.50),
                          ("0.50-0.75", 0.50, 0.75),
                          ("0.75-1.00", 0.75, 1.00), (">=1.00", 1.00, 99)]}
    out["tgt_buckets"] = {
        b: _cand_summ([r for r in rows if r["inv_x"] >= 0.50
                  and r["tgt_x"] is not None and lo <= r["tgt_x"] < hi])
        for b, lo, hi in [("<0.80", 0, 0.80), ("0.80-1.00", 0.80, 1.00),
                          ("1.00-1.50", 1.00, 1.50),
                          ("1.50-2.50", 1.50, 2.50), (">=2.50", 2.50, 99)]}
    out["fric_buckets"] = {
        b: _cand_summ([r for r in base if r["fric"] is not None
                  and lo <= r["fric"] < hi])
        for b, lo, hi in [("<=0.05", 0, 0.05), ("0.05-0.10", 0.05, 0.10),
                          ("0.10-0.20", 0.10, 0.20), (">0.20", 0.20, 99)]}
    out["separation"] = {
        "min_gap_lt_1r": _cand_summ([r for r in base
                                if r["min_gap_r"] is not None
                                and r["min_gap_r"] < 1.0]),
        "min_gap_ge_1r": _cand_summ([r for r in base
                                if r["min_gap_r"] is not None
                                and r["min_gap_r"] >= 1.0]),
        "single_target": _cand_summ([r for r in base
                                if r["min_gap_r"] is None])}
    disc = [r for r in rows if r["first_x"] is not None
            and r["tgt_x"] is not None
            and abs(r["first_x"] - r["tgt_x"]) > 1e-9]
    out["first_vs_nearest"] = {
        "discrepant": len(disc),
        "first_passes_nearest_fails": len(
            [r for r in disc if r["first_x"] >= 1.00 > r["tgt_x"]]),
        "by_pb": {}}
    for r in disc:
        out["first_vs_nearest"]["by_pb"][r["pb"]] = (
            out["first_vs_nearest"]["by_pb"].get(r["pb"], 0) + 1)
    text = json.dumps(out, indent=2, allow_nan=False)
    print(text)
    if args.out and not _write_out(args.out, text):
        print(f"--out {args.out} write refused")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
