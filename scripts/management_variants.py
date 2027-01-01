"""Management variants, PREDECLARED before measuring (2026-12-12).

Entries: M15 close breaks prior 20-bar high/low (breakout, both
directions), stop = 1.0x Wilder ATR14, spread $0.24 charged once.
Intrabar stop-first. Policies:
 A fixed_2r      : TP 2R, no BE, no partials
 B ladder_be1    : 50%@1R+BE, 25%@2R, 25%@3R (clean plan)
 C ladder_nobe   : same ladder, no breakeven move
 D ladder_be05   : 50%@1R, BE at +0.5R touch
 E trail_hl      : BE@1R, then trail behind confirmed swing -0.1ATR, cap 4R
 F choch_exit    : BE@1R, exit close through last swing, cap 4R
 G ladder_timestop: B + exit at 12 H1 bars (48 M15) if open
 H ladder_earlytp: 50%@0.75R+BE, 30%@1.5R, 20%@2R (late plan)
Wire rule: variant beats B both halves, n>=100.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured. Legacy rows: re-run, never relabel.
"""
import argparse
import contextlib as _contextlib
import csv
import itertools
import json
import math
import re as _re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import named_row

for _stream in (sys.stdout, sys.stderr):
    # No goldenswing import here, so no package console guard
    # (win9c): a cp1252 Windows stdout must not crash a print
    # carrying a non-cp1252 path/name.
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

POLICIES = "ABCDEFGHI"
SRC = ("/home/hatch/workspace/gs-mt5-export-20261211/"
       "mt5-M15-20251201-20261211.csv")
DEST = Path("/home/hatch/workspace/gs-management-verify")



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


def col(r, names):
    present = [n for n in names if n in r]
    if len(present) > 1:
        # Respelled duplicate columns (high + High) are ambiguous.
        raise ValueError(f"duplicate columns {present}")
    for n in names:
        if n in r:
            text = r[n]
            if type(text) is not str or not _re.fullmatch(
                    r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
                    r"([eE][+-]?[0-9]{1,3})?", text.strip()):
                raise ValueError(f"respelled number {text!r}")
            return float(text)
    raise KeyError(names)


