"""Invalidation-floor declared measurement (predeclared 2026-12-12).

Declared BEFORE measuring, per geometry lane record: inv 0.30-0.50
bucket measured +0.540R (n=173) and inv<0.30 catastrophic, but
inv-only loosening was not predeclared there, so floors stayed.
This lane declares it now; no bucket curve-fitting beyond these.

Variants (inv_floor, tgt_floor=1.00 fixed): current 0.50, 0.40,
0.35, 0.30. Population identical to geometry_variants.py: every
registry playbook's candidates on the real MT5 export,
context+score gate only, friction <=0.10, outcome r_net,
halves by order, tgt = nearest target ahead. Rows name the
candidate producer charge proven per population from the
precharged stamp; legacy rows unnamed: re-run.

Wire rule (predeclared): a variant replaces current only if
pooled expectancy AND total R both beat current, both halves
positive, AND the admitted population (inv in [floor, 0.50))
is positive in both halves. If several pass, wire the loosest
passing floor. Otherwise floors unchanged.
"""
from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path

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
TGT_FLOOR = 1.00
VARIANTS = {"current_0.50": 0.50, "inv_0.40": 0.40,
            "inv_0.35": 0.35, "inv_0.30": 0.30}



from math import fsum as _fsum
from math import isfinite as _isfinite


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    if argv is not None and type(argv) not in (list, tuple):
        parser.error("argv is not a list")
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
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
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
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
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

def _summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h = len(rs) // 2

    def _mean(vals):
        if not vals:
            return None
        try:
            v = _fsum(vals) / len(vals)
        except OverflowError:
            return None
        return round(v, 4) if _isfinite(v) else None

    try:
        _total = _fsum(rs)
    except OverflowError:
        _total = float("inf")
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,
            "exp_r": _mean(rs),
            "total_r": round(_total, 2) if _isfinite(_total)
            else None,
            "h1": _mean(rs[:h]), "h2": _mean(rs[h:])}



def _select_rows(rows, inv_f, tgt_f=1.00):
    """Rows passing inv/tgt/friction floors.  None/NaN/inf in any
    of inv_x/tgt_x/fric FAILS the floor -- unknown geometry never
    passes a floor by absence."""
    out = []
    seen = set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        inv_x, tgt_x, fric = (_fin(r.get("inv_x")), _fin(r.get("tgt_x")),
                              _fin(r.get("fric")))
        if inv_x is None or tgt_x is None or fric is None:
            continue
        # scripts9b: aliased copies of one trade (same object
        # or identical fields) are one sample — 90 copies
        # cleared every n>=30 leg and loosened the floor.
        _pb = r.get("pb")
        _key = (_pb if type(_pb) is str else None,
                _fin(r.get("r")), inv_x, tgt_x, fric)
        if _key in seen:
            continue
        seen.add(_key)
        if inv_x >= inv_f and tgt_x >= tgt_f and fric <= 0.10:
            out.append(r)
    return out

def _cand_summ(sel_rows):
    """_summ() row naming the candidate producer charge
    proven from the exact outcomes summarized."""
    rs = [r["r"] for r in sel_rows]
    return candidate_named_row(
        _summ(rs),
        candidate_outcomes_for(rs, [r["oc"] for r in sel_rows]), overlap=("candidate_pool_producer_spacing_v1", "per_subset_bucket"),
        pool_playbooks={pb: sum(1 for r in sel_rows if r["pb"] == pb)
                        for pb in {r["pb"] for r in sel_rows}})


def _variant_summaries(rows):
    def sel(inv_f):
        return _select_rows(rows, inv_f, TGT_FLOOR)

    cur = _cand_summ(sel(0.50))
    variants = {}
    for name_, inv_f in VARIANTS.items():
        s = _cand_summ(sel(inv_f))
        admitted = _cand_summ([r for r in sel(inv_f)
                               if r["inv_x"] < 0.50])
        s["admitted"] = admitted
        # Thin verdicts refused: two admitted trades used to
        # loosen the invalidation floor.  Every leg n>=30.
        s["passes"] = bool(
            inv_f < 0.50
            # scripts9b: corrupt R dropped from any leg
            # censors the comparison.
            and not s.get("nonfinite")
            and not cur.get("nonfinite")
            and not admitted.get("nonfinite")
            and s.get("n", 0) >= 30 and cur.get("n", 0) >= 30
            and admitted.get("n", 0) >= 30
            and s.get("exp_r") is not None
            and cur.get("exp_r") is not None
            and s["exp_r"] > cur["exp_r"]
            and s.get("total_r") is not None
            and cur.get("total_r") is not None
            and s["total_r"] > cur["total_r"]
            and (s.get("h1") or 0) > 0 and (s.get("h2") or 0) > 0
            and (admitted.get("h1") or 0) > 0
            and (admitted.get("h2") or 0) > 0)
        variants[name_] = s
    return variants


def _wire_floor(rows) -> float:
    variants = _variant_summaries(rows)
    passing = [f for f in (0.30, 0.35, 0.40)
               if variants[f"inv_{f:.2f}"]["passes"]]
    return min(passing) if passing else 0.50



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
    ap.add_argument("--out", default="")
    args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if args is None:
        return _code
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
    raw = {tf: obd.load(tf) for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: df.set_index(pd.DatetimeIndex(df["time"]))
              for tf, df in raw.items()}
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    rows = []
    errors = {}
    _seen_specs = set()
    for spec in PLAYBOOK_REGISTRY:
        if type(spec.name) is not str or spec.name in _seen_specs:
            continue
        _seen_specs.add(spec.name)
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
            # Exception text can carry credentials; name only.
            errors[spec.name] = type(exc).__name__
            continue
        _seen_cands = set()
        for c in cands:
            if id(c) in _seen_cands:
                continue
            _seen_cands.add(id(c))
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            if _fin(c.base_score) is None \
                    or _fin(pb.live_threshold) is None \
                    or not (ok_ctx
                            and c.base_score >= pb.live_threshold):
                continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2.0 if sig.entry_zone
                and len(sig.entry_zone) == 2 else 0.0)
            atr = _fin(sig.atr) or 0.0
            if (_fin(entry) is None or not float(entry) > 0
                    or not atr > 0 or not _dir_ok(sig.direction)
                    or _fin(sig.invalidation) is None):
                continue
            entry = float(entry)
            d = int(sig.direction)
            inv_x = (entry - float(sig.invalidation)) * d / atr
            tgts = [float(t) for t in (sig.targets or [])
                    if _fin(t) is not None]
            ahead = sorted((t - entry) * d for t in tgts
                            if (t - entry) * d > 0)
            tgt_x = ahead[0] / atr if ahead else None
            stop = sig.broker_stop or sig.invalidation
            fric = (SPREAD / abs(entry - float(stop))
                    if _fin(stop) is not None and entry != float(stop)
                    else None)
            rows.append({"pb": spec.name, "r": c.r_net,
                         "inv_x": inv_x, "tgt_x": tgt_x,
                         "fric": fric, "oc": c.outcome})
        print(spec.name, len(rows), flush=True)

    out = {"population": len(rows), "errors": errors,
           "variants": _variant_summaries(rows)}
    out["wire_floor"] = _wire_floor(rows)
    print(json.dumps(out, indent=2, allow_nan=False))
    if not rows or errors:
        print("INCONCLUSIVE: zero population or playbook errors "
              "— report not overwritten", file=sys.stderr)
        return 3
    if args.out:
        _refusal = _out_refusal(args.out)
        if _refusal is not None:
            print(_refusal, file=sys.stderr)
            return 2
        Path(args.out).write_text(
            json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
