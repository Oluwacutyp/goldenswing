"""Rescued-population expectancy for the funnel seam lane.

On the real MT5 export (ob_definitions.load, $0.24 spread in the
candidate outcomes' cost model), for the playbooks the seam
replay saw refused at the desk / r_floor, measure candidate
expectancy (r_net, halves) split by:
- all gate-passing candidates (context+score+geometry+friction,
  the strictness funnel definition);
- first-target R < 1.50 (the r_floor-refused shape) vs >= 1.50,
  net of half-spread on entry and target distance.

Usage: python scripts/funnel_seam_expectancy.py [--out PATH]
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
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
NAMES = {"owner_shape", "sweep_reversal", "v_reversal",
         "retracement_trap", "inversion", "fvg_limit"}


def _indexed(df):
    return df.set_index(pd.DatetimeIndex(df["time"]))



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


# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)
_PRODUCER = "producer_candidate_charge_not_proven_in_row"


def _summ(rs):
    return _sn_basis.basis_named_row(
        _summ_raw(rs), _PRODUCER,
        overlap=("producer_spacing_inherited_v1",
                 "per_playbook"))


def _summ_raw(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h = len(rs) // 2
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen, "exp_r": round(float(np.mean(rs)), 4),
            "total_r": round(float(np.sum(rs)), 2),
            "h1_exp": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2_exp": round(float(np.mean(rs[h:])), 4) if h else None,
            "win_rate": round(float(np.mean(
                [r > 0 for r in rs])), 3)}



def _net_r_bucket(entry, direction, target, risk):
    """'low_r'/'high_r' by first-target net R, or None when the
    geometry is degenerate (NaN target must not read high_r)."""
    entry, target, risk = _fin(entry), _fin(target), _fin(risk)
    if (entry is None or target is None or risk is None
            or not risk > 0 or not _dir_ok(direction)):
        return None
    net_r = ((target - entry) * int(direction)
             - SPREAD / 2.0) / (risk + SPREAD / 2.0)
    if _fin(net_r) is None:
        return None
    return "low_r" if net_r < 1.50 else "high_r"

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
    raw = {tf: obd.load(tf) for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: _indexed(df) for tf, df in raw.items()}
    span_days = (raw["M15"]["time"].iloc[-1]
                 - raw["M15"]["time"].iloc[0]).days
    months = span_days / 30.44
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    out = {"months": round(months, 2), "spread": SPREAD,
           "playbooks": {}}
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
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001
            out["playbooks"][spec.name] = {
                "error": f"{type(exc).__name__}: {exc}"[:160]}
            continue
        gate, low_r, high_r = [], [], []
        for c in cands:
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2.0 if sig.entry_zone else 0.0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            if not (ok_ctx and c.base_score >= pb.live_threshold
                    and not geo.refused
                    and not getattr(fric, "refused", False)):
                continue
            gate.append(c.r_net)
            targets = [float(t) for t in (sig.targets or [])
                       if _fin(t) is not None]
            risk = (abs(float(entry) - float(sig.invalidation))
                    if _fin(entry) is not None
                    and _fin(sig.invalidation) is not None else 0.0)
            bucket = (_net_r_bucket(entry, sig.direction,
                                    targets[0], risk)
                      if targets else None)
            if bucket == "low_r":
                low_r.append(c.r_net)
            elif bucket == "high_r":
                high_r.append(c.r_net)
        row = {"candidates": len(cands),
               "gate_passing": _summ(gate),
               "gate_passing_per_month": round(len(gate) / months, 2),
               "first_target_below_1p5r": _summ(low_r),
               "first_target_at_least_1p5r": _summ(high_r)}
        out["playbooks"][spec.name] = row
        print(spec.name, json.dumps(row, allow_nan=False), flush=True)
    if args.out:
        if not _write_report(args.out, json.dumps(
                out, indent=2, allow_nan=False)):
            print(f"--out {args.out} aliased — refusing")
            return 2
        print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