def load_rows(path=SRC):
    """Validated OHLC arrays.  NaN/inf/impossible prints used to
    load as bars and mint NaN expectancy in the JSON report."""
    _path = Path(path)
    if _path.is_symlink() or (_path.exists()
                              and not _path.is_file()):
        raise ValueError(f"{path}: symlinked/non-regular input")
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)):
            raise ValueError(f"{path}: duplicate columns {fields}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"{path}: no bars")
    if "time" in fields:
        # Shuffled/duplicate/future stamps are lookahead, not bars.
        from datetime import datetime, timedelta, timezone
        stamps = []
        for r in rows:
            try:
                stamp = datetime.fromisoformat(
                    str(r["time"]).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(
                    f"{path}: bad timestamp {r['time']!r}") from exc
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            stamps.append(stamp)
        if any(b <= a for a, b in itertools.pairwise(stamps)):
            raise ValueError(f"{path}: time not strictly increasing")
        if stamps[-1] > datetime.now(timezone.utc) \
                + timedelta(days=1):
            raise ValueError(f"{path}: future-stamped bars")
    H = [col(r, ("high", "High")) for r in rows]
    L = [col(r, ("low", "Low")) for r in rows]
    C = [col(r, ("close", "Close")) for r in rows]
    O = [col(r, ("open", "Open")) for r in rows] \
        if any(k in rows[0] for k in ("open", "Open")) else None
    for i, (h, lo, c) in enumerate(zip(H, L, C)):
        if not all(math.isfinite(v) and 0 < v <= 1e12
                   for v in (h, lo, c)) \
                or h < lo or not lo <= c <= h \
                or (O is not None and not lo <= O[i] <= h):
            raise ValueError(f"{path} row {i + 2}: corrupt OHLC "
                             f"{h}/{lo}/{c}")
    return H, L, C


def _atr(H, L, C):
    n = len(C)
    atr = [math.nan] * n
    trs = []
    for i in range(n):
        tr = H[i] - L[i] if i == 0 else max(
            H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
        trs.append(tr)
        if i == 13:
            atr[i] = sum(trs[:14]) / 14
        elif i > 13:
            atr[i] = (atr[i - 1] * 13 + tr) / 14
    return atr


def _entries(H, L, C, atr):
    n = len(C)
    entries = []
    for i in range(30, n - 200):
        if not math.isfinite(atr[i]) or atr[i] <= 0:
            continue
        if C[i] > max(H[i - 20:i]):
            entries.append((i, 1))
        elif C[i] < min(L[i - 20:i]):
            entries.append((i, -1))
    # de-overlap: skip entries within 48 bars of previous same-dir
    filt = []
    last = {}
    for i, d in entries:
        if i - last.get(d, -999) >= 48:
            filt.append((i, d))
            last[d] = i
    return filt


SPREAD = 0.24


def swings_upto(H, L, i):
    # confirmed fractal w2 swings with index+2<=i, return last hi/lo
    hi = lo = None
    for j in range(max(2, i - 60), i - 1):
        if H[j] == max(H[j - 2:j + 3]):
            hi = H[j]
        if L[j] == min(L[j - 2:j + 3]):
            lo = L[j]
    return hi, lo


def simulate(policy, entries, H, L, C, atr):
    if type(policy) is not str or policy not in tuple(POLICIES):
        # "AB"/"" are substrings of POLICIES and used to fall
        # through every branch to a fabricated horizon exit.
        raise ValueError(f"unknown policy {policy!r}")
    if not (len(H) == len(L) == len(C) == len(atr)):
        raise ValueError("bar arrays disagree in length")
    for _i, _d in entries:
        if type(_i) is not int or not 0 <= _i < len(C) \
                or type(_d) is not int or _d not in (1, -1) \
                or type(atr[_i]).__name__ not in (
                    "int", "float", "float64") \
                or not math.isfinite(float(atr[_i])) \
                or float(atr[_i]) <= 0:
            raise ValueError(f"forged entry {(_i, _d)!r}")
    try:
        _H = [float(v) for v in H]
        _L = [float(v) for v in L]
        _C = [float(v) for v in C]
    except (TypeError, ValueError):
        raise ValueError("bar arrays are not numeric") from None
    if any(not math.isfinite(v) or v <= 0
           for v in _H + _L + _C) \
            or any(h < lo or not lo <= c <= h
                   for h, lo, c in zip(_H, _L, _C)):
        # NaN/impossible bars read as a horizon exit at -cost
        # only, booking a fabricated trade (scripts8b).
        raise ValueError("corrupt bar arrays")
    for _i, _d in entries:
        if _i >= len(C) - 1:
            raise ValueError(f"entry on last bar {_i}")
        if SPREAD / float(atr[_i]) > 0.10:
            raise ValueError(f"epsilon ATR at entry {_i}")
    n = len(C)
    out=[]
    for i,d in entries:
        entry=C[i]; R=atr[i]; stop=entry-d*R
        cost=SPREAD/R
        remaining=1.0; pnl=-cost; sl=stop
        ladder={"B":[(1,.5),(2,.25),(3,.25)],"C":[(1,.5),(2,.25),(3,.25)],
                "D":[(1,.5),(2,.25),(3,.25)],"G":[(1,.5),(2,.25),(3,.25)],
                "H":[(0.75,.5),(1.5,.3),(2,.2)],"I":[(1,.5),(2,.25),(3,.25)]}.get(policy)
        taken=set()
        for j in range(i+1,min(n,i+400)):
            hi_r=(H[j]-entry)*d/R; lo_r=(L[j]-entry)*d/R
            if d<0: hi_r,lo_r=-lo_r,-hi_r
            # favourable excursion / adverse
            fav=max((H[j]-entry)*d,(L[j]-entry)*d)/R
            adv=min((H[j]-entry)*d,(L[j]-entry)*d)/R
            sl_r=(sl-entry)*d/R
            # stop first
            if adv<=sl_r:
                pnl+=remaining*sl_r; remaining=0; break
            if policy=="A":
                if fav>=2: pnl+=2; remaining=0; break
            elif ladder:
                for k,(lvl,pct) in enumerate(ladder):
                    if k not in taken and fav>=lvl:
                        pnl+=pct*lvl; remaining-=pct; taken.add(k)
                        if policy in("B","G","H","I") and k==0: sl=entry
                if policy=="D" and fav>=0.5: sl=entry
                if remaining<=1e-9: break
                if policy=="I" and j-i>=48 and not taken:
                    pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
                if policy=="G" and j-i>=48:
                    pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
            elif policy in("E","F"):
                if fav>=1: sl=max(sl,entry) if d>0 else min(sl,entry)
                if fav>=4: pnl+=remaining*4; remaining=0; break
                hi_s,lo_s=swings_upto(H, L, j)
                swing=lo_s if d>0 else hi_s
                if swing is not None:
                    if policy=="F" and j>i+2 and ((d>0 and C[j]<swing) or (d<0 and C[j]>swing)):
                        pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
                    if policy=="E":
                        cand=swing-d*0.1*atr[j]
                        sl=max(sl,cand) if d>0 else min(sl,cand)
        if remaining>0:
            j=min(n-1,i+400); pnl+=remaining*(C[j]-entry)*d/R
        out.append(pnl)
    return out


def _summarize(v):
    vals = []
    invalid = 0
    for x in v:
        if type(x).__name__ not in ("int", "float", "int64",
                                    "int32", "float64", "float32"):
            invalid += 1
            continue
        try:
            value = float(x)
        except (TypeError, ValueError, OverflowError):
            invalid += 1
            continue
        if not math.isfinite(value) or abs(value) > 1e6:
            invalid += 1
        else:
            vals.append(value)
    if not vals:
        out = {"n": 0, "exp": None, "total": None,
               "h1": None, "h2": None}
    else:
        h = len(vals) // 2

        def _mean(part):
            if not part:
                return None
            try:
                v = math.fsum(part) / len(part)
            except OverflowError:
                return None
            return round(v, 4) if math.isfinite(v) else None

        try:
            _total = math.fsum(vals)
        except OverflowError:
            _total = math.inf
        out = {"n": len(vals), "exp": _mean(vals),
               "total": round(_total, 1)
               if math.isfinite(_total) else None,
               "h1": _mean(vals[:h]), "h2": _mean(vals[h:])}
    if invalid:
        out["invalid"] = invalid
    return out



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
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, _argv_guard(_ap, argv) if argv is None or type(argv) in (list, tuple) else argv)
    if _args is None:
        return _code
    dest_file = DEST / "variants.json"
    _refusal = _out_refusal(dest_file)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    H, L, C = load_rows()
    atr = _atr(H, L, C)
    entries = _entries(H, L, C, atr)
    if not entries:
        print("INCONCLUSIVE: no breakout entries — report not "
              "overwritten")
        return 3
    res = {p: named_row(
               _summarize(simulate(p, entries, H, L, C, atr)),
               SPREAD, overlap=("fixed_hold_48_same_direction_v1", "per_direction"))
           for p in POLICIES}
    print(json.dumps(res, indent=1, allow_nan=False))
    _refusal = _out_refusal(dest_file)
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    DEST.mkdir(parents=True, exist_ok=True)
    dest_file.write_text(json.dumps(res, indent=1, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
