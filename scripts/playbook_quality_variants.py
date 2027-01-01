"""Predeclared variant replay for weakest playbooks (quality lane).

Variants declared before measuring (compose/sequence/HTF/session):
base, target2R, target3R, htf_aligned (H4 EMA200), session_london_ny,
confirm_close (close beyond entry-bar extreme within 3 bars),
retest_mid (limit at entry/invalidation midpoint, 24-bar fill window).
Stop-first, $0.24 spread cost as spread/risk, halves reported.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured; candidate r_net rows name the producer charge proven per population from the precharged stamp. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for, named_row)
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader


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



SPREAD=0.24
NAMES={"order_block"}
OUT=Path("/home/hatch/workspace/gs-playbook-quality-verify/variants.json")


from math import isfinite as _isfinite


def _exact_float(x):
    """Stored float or None: exact int/float, or a real numpy
    scalar read via .item().  A class NAMED float/float64 whose
    __float__ claims a value it does not store passed the old
    type-name check and booked its claim (scripts9a)."""
    if type(x) in (int, float):
        try:
            return float(x)
        except OverflowError:
            return None
    if type(x).__module__ == "numpy" and type(x).__name__ in (
            "float64", "float32", "int64", "int32"):
        return float(x.item())
    return None


def _exact_int(x):
    if type(x) is int:
        return x
    if type(x).__module__ == "numpy" and type(x).__name__ in (
            "int64", "int32"):
        return int(x.item())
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
        # Exact plain numbers, |R| capped: a lying float subclass
        # minted via __float__, Decimal/str coerced, 1e308s
        # overflowed exp/total to inf in the JSON.
        v = _exact_float(r)
        if v is None:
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
    """Finite plain float or None; bool/str/lying subclass and
    absurd magnitudes never coerced into geometry."""
    v = _exact_float(x)
    if v is None:
        return None
    return v if _isfinite(v) and abs(v) <= 1e12 else None


def _dir_ok(d):
    v = _exact_int(d)
    return v is not None and v in (1, -1)


def _idx_ok(i, n):
    v = _exact_int(i)
    return v is not None and type(n) is int and 0 <= v < n

def summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs: return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h=len(rs)//2
    def _stat(values, fn, digits):
        if not values: return None
        with np.errstate(over="ignore", invalid="ignore"):
            v=float(fn(values))
        return round(v,digits) if math.isfinite(v) else None
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,
            "exp":_stat(rs,np.mean,4),"total":_stat(rs,np.sum,2),
            "h1":_stat(rs[:h],np.mean,4),
            "h2":_stat(rs[h:],np.mean,4)}

def simulate(direction, entry, stop, inval, target_r, h,l,c, start, max_hold=96):
    if (not _dir_ok(direction) or _fin(entry) is None
            or _fin(stop) is None or _fin(inval) is None
            or _fin(target_r) is None or not float(target_r) > 0
            or not _idx_ok(start, len(c))
            or _exact_int(max_hold) is None
            or _exact_int(max_hold) <= 0):
        return None
    # NaN bars: every comparison is False, so a corrupt window
    # read as a timeout (censored) instead of refusing.
    try:
        h, l, c = (np.asarray(x, dtype=float) for x in (h, l, c))
    except (TypeError, ValueError):
        return None
    if not (h.ndim == l.ndim == c.ndim == 1
            and len(h) == len(l) == len(c)
            and np.isfinite(h).all() and np.isfinite(l).all()
            and np.isfinite(c).all() and (c > 0).all()
            and (h >= c).all() and (l <= c).all()
            and (h >= l).all()):
        return None
    direction = _exact_int(direction)
    max_hold = _exact_int(max_hold)
    start = _exact_int(start)
    entry, stop, inval = float(entry), float(stop), float(inval)
    target_r = float(target_r)
    risk=(entry-stop)*direction
    if not risk>0: return None
    if entry <= 0 or stop <= 0 or inval <= 0 \
            or (entry - inval) * direction <= 0 \
            or target_r > 10 or SPREAD / risk > 0.10:
        # Negative prices, wrong-side invalidation, absurd target
        # multiple and epsilon risk (no friction cap) minted R
        # in the variant sims (scripts8b).
        return None
    target=entry+direction*target_r*risk
    for k in range(start+1, min(start+max_hold+1,len(c))):
        if direction==1 and c[k]<inval: return (c[k]-entry)/risk - SPREAD/risk
        if direction==-1 and c[k]>inval: return (entry-c[k])/risk - SPREAD/risk
        # scripts9b: gap-through stop, exit at nearest extreme.
        if direction==1:
            if l[k]<=stop:
                return (min(stop,h[k])-entry)/risk-SPREAD/risk
            if h[k]>=target: return target_r-SPREAD/risk
        else:
            if h[k]>=stop:
                return (entry-max(stop,l[k]))/risk-SPREAD/risk
            if l[k]<=target: return target_r-SPREAD/risk
    return None

def _h4_closed(h4, t):
    """Last H4 row CLOSED by the H1 bar opening at t closes
    (t+1h): H4 bars are open-stamped, so index+4h <= t+1h.
    Reading h4[h4.index<=t] read the forming H4 bar — its
    close/EMA are future information at entry."""
    closed = h4[h4.index + pd.Timedelta(hours=4)
                <= t + pd.Timedelta(hours=1)]
    return closed.iloc[-1] if len(closed) else None


def _out_refusal(path) -> str | None:
    path = Path(path)
    if path.is_symlink() or any(a.is_symlink()
                                for a in path.parents):
        return f"refusing symlinked report path {path}"
    if path.exists() and not path.is_file():
        return f"refusing non-regular report path {path}"
    if path.exists():
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None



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
    # --help used to run the full replay and overwrite the report.
    ap = argparse.ArgumentParser(
        description="Predeclared variant replay (quality lane).",
        allow_abbrev=False)
    _args, _code = _hostile_parse(ap, _argv_guard(ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if _args is None:
        return _code
    refusal = _out_refusal(OUT)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2
    try:
        raw={tf:obd.load(tf) for tf in ("M15","H1","H4","D1")}
    except Exception as exc:  # noqa: BLE001 - named, not a crash
        print(f"export frames not loaded: {type(exc).__name__}",
              file=sys.stderr)
        return 1
    # pq_audit refused shuffled/duplicate frames; this replay
    # measured them as-is — a shuffled export is lookahead and
    # duplicate stamps double-book bars (scripts8a).
    from datetime import datetime, timedelta, timezone
    for tf, df in raw.items():
        try:
            times = pd.DatetimeIndex(df["time"])
            cols = df[["open", "high", "low", "close"]] \
                .to_numpy(dtype=float)
        except Exception:  # noqa: BLE001 - corrupt frame
            print(f"INCONCLUSIVE: {tf} frame is corrupt",
                  file=sys.stderr)
            return 3
        last = times[-1].to_pydatetime() if len(times) else None
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if (not len(df) or times.hasnans or times.has_duplicates
                or not times.is_monotonic_increasing
                or not np.isfinite(cols).all() or (cols <= 0).any()
                or (df["high"] < df["low"]).any()
                or (df["open"] > df["high"]).any()
                or (df["open"] < df["low"]).any()
                or (df["close"] > df["high"]).any()
                or (df["close"] < df["low"]).any()
                or (last is not None and last > datetime.now(
                    timezone.utc) + timedelta(days=1))):
            print(f"INCONCLUSIVE: {tf} frame is empty/shuffled/"
                  "duplicate/future/impossible — no variant "
                  "reading is stated.", file=sys.stderr)
            return 3
    frames={tf:df.set_index(pd.DatetimeIndex(df["time"])) for tf,df in raw.items()}
    h1=frames["H1"];  _o,h,l,c=[h1[x].to_numpy(float) for x in ("open","high","low","close")]
    times=h1.index
    h4=frames["H4"].copy()
    h4["ema200"]=h4["close"].ewm(span=200,adjust=False).mean()
    states=MarketReader().read(h1)
    months=(raw["M15"]["time"].iloc[-1]-raw["M15"]["time"].iloc[0]).days/30.44
    if not math.isfinite(months) or months <= 0:
        print("INCONCLUSIVE: export span is not positive",
              file=sys.stderr)
        return 3
    out={}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in NAMES: continue
        if spec.name in out: continue  # duplicate registry name
        pb=spec.playbook_class()
        ctx=EngineContext(df=h1,states=states,years=months/12,instrument="XAUUSD")
        cands=pb.candidates(ctx)
        V={k:[] for k in ("base","target2R","target3R","htf_aligned","session","confirm_close","retest_mid","long_only","short_only")}
        VO={k:[] for k in ("base","htf_aligned","session","long_only","short_only")}
        seen=set()
        for cand in cands:
            if id(cand) in seen: continue
            seen.add(id(cand))
            sig=cand.outcome.signal
            try: ok,_=pb.check_context(cand,ctx)
            except Exception:  # noqa: BLE001
                ok=False
            # Forged index/direction/geometry never books: a
            # negative entry_index wrapped to the last bar, bool
            # direction read as long, junk entry minted buckets.
            idx=getattr(cand,"entry_index",None)
            d=getattr(sig,"direction",None)
            entry=_fin(sig.entry_ref)
            if entry is None and sig.entry_zone \
                    and len(sig.entry_zone)==2 \
                    and all(_fin(v) is not None
                            for v in sig.entry_zone):
                entry=sum(_fin(v) for v in sig.entry_zone)/2
            # broker_stop 0.0 fell through to invalidation:
            # a zero stop dressed as the invalidation stop.
            stop=_fin(sig.broker_stop)
            if stop is None:
                stop=_fin(sig.invalidation)
            if stop is not None and stop <= 0:
                continue
            inval=_fin(sig.invalidation)
            if (not _idx_ok(idx,len(c)) or not _dir_ok(d)
                    or entry is None or stop is None
                    or inval is None
                    or _fin(cand.base_score) is None
                    or _fin(pb.live_threshold) is None):
                continue
            idx=int(idx); d=int(d)
            geo=assess_geometry(entry=entry,invalidation=inval,targets=sig.targets,direction=d,atr=sig.atr)
            fric=assess_entry_friction(entry=entry,stop=stop,spread_price=SPREAD)
            if not (ok and cand.base_score>=pb.live_threshold and not geo.refused and not getattr(fric,"refused",False)): continue
            key=(idx,d,entry,stop)
            if key in seen: continue  # distinct copy, one signal
            seen.add(key)
            V["base"].append(cand.r_net); VO["base"].append(cand.outcome)
            V["target2R"].append(simulate(d,entry,stop,inval,2.0,h,l,c,idx))
            V["target3R"].append(simulate(d,entry,stop,inval,3.0,h,l,c,idx))
            t=times[idx]
            h4row=_h4_closed(h4,t)
            if h4row is not None and _fin(h4row["close"]) is not None \
                    and _fin(h4row["ema200"]) is not None \
                    and ((h4row["close"]>h4row["ema200"])==(d==1)):
                V["htf_aligned"].append(cand.r_net); VO["htf_aligned"].append(cand.outcome)
            if 7<=t.hour<21: V["session"].append(cand.r_net); VO["session"].append(cand.outcome)
            _lk="long_only" if d==1 else "short_only"; V[_lk].append(cand.r_net); VO[_lk].append(cand.outcome)
            # confirm: close beyond entry bar extreme within 3 bars
            for k in range(idx+1,min(idx+4,len(c))):
                if (d==1 and c[k]>h[idx]) or (d==-1 and c[k]<l[idx]):
                    V["confirm_close"].append(simulate(d,c[k],stop,inval,1.5,h,l,c,k)); break
            # retest midpoint limit
            mid=(entry+inval)/2
            for k in range(idx+1,min(idx+25,len(c))):
                if (d==1 and c[k]<inval) or (d==-1 and c[k]>inval): break
                if (d==1 and l[k]<=mid) or (d==-1 and h[k]>=mid):
                    V["retest_mid"].append(simulate(d,mid,stop,inval,1.5,h,l,c,k)); break
        # Own-simulate keys stamp the flat basis; candidate
        # r_net keys name the producer charge proven per
        # population from the precharged stamp.
        out[spec.name]={k:(named_row(summ(v),SPREAD,overlap=("unspaced_all_candidates_v1", "per_subset_bucket")) if k in
            ("target2R","target3R","confirm_close","retest_mid")
            else candidate_named_row(
                summ(v), candidate_outcomes_for(v, VO[k]), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"), pool_playbooks={spec.name: len(v)}))
            for k,v in V.items()}
        print(spec.name, json.dumps(out[spec.name], allow_nan=False), flush=True)
    if not out or not sum(
            v.get("base", {}).get("n", 0)
            for v in out.values() if isinstance(v, dict)):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten", file=sys.stderr)
        return 3
    refusal = _out_refusal(OUT)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out,indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1:]))
